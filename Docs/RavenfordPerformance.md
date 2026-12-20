# Ravenford walking performance audit

This records the 2026-12-19, 30-minute follow-up focused on actual Ravenford rendering.
It preserves the earlier [runtime refactor](RuntimeSystems.md), gameplay, resolution and visual quality.
Four agents divided the work: the coordinator owned builds, exclusive timings and captures;
the rendering agent owned sun-shadow traversal; the storage agent owned Vulkan buffer reuse;
the gameplay agent investigated CPU work and independently reviewed both changes.

## Evidence and scope

The fresh trace contains 435 completed render-frame scopes and 120 fixed simulation steps.
Elapsed CPU scopes from `before-trace.json` identified the following work:

| Scope | Calls | Total elapsed | Mean per call |
| --- | ---: | ---: | ---: |
| Camera and voxel uploads | 435 | 94.353 ms | 216.9 us |
| Volume upload (replace), nested within uploads | 41 | 89.431 ms | 2.181 ms |
| Map new GPU buffer, nested within replacements | 41 | 82.556 ms | 2.014 ms |
| Cull and record volume traces | 435 | 65.679 ms | 151.0 us |
| Music, spawns and gameplay effects | 120 | 51.608 ms | 430.1 us |
| Game HUD update | 435 | 29.239 ms | 67.2 us |

Nested scopes overlap; their totals must not be added together. Queue presentation averaged
3.479 ms of elapsed time, including waiting, and is not equivalent to CPU execution cost.
The accompanying GPU profile reported 2.431 ms per command buffer: volume tracing used
0.980 ms and light dispatch 0.961 ms. These instrumented observations guided the changes;
they are not the final before/after FPS comparison.

The two HUD liquids update at 10 Hz, consistent with roughly 40 replacement uploads during
the walk. Their flow already avoids unchanged voxel writes. The common GPU upload allocation
path offered a stronger opportunity than small gameplay/HUD loops; no game-side behavior changed.

## Changes and invariants

| Owner | Files | Responsibility |
| --- | --- | --- |
| Vulkan storage | [Device.dk](../Source/Platform/Windows/Vulkan/Device.dk), [Voxels.dk](../Source/Platform/Windows/Vulkan/Voxels.dk) | Reuse completed volume allocations and preserve shadow-cache identity. |
| Sun lighting | [VoxelLight.comp](../Shaders/VoxelLight.comp), [SunVisibility.glsl](../Shaders/SunVisibility.glsl) | Build one conservative caster-mask union per lighting workgroup. |
| Generated shaders | [VoxelLightShaders.dk](../Source/Platform/Windows/Vulkan/VoxelLightShaders.dk), [ProbeTraceShaders.dk](../Source/Platform/Windows/Vulkan/ProbeTraceShaders.dk) | Regenerated embedded shaders from the shared GLSL sources, including the profiling variant. |
| GPU regressions | [VoxelGpu.dk](../Tests/VoxelGpu.dk) | Four tests for reuse, ownership, shadow invalidation and sparse caster masks. |

Completed volume storage retains its buffer, memory and descriptor together. Reuse requires
an exact payload/descriptor size and the existing submission fence to have completed.
Only storage marked by `MapVolume` enters the cache; effects, UI and other storage retain
their existing lifetime rules. Pending submissions remain in the retirement queue.
A failed allocation or map leaves the current volume handle intact. Shutdown releases
pending and cached storage before destroying descriptor layouts and the Vulkan device.

The cache retains at most 16 allocations and 32 MiB of actual Vulkan allocation bytes.
This trades bounded retained GPU memory for fewer allocations. It is an exact-size cache,
so changing sizes can miss; it does not reduce uploaded voxel data or visual detail.

Review found that a reused GPU buffer could belong to a different logical volume with
the same revision and transform. Comparing only buffer/revision/transform could then leave
cached shadows stale. The canonical caster-change check now includes the logical volume
handle. Both point-shadow wedges and sun chunks consume that same invalidation result.

Each lighting workgroup unions its receivers' original sun masks. All invocations pass the
initialization and publication barriers before any background, debug-marker or edge return.
Candidates are visited in ascending order, with the original per-pixel mask still deciding
which rays run. Partial final words are limited to the caster count. Depth/normal/world-position
calculations, ray offsets and hit order remain unchanged. Probe tracing keeps its existing
fallback traversal through the shared helper; no shadow quality setting was lowered.

## Verification

The optimized Windows game build passed. All 15 backend GPU tests and all three effect GPU
tests passed, including four new regressions. The new cases cover open-frame buffer lifetime
and old/new pixels, exact-size bounded reuse, cross-volume shadow invalidation, and sparse
mask bits at 0/1/31/32/63/255 with partial workgroups and background pixels.

Two deterministic 180-frame, 1920x1080 captures have identical decoded-frame checksums for
every frame; `capture-comparison.json` reports no mismatches. This verifies that recorded
walk, not every possible scene or driver. Independent source reviews covered resource
ownership, fence ordering, shader barriers, candidate order and shared shadow invalidation.
The 15 backend tests also passed with the Khronos Vulkan validation layer requested,
with no validation errors reported. Normal lighting, profiled lighting and probe shaders
pass `spirv-val --target-env vulkan1.0` and exactly match their embedded shader bytes.

## Final timing comparison

Six alternating before/after pairs used frozen release executables on a Ryzen 7 3700X
and RTX 4080 SUPER, at 1920x1080 with Immediate presentation. Builds and tests were
finished before timing. The baseline includes the earlier runtime refactor; this table
isolates the additional rendering changes.

| Metric, median across six runs | Before | After | Change |
| --- | ---: | ---: | ---: |
| Average FPS | 252.41 | 272.68 | +8.03% |
| Mean frame time | 3.962 ms | 3.667 ms | -7.43% |
| Main-thread CPU execution | 0.943 ms | 0.742 ms | -21.32% |
| GPU command-buffer time | 2.348 ms | 2.247 ms | -4.32% |
| Per-run p95 frame time | 5.562 ms | 4.699 ms | -15.51% |
| Per-run p99 frame time | 7.205 ms | 5.146 ms | -28.58% |

Five of six matched pairs improved mean frame time. Mean-frame ranges overlap:
3.847-4.262 ms before and 3.555-3.988 ms after. All after-run p95 and p99 values were
below the corresponding before ranges. CPU accounting is coarse on Windows; the
GPU timestamps and frame samples are retained alongside it. These measurements
support a gain on this walk and machine, not a universal FPS guarantee.

A separate pair of hidden diagnostic traces confirms the intended mechanisms. Both
performed 41 replacement uploads. Their allocation/map scope fell from 77.365 ms total
to 0.066 ms (1.887 ms to 0.00162 ms per call); complete replacements fell from 83.293 ms
to 5.168 ms. The shader-clock estimate for sun shadows fell from 0.818 to 0.675 ms per
frame, including candidate preparation. These are instrumented diagnostic observations,
not extra samples in the six-run table. In that table's untraced runs, median light-dispatch
GPU time fell from 1.003 to 0.902 ms; voxel tracing remained approximately 0.94 ms.

Both executables use `--benchmark --hidden --no-ddgi --cpu-profile --frame-times`.
The harness checks Immediate presentation, completed runs and unchanged 7.725-unit walking
displacement. `--hidden` keeps the normal simulation and visual/rendering path but mutes
audio; it still renders through a hidden-window swapchain. `--no-present` is not used:
that flag disables presentation work and would change the benchmark workload.
Deterministic capture instead uses the existing true offscreen rendering/readback path.
The final build was not re-benchmarked with a visible window after the request to test
offscreen. This pass changes Windows Vulkan only; other GPUs, drivers, browser execution
and live multiplayer were not exercised. Dense/global shadow masks may retain every
candidate and still pay preparation overhead; no speedup is promised for every scene.

Local evidence is in [the Ravenford artifact directory](../../Hellfeather/.duck/ravenford-fps-20261219/):
the fresh trace and profile, frozen executables, build logs, capture evidence and paired
run logs. Earlier visible pilot results are separate from the final hidden measurements.
These are local ignored artifacts; the source changes and this report are the durable record.

## Voxel tracing follow-up

The next pass measures against the already optimized executable above. Voxel tracing
was its largest remaining GPU stage, approximately 0.94 ms per frame. The first trace
batch averaged 0.157 ms for three volumes in every traced frame; the trace identifies
batch order and count, not the assets, so no asset-specific shortcut was introduced.

[Voxel.comp](../Shaders/Voxel.comp) now finishes an occupied-cell hit before checking
whether its block is empty: a set occupancy bit proves that the block is not empty.
It also computes tangent axes and fractional face coordinates only when live or baked
ambient occlusion uses them. Bright voxels and cut surfaces avoid that unused setup.
The original ray arithmetic, empty-block jumps, tie ordering, depth, normals, colors,
dither and AO precedence remain unchanged. The regenerated
[VoxelShaders.dk](../Source/Platform/Windows/Vulkan/VoxelShaders.dk) passes Vulkan 1.0
SPIR-V validation and matches the compiled GLSL exactly.

The existing Vulkan `Trace` dispatcher clamps its rounded endpoints to the framebuffer
before rounding up to 8x8 groups. Removed groups contain only pixels that the shader
already rejected before any buffer access. Full-screen 1920x1080 dispatches therefore
use 240x135 groups instead of 241x136. Positive starts beyond the viewport are no-ops;
the padded rectangles used for overlap barriers still cover every executing invocation.
No volume ordering, barrier safety rule, visible geometry or shading quality changed.

The optimized Windows build and all 17 backend GPU tests plus three effect GPU tests
pass. Backend tests ran with the Khronos validation layer requested and reported no
validation errors. Two additional regressions check viewport corners, offset starts,
offscreen no-ops, live/bright/baked AO, near-plane overrides and window-cut overrides,
including exact G-buffer values. All 180 decoded capture-frame checksums match the
previous optimized build at 1920x1080. All runs remained hidden or truly offscreen.

Six alternating hidden-window benchmark pairs are being measured with the same flags
and controls as above. Their final results will replace this sentence. The local
evidence is in `Hellfeather/.duck/voxel-trace-20261219/`.
