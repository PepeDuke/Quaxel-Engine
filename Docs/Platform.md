# Platform boundary

Quaxel uses build-time backend binding. Core is independent of the operating
system. Games and engine services call the platform API; only the selected
backend calls native libraries. This does not require Duck interfaces or a
runtime plugin loader.

```text
Hellfeather -> quaxel_engine -> quaxel_core
                             -> quaxel_platform -> quaxel_platform_backend
                                                   Windows OR Headless (Windows or Linux)
```

## Ownership and dependencies

| Module | Source | Responsibility |
| --- | --- | --- |
| quaxel_core | Source/Core | Portable engine state and logic; no platform dependency |
| quaxel_platform | Source/Platform/Api | Public platform-neutral service contract |
| quaxel_platform_backend | Source/Platform/Windows or Headless | One concrete implementation of that contract |
| quaxel_engine | Source/Engine | The main loop; joins core to the platform API |

`Quaxel.dkp` builds core by itself. `Quaxel.Windows.dkp` and
`Quaxel.Headless.dkp` each reference core and select exactly one implementation
of `quaxel_platform_backend`. Their public API source is identical. All backends
implement the same `QuaxelPlatformBackend` function signatures. Missing or
incompatible functions fail when the shared API is compiled. Including two
backend projects is rejected because their module names collide.

Games depend on `quaxel_platform` and `quaxel_core`, never on the backend module.
Duck checks direct module dependencies: importing the shared API does not expose
backend functions. This is an architectural boundary, not a security boundary;
a developer could deliberately add a backend dependency to a manifest.

Platform services sit beside core, not inside it. `quaxel_engine` depends on
both. Backends must not import gameplay or depend on the
shared API, which would introduce a cycle. Core must remain independently
buildable with no window system or native platform libraries.

## Current contract

The public functions are:

- `bool QuaxelPlatform.SupportsWindowing()`
- `bool QuaxelPlatform.GetClockFrequency(long& frequency)`
- `bool QuaxelPlatform.ReadClock(long& ticks)`

Clock outputs must be initialized mutable variables, as required by the current
compiler. Frequency is positive on success; readings are nonnegative ticks.
Failure returns false and clears the output to zero. Compare readings from the
same backend/session and divide their difference by its frequency for seconds.
Clock values are not wall-clock dates.

Windows supplies a performance counter and a resizable main window.
The Windows backend links User32 and Kernel32 and owns the native window handle,
window procedure and message queue processing.

## Main window

Use the following functions on `QuaxelPlatform` from the window-owning thread.
The x64 Windows backend supports one main window per process.

| Function | Behavior |
| --- | --- |
| `OpenWindow(title, width, height, visible)` | Creates a window with a UTF-16 title and positive client dimensions. Returns false on failure or if one is already open. Pass false for a hidden window. |
| `PumpWindow(wait)` | Dispatches pending messages. Pass false to poll or true to sleep until input is available. Returns false on closure, quit, or wait failure. |
| `GetWindowSize(width, height)` | Reads current client dimensions after programmatic or user resizing. Clears both outputs on failure. |
| `ResizeWindow(width, height)` | Requests new client dimensions while preserving position. Returns true on success. |
| `RequestWindowClose()` | Queues a close request. Pump messages to complete it. |
| `IsWindowOpen()` | True while the main window exists, including between runs when a game restarted. |
| `SetWindowIcon(path)` | Shows a `.ico` file on the title bar and taskbar button. A game names one with `WindowIcon()`, and the engine sets it once the window opens. Headless returns false. |
| `CloseWindow()` | Destroys the window immediately and releases its class. Safe to repeat. |
| `SetRedrawHandler(handler)` | Sets a function called during live resize, while the normal loop is blocked. `ClearRedrawHandler()` removes it. The engine uses it to redraw; a game can return a function from `ResizeUi()` to lay out its UI before each redraw. |
| `ConsumeWindowStall()` | Returns true once after a window drag blocked the loop, so that time is not simulated. |

Headless reports false for window capability and operations and zero for size.
`QuaxelEngine.Run` uses this to select its headless path.

## Input

`QuaxelPlatform.IsKeyDown(key)` reports whether a key is held, using `QuaxelKey`
values. The Windows backend tracks key-down and key-up messages. It clears held
keys when the window loses focus or a modal drag starts. Headless builds report
no held keys.

`GetMousePosition(x, y)` reads the last pointer position in client pixels, and
`IsMouseButtonDown()` reports the left button. The Windows backend captures the
mouse while the button is held and releases it on focus loss or a modal drag.
Headless builds report no pointer.

## Files

The platform layer has no file API of its own. Engine and game code use Duck's
built-in `file` type (`Open`, `Read`, `ReadText`, `Create`, `Write`), which works
the same in headless and Windows builds. `QuaxelAssets` searches the working
directory and up to six parents for an asset, so games find their files when run
from a build output directory.

## Voxel occupancy mips

Windows and WebGPU use the same upload directory. Each entry describes one
8 x 8 x 8 brick. A positive entry points to its occupancy mask and colors.
Zero means this brick is empty. A negative entry means the brick belongs to
an empty, aligned cube whose side in cells is the absolute value of the entry.

During the existing Morton traversal, a child is occupied if it contributed
any payload. A parent is occupied if any child is occupied. The uploader
writes the largest empty ancestor into each empty brick slot, clipping writes
to the actual dimensions. A ray that enters an empty 32-cell cube can
stop immediately if its clipped endpoint also lies in the cube. Otherwise
it keeps the original brick crossings, including the face chosen when two
planes meet. This flattened representation uses the existing directory
allocation and rebuilds on the usual dirty upload.
The CPU volume and saved model formats are unchanged.

Primary and shadow rays read the empty region size with the brick lookup. They still
use the original occupancy mask and exact voxel data inside populated bricks.
Point lookups for ambient occlusion and effect collisions treat every
nonpositive entry as empty. GPU-generated effects can still use zero for
individual empty bricks.

## Early voxel depth rejection

Camera volumes still draw in stable nearest-first order. The upper bits of
the trace flags carry the nearest corner depth rounded down to 1/4096,
with one extra step toward the camera. The renderer compares this lower
bound against previously drawn depth before reading the voxel grid.
An equal depth continues to the original hit test.

Once submitted rectangles total half a viewport, the next volume triggers
one current-frame snapshot. Each 8×8 tile stores the farthest depth of its
in-bounds pixels. Even one clear pixel keeps the tile open. The estimate
schedules the reduction only. It never establishes visibility.

Both backends reduce eight adjacent tiles in one 64-lane workgroup. Each
lane reads one column of eight pixels. The group synchronizes once to
combine column maxima. Out-of-bounds lanes still reach the barrier.
Both profilers report this dispatch as `8x8 depth`.

Vulkan stores tile depths after the see-through windows and keeps using
live per-pixel depth. Add the depth pass to `Volume trace` when comparing
with earlier combined timings. WebGPU ends the first scene pass and saves
every pixel depth alongside the tile maxima in one compute pass. It then
loads the color and depth attachments for the remaining draws. The normal depth test stays active.
Depth only gets closer, so a snapshot can miss later opportunities but
cannot hide a newly exposed pixel. Neither backend reuses previous-frame
depth or removes camera-hidden objects from shadow passes.

## Vulkan renderer

The engine starts Vulkan on the window-owning thread. It uploads new and
edited voxel volumes before opening a frame. Volumes are traced nearest
first, so later ones stop early where nearer ones already hit. Each visible
volume dispatches an 8×8 compute shader over its projected screen rectangle.
Rays clip to the volume and stop at the first occupied cell or the closest
depth already written by another volume.

The trace does not shade. For each pixel it writes the voxel color with its
ambient occlusion in the top byte, the depth, and the world normal of the face
it hit as signed bytes. Occlusion comes from the cells around the face and
from the occupancy of 2×2×2 and 4×4×4 blocks further out, all read from the
volume's mask. One lighting pass then shades every pixel with sunlight and
ambient sky light. Sunlight needs a clear path: a shadow ray walks every
caster volume with the same brick and block skipping as the trace. The
casters are bound together as an array of up to 256 storage buffers, which
needs the `shaderStorageBufferArrayDynamicIndexing` device feature. UI is
drawn after lighting, and a transfer copies the finished colors to the
swapchain image for FIFO presentation.

The backend uses one graphics/compute/present queue and one frame in flight.
Resizing recreates the output buffer and swapchain. Volume storage survives
resize and expires when the renderer stops. The low-level indexed graphics
API remains available for explicit graphics clients. Headless builds omit
the Vulkan bindings and link inputs.

## Text contract

Duck `string` is UTF-16 on every platform, using 16-bit code units. Duck `name`
is UTF-8. These are distinct language types; a code unit is not necessarily an
entire Unicode character. Public window titles and text use `string`. Do not
replace this contract with platform-dependent wchar_t/TCHAR storage.

The Windows backend passes UTF-16 titles to CreateWindowExW. Other
backends convert explicitly when their APIs require another encoding. The
conversion, buffer lifetime, and any native terminator requirements belong to
the backend. Core and gameplay do not select encodings based on the OS.

The compiler now implements immutable `name` and `string` values, explicit
encoding conversion and read-only native borrowing. `cstring` remains a separate
immutable, null-terminated UTF-8 literal-pointer interop type. Native string
returns and writable buffers still need ownership and validation support.

## Linux

The headless build runs on Linux; the dedicated server builds from it
(Docs/Multiplayer.md section 20). Build it there with Duck's `./duck`, or from
Windows with `duck build --target linux` and a Linux sysroot (see Duck's
BuildTool/README.md, "Building for Linux"). `Quaxel.Headless.dkp`,
`Quaxel.Server.dkp` and the test projects are the same files on both systems.

The few calls core and the engine make into the system live in
`Source/Platform/Native/<system>/`, and `{system}` in a source pattern picks
the build's own (`Windows` or `Linux`):

| File | Windows | Linux |
| --- | --- | --- |
| `Process.dk` (`QuaxelProcessNative`, in core) | `_wsystem` through cmd.exe, `GetModuleFileNameW`, cmd.exe quoting | `system` through /bin/sh with its exit status decoded, `readlink /proc/self/exe`, sh single quoting |
| `Thread.dk` (`QuaxelThreadNative`, in the engine) | `SetThreadPriority(THREAD_PRIORITY_HIGHEST)` | `setpriority` to nice -5 for the thread, which needs `CAP_SYS_NICE` or an `RLIMIT_NICE` allowance and otherwise leaves it at normal priority |

The audio thread itself (`Native/AudioThread.dk`) is the same everywhere: it
sleeps with Duck's `Sleep`. The web has its own `Process.dk` and audio thread.

The headless backend has no platform clock on any system, so headless runs
behave the same on Windows and Linux; network time comes from
`QuaxelNet.NowTicks()`, which is `CLOCK_MONOTONIC` on Linux.
`Tests/Determinism.dk` holds destruction and physics hashes recorded on
Windows that every system must reproduce.

A windowed Linux backend is not written yet. It would add
`Source/Platform/Linux/` and a `Quaxel.Linux.dkp` that references `Quaxel.dkp`,
compiles the same shared API source, and provides the same backend
module/functions, keeping Wayland or X11, library names and event translation
inside that backend.

## Verification

Run the engine tests with Duck from the repository root. Each platform manifest
runs the core session tests and tests the shared API against its selected backend.
The mock project supplies controlled clock readings and failure results.

```powershell
../Duck/duck.cmd test Quaxel.Headless.dkp
../Duck/duck.cmd test Quaxel.Windows.dkp
../Duck/duck.cmd test Tests/Mock.dkp
```

Run the Windows manifest on Windows. On Linux, run the same commands with
`../Duck/duck`, plus `Quaxel.Server.dkp` and `Tests/NetLoopback.dkp`. Add
`--profile release` to any command to test the optimized build.

For Windows tests, run `./configure-vulkan.ps1` once after installing the
x64 Vulkan SDK. Set `$env:VK_INSTANCE_LAYERS = 'VK_LAYER_KHRONOS_validation'`
and `$env:VK_LAYER_VALIDATE_SYNC = '1'` to enable validation while running
the Duck render, resize and restart test.

`python Tests/platform.py` checks build artifacts and compiler diagnostics,
including headless native dependencies, missing methods, duplicate backends,
and direct dependency boundaries.
