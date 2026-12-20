# Runtime systems: ownership, scaling and validation

This audit records the approved pathfinding, animation and physics changes of 2026-12-19.
The subsequent walking-focused rendering work is recorded in [Ravenford performance](RavenfordPerformance.md).
It covers these three runtime services; its coverage figures do not describe the whole game.
Hellfeather owns gameplay and keeps its existing `Sim` rules, `Show` presentation and `Net`
integration boundaries. Quaxel owns reusable animation and physics. The dependency remains
`Hellfeather -> Quaxel`; the engine imports no game code. Public APIs, gameplay rules,
save records and network formats remain compatible.

## Sections and owners

| Section | Source and responsibility |
| --- | --- |
| Game navigation | [Pathing.dk](../../Hellfeather/Source/Enemies/Pathing.dk): steering, visibility, terrain costs, route reconstruction and `PlanStep`. |
| Navigation workspace | [PathScratch.dk](../../Hellfeather/Source/Enemies/PathScratch.dk): simulation-owned search storage, stable frontier, per-request terrain-probe caching, request validation and configuration constants. [Hellfeather.Server.dkp](../../Hellfeather/Hellfeather.Server.dkp) includes the extracted file explicitly. |
| Animation authoring | [Animation.dk](../Source/Core/Animation.dk): clip/frame/callback creation and derived metadata maintenance. |
| Animation playback | [Types.dk](../Source/Core/Animation/Types.dk) defines records; [Playback.dk](../Source/Core/Animation/Playback.dk) owns time, phase and callback delivery. [WorldAnimation.dk](../Source/Core/Animation/WorldAnimation.dk) owns the unchanged World integration API and validates incoming node animation state. |
| Terrain coordinates | [Noise.dk](../Source/Core/Terrain/Noise.dk): the shared `FloorDiv` helper keeps negative coordinates in the correct half-open cell without overflowing at `int.Min`. |
| Physics lifecycle | [PhysicsWorld.dk](../Source/Core/Physics/PhysicsWorld.dk): body spawning, eviction, network pose synchronization and gameplay queries. |
| Physics storage and stepping | [VolumePool.dk](../Source/Core/Physics/VolumePool.dk) owns volume leases; [Broadphase.dk](../Source/Core/Physics/Broadphase.dk) owns chunk registration/indexes and derived bounds; [PhysicsStep.dk](../Source/Core/Physics/PhysicsStep.dk) owns the fixed-step sequence. |

The engine manifest already includes `Source/Core/**/*.dk`, so the extracted fragments
merge into the existing containers on every backend. There is one implementation of each service.

## Coverage and production callers

Counts below are source call sites, not runtime invocation counts. Tests are excluded.
Searches included both repositories with `duckq --refs`. Coverage is users / (users + bypasses).

| Reviewed boundary | Production sites before -> after | Bypasses | Coverage before -> after |
| --- | ---: | ---: | ---: |
| `HellfeatherSim.PlanStep` | 3 -> 3 | 0 | 100% -> 100% |
| Selected world animation playback/phase APIs below | 18 -> 18 | 0 alternate timelines | 100% -> 100% |
| `RegisterBodyInChunks` | 4 -> 4 | 0 | 100% -> 100% |
| Volume pool `Acquire` / `Release` / `ResetForNewWorld` | 5 / 12 / 2 -> unchanged | 0 | 100% -> 100% |
| `StepPhysics` | 2 -> 2 | 0 alternate steps in reviewed callers | 100% -> 100% |

Navigation callers are `HellfeatherSim.ChaseDirection` in [Pathing.dk](../../Hellfeather/Source/Enemies/Pathing.dk),
`HellfeatherGame.ShotDirection` in [Show/Dev/ShotHooks.dk](../../Hellfeather/Source/Show/Dev/ShotHooks.dk),
and `HellfeatherRoyaleBot.Route` in [RoyaleBots.dk](../../Hellfeather/Net/Server/RoyaleBots.dk).
`ChaseDirection` additionally has three AI callers: `StepIslandBoss`, `StepEnemy` and
`StepIslandMelee` in [EnemyMoves.dk](../../Hellfeather/Source/Enemies/EnemyMoves.dk).
The planner has ten additional test/adaptor call sites after this change.

The 18 selected animation call sites are:

- `AdvanceKept` (5): `QuaxelWorld.SkipKept`; `HellfeatherSim.AdvanceEnemyPoses` ([EnemyPlace.dk](../../Hellfeather/Source/Enemies/EnemyPlace.dk)); `HellfeatherCharacterAnim.AdvancePart` ([BodyClocks.dk](../../Hellfeather/Source/Player/BodyClocks.dk)); `HellfeatherBodies.Advance` ([Bodies.dk](../../Hellfeather/Source/Sim/Bodies.dk)); `HellfeatherRavens.Advance` ([Ravens.dk](../../Hellfeather/Source/World/Ravens.dk)).
- `SkipAnimation` (2): `QuaxelTerrain.Animate` ([Terrain.dk](../Source/Core/Terrain/Terrain.dk)); `HellfeatherSim.RaiseGateArcher` ([GateArchers.dk](../../Hellfeather/Source/Acts/ActOne/GateArchers.dk)).
- `ClipPhaseOf` (6): `HellfeatherSim.EnemyClipPhase` (EnemyPlace); `HellfeatherCharacterAnim.PartPhase` (BodyClocks); `HellfeatherArmArc.Sample` and two sites in `HellfeatherWardrobe.Dress` ([Warrior.dk](../../Hellfeather/Source/Player/Warrior.dk)); `HellfeatherStride.Sample` ([WrenStride.dk](../../Hellfeather/Source/Show/Player/WrenStride.dk)).
- `AdvanceAnimations` (5): `QuaxelEngine.StepAtTick` ([Engine.dk](../Source/Engine/Engine.dk)); `HellfeatherSim.StepOnce` ([ServerPuppet.dk](../../Hellfeather/Source/Game/ServerPuppet.dk)); `HellfeatherGame.Simulate` ([HellfeatherGame.dk](../../Hellfeather/Source/Show/Game/HellfeatherGame.dk)); `StepPlayerCommand` ([NetCommands.dk](../../Hellfeather/Source/Show/Game/NetCommands.dk)); `AdvanceCutsceneFrame` ([Cutscenes.dk](../../Hellfeather/Source/Show/Story/Cutscenes.dk)).

Within `QuaxelWorld`, authoring enters through `AddAnimationClip`, `AddAnimationFrame`,
`AddAnimationCall` and `AddAnimationCallToNewestFrame`; phase seeking enters through
`PlayOnAtPhase` and `PlayClipAtPhase`. `ClipPhaseOf` and `CurrentClipPhase` query the same
metadata. [ModelCopy.dk](../Source/Core/ModelCopy.dk)'s `QuaxelVoxelAnimation.Copy` is the
named trusted exception to authoring through append APIs: it copies complete records,
including derived metadata, rebuilds the independent clip-name index, and shifts only volume IDs. It implements no alternate timeline.
Two wasteful internal routes (`Advance` and `SkipAnimation`) that generated discarded
callbacks now use the shared timeline with callback collection disabled.

Physics production callers, including internal lifecycle calls, are:

- `RegisterBodyInChunks` (4): `RebuildPhysicsBuckets`, `SpawnDebrisBody`, `SpawnGameplayBody`, and `RestoreChunkBodies` in [ChunkMemory.dk](../Source/Core/Terrain/ChunkMemory.dk).
- Pool `Acquire` (5): `EnsureEditablePlacement`, `EnsureEditableNode` in [Destruction.dk](../Source/Core/Physics/Destruction.dk); two sites in `AcquireDebrisVolume`; `RestoreChunkBodies`.
- Pool `Release` (12): `ClearPhysicsAndDestruction` (2), `ReleasePlacementEdit` (1), `EnsureEditablePlacement` (2), `EnsureEditableNode` (2) in Destruction; `DestroyPhysicsBody` (1), `ReleaseDebrisVolume` (1), `SpawnDebrisBody` (2), `SpawnGameplayBody` (1) in PhysicsWorld.
- Pool reset (2): `ResetDestructionForNewWorld` resets both `DebrisPool` and `EditedPlacementPool` in Destruction.
- `StepPhysics` (2): `HellfeatherSim.StepDebris` in [Breakables.dk](../../Hellfeather/Source/World/Breakables.dk) and `HellfeatherGame.StepPondTornado` in [PondTornadoScene.dk](../../Hellfeather/Source/Show/Acts/ActTwo/PondTornadoScene.dk). Twelve further call sites belong to tests.

## Algorithms and invariants

Navigation replaces the open-list minimum scan with an indexed binary heap: selection
and decrease-key cost `O(log frontier)` instead of scanning the frontier for every expansion.
Strict score comparisons and first-discovery order preserve ties. `Begin` resets touched
cells instead of clearing the whole grid on each plan. Radius and clearance probes are
cached separately for each request, including corner-only probes; search state remains
separate. Existing costs, expansion budgets, fallback selection and route smoothing retain
their rules. Invalid budgets, nonfinite inputs, clearance overflow and local envelopes
outside terrain integer-conversion limits fail before indexing. Distant goals are clamped
before integer conversion. A failed request leaves its output waypoint unchanged.
The shared `QuaxelNoise.FloorDiv` correction avoids underflow in negative-coordinate
arithmetic, so navigation and other terrain users keep the same half-open cell convention.

Animation stores clip duration and each frame's start time when authoring, making duration
and normalized-phase queries `O(1)`. A native string-keyed index makes clip lookup expected
`O(1)` plus the name's hashing cost, with insertion-order IDs preserved. A per-frame callback
chain visits only that frame's cues, in insertion order. Silent and callback-producing
advances share `AdvanceTimeline`; silent playback never appends ignored callbacks.
Direct timeline calls reject invalid indexes and malformed/non-progressing time.
World integration rejects malformed animators before changing a node or its volume,
and rejects nonfinite phase/speed inputs while preserving negative finite speed as a hold.
Copies retain independent metadata/indexes; fingerprints continue to describe authored content.

Physics uses Duck's signed sparse grid to map chunk coordinates to bucket slot + 1,
replacing a linear lookup with expected `O(1)` lookup. The bucket array retains first-visit
order, preserving contact/solver ordering. Only populated bucket IDs enter the active list;
spawn and streaming restore update it even outside a rebuild. Clearing and traversal are
`O(active)`; an in-place `O(active log active)` heap sort restores historical ID order when
needed, with already ordered lists skipped. Historical empty buckets keep their identity.
Registration caches world AABB half-extents once per body; pair tests reuse them before
solving or integration changes any pose. Clearing bodies resets the index, active list and bounds. Volume leases reject duplicate and foreign returns. A free
volume leaves the stack only after successful reconfiguration, so a failed resize retains capacity.

## Engineering scores and evidence

Scores are scoped engineering judgments (1 weak, 5 strong), not benchmark measurements.

Before extraction, the concrete hotspots were `Pathing.dk:108` (full-grid reset) and
`:123` (frontier scan); `Animation.dk:66` (global event scan), `:128` (duration scan),
`:182` (discarded callbacks) and `:190` (unchecked playback state); and
`PhysicsWorld.dk:12` (failed-resize slot loss), `:24` (unchecked returns), `:109`
(bucket lookup scan) and `:625` (per-pair bounds). Current implementation evidence is
`PathScratch.dk:21/60/75/102/148`, `Animation.dk:28/44/63`, `Animation/Playback.dk:10/25/32/90`,
`Animation/WorldAnimation.dk:5/119/207/252`, `Physics/Broadphase.dk:140/152/185/201`,
`Physics/VolumePool.dk:13/29/38`, and `Terrain/Noise.dk:53/86`.

| Area | Navigation | Animation | Physics | Evidence / qualification |
| --- | --- | --- | --- | --- |
| Extensibility | 4 -> 4 | 4 -> 4 | 4 -> 4 | Existing planner parameters, animation authoring APIs and body/material APIs remain the extension points. |
| 100x scaling | 2 -> 4 | 2 -> 4 | 2 -> 3 | PathScratch `Offer`/`Take`/`Begin`; Playback cached metadata; Broadphase indexed lookup and active-only work. Limits below still apply. |
| Permutations | 4 -> 4 | 4 -> 4 | 4 -> 4 | Existing clearance/budget, looping/speed and sleeping/gameplay/debris combinations retain their rules. |
| Predictability | 4 -> 5 | 5 -> 5 | 4 -> 4 | Stable heap ties; ordered frame cues; unchanged physics bucket/contact order and recorded hash. |
| Performance | 2 -> 4 | 2 -> 4 | 2 -> 3 | Algorithmic improvements above; whole-game timing requires the separate benchmark results. |
| Integration | 4 -> 4 | 4 -> 4 | 4 -> 4 | Shared simulation/server manifest, World wrappers, metadata copying and streaming restore keep the same APIs. |
| Robustness | 2 -> 4 | 2 -> 4 | 2 -> 4 | Path/terrain range validation; timeline and World boundary guards; transactional pool acquire and ownership-checked release. |
| Tooling/authoring | 3 -> 4 | 3 -> 3 | 3 -> 3 | Navigation regression/differential coverage improved; animation and physics retain existing authoring workflows. |

## Extension points and remaining limits

- A new walker profile still changes one caller's radius, clearance, span and expansion budget. No search implementation changes are required. Scratch storage grows to the largest grid and is retained: packed search state and probe flags bring dense storage to about 22 bytes/cell before frontier/touched/route overhead, versus about 12 bytes/cell originally (24 after the initial heap extraction). The span guard prevents integer overflow; it is not a memory budget. Large crowds still need scheduling, and huge grids need a separate memory policy.
- New clips, frames and cues use `AddClip`/`AddFrame`/`AddCall`; tests exercise a second clip, late cues and 1000 frames. Clip-name lookup is indexed; normalized seeking remains linear and advancement remains proportional to frames crossed. Future duration-edit/removal APIs must maintain cached timing/event metadata; rename/removal must also maintain the name index. World animator/phase/speed entry points now validate before mutation. Low-level frame/volume indexing APIs still require valid indexes.
- A new body uses existing spawn parameters; a new material preset uses a `QuaxelDestructibleMaterial` factory and its content selection site. Physics retains historical bucket storage to preserve first-visit identity; per-step clearing/traversal now depends on active buckets, with sorting only when required. Dense bucket pair enumeration remains quadratic. Pools must be reset before use with a new world, as required by their existing lifecycle contract.
- Derived search/bucket/timing data introduces no new save or network schema. Broader world indexing, bounded history policies and asynchronous planning remain separate design work.

## Validation

Navigation has seven scratch regressions plus invalid-budget/envelope integration coverage.
A temporary 4000-case comparison against the previous planner matched success, exact
waypoints, cell states, predecessors and costs across multiple spans (through 320),
budgets, radii and clearance settings. Cached terrain probes reduced the same workload's
calls from 4,109,687 to 1,157,498 (71.8% fewer), without changing search results.
The shared `FloorDiv` regression checks 144 position/divisor combinations against the
half-open-cell invariant, including integer limits, plus explicit boundary expectations.

[Animation tests](../Source/Core/Animation/Tests.dk) and [copy tests](../Source/Core/Animation/CopyTests.dk)
cover 16 isolated cases, including exact silent/calling state equivalence, 1000 clip names,
Unicode/case distinctions and independent copied metadata/indexes.
[World animation tests](../Source/Core/Animation/WorldAnimationTests.dk) additionally cover
rejected-state nonmutation, nonfinite inputs and negative-speed holds.
Physics has nine pool/broadphase regressions, including 8192 historical/256 active buckets,
and preserves the [existing physics tests](../Source/Core/Physics/PhysicsWorldTests.dk)
and [recorded determinism test](../Tests/Determinism.dk).

A fixed-tick comparison of original/refactored physics used the unchanged game benchmark
shape spawner on base terrain, with the same supporting core sources for both versions.
All 320 tick snapshots matched byte-for-byte: 147,968 full body records and 54,019,940 bytes
per dump, including counters, contact counts, ordered bucket coordinates and memberships.
Both retained all 512 bodies. This isolates physics from the rendered benchmark's variable
terminal tick; it is a correctness comparison, not a complete Ravenford scene or timing run.
The reproduction fixture and result are in `Quaxel-Engine/.duck/physics-validation/`.

The final native suites passed: 376 engine tests (273 core, 41 shared networking,
4 platform and 58 engine), 733 game tests and 310 server tests: 1419 test executions, with no
failures. The change adds 29 unique regression cases. Optimized Windows client and
server source builds both completed successfully.
`duckq check` covered all six engine projects and all six game projects, including the web
target. Browser execution and a live remote multiplayer session were not exercised.

## Measured performance

Measurements on 2026-12-19 used the Windows Vulkan release build on a Ryzen 7 3700X
and RTX 4080 SUPER (driver 32.0.16.1692), using Duck's release profile and Clang 23.1.4.
Each row is the median of six runs per version. Before/after order
alternated between pairs, with compilation and tests finished before timing. The real
Ravenford benchmarks used 1920x1080, immediate presentation, `--no-ddgi --cpu-profile`.

| Workload / measurement | Before | After | Change |
| --- | ---: | ---: | ---: |
| Ravenford walk, frame time | 4.102 ms | 4.177 ms | +1.82%; run ranges overlap |
| 128 bodies, physics step | 1.035 ms | 0.990 ms | -4.35% |
| 512 bodies, physics step | 8.168 ms | 7.338 ms | -10.17% |
| 512 bodies, frame time | 16.524 ms | 14.862 ms | -10.06% |
| Synthetic navigation, 4000 requests | 842.308 ms | 240.633 ms | 3.50x faster |
| 1000-frame animation, 100000 phase queries | 115.482 ms | 0.430 ms | 268.3x faster |
| 1000-frame animation, 25000 event queries | 21.013 ms | 2.511 ms | 8.37x faster |
| 1000-frame animation, 25000 silent advances | 21.935 ms | 0.351 ms | 62.5x faster |
| 1000 animation clips, 100000 name lookups | 220.542 ms | 2.640 ms | 83.6x faster |
| Physics bucket rebuilds, 8192 historical / 256 active, 64 rebuilds | 47.509 ms | 4.784 ms | 9.93x faster |

The timed navigation workload repeats 400 generated obstacle-map patterns ten times;
its wall time includes process startup. The correctness comparison above separately
checks 4000 varying requests. Animation workloads use QPC around the operations,
with 10-frame and 1000-frame cases demonstrating 100x content scaling; name lookup uses
10 and 1000 clips, with every eleventh request absent. Their observable outputs matched
before/after. Ten-frame event-query medians were 2.931 -> 2.751 ms, with overlapping run
ranges. The physics history workload times only bucket rebuilding after reverse-order
activation and verifies identical ordered bucket memberships before and after timing.
These isolated gains are not whole-game FPS claims; ordinary walking did not show a
reliable frame-time improvement.

Walking frame-time ranges overlap (3.983-4.464 ms before; 3.918-4.455 ms after).
Median CPU frame time increased 14.4% for walking and 8.4% for 128 bodies, also with
overlapping ranges; this does not establish a general CPU improvement. Physics-step
ranges were separated: 1.024-1.056 -> 0.983-1.003 ms at 128 bodies and
8.044-8.328 -> 7.230-7.917 ms at 512 bodies. All raw runs, including outliers, are retained.

All 128-body runs measured exactly 300 steps, spawned 128 bodies, reached 400 peak
contacts and ended with 91 sleeping bodies. At 512 bodies, both versions spawned 512,
reached 512 peak active bodies and reached 2328 peak contacts. The existing benchmark ends
on a rendered frame: it can measure additional fixed steps after its 300-step counter
stops. Before runs measured 302-304 steps (46-48 sleeping); after runs measured 301-303
(46-47 sleeping). Compare per-step timings with this endpoint caveat; terminal sleeping
counts at different ticks are not a determinism test. The unchanged recorded physics
hash remains covered by the fixed-step test suite.

The Windows benchmark accepts `--physics-chunks 1..512`; larger targets require a
separately designed workload. Local raw logs, paired CSV, JSON summaries and reproduction
scripts are in `Hellfeather/.duck/robust-system-20261219/`; `summary.json` and
`micro-summary.json` contain this final pass, while `pass1/` retains the earlier run logs.
Navigation's temporary reference
comparison is in `Hellfeather/.duck/path-validation/`; reference implementations are not
part of the shipped game. The initial asset-build wrapper could not replace
`Assets/WarriorUpper.qvoxc` (Windows access denied). Source builds used the existing Duck
build command; asset files were held constant for both versions.
