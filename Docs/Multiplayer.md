# Multiplayer master plan

**In progress.** The Windows client and UDP server support accounts,
characters, shared hubs and co-op. See [section 28](#28-windows-hubs-and-co-op-2026-12-18)
for the controls, current limits and two-client regression. Earlier sections
record the design and its implementation history.

The two hard requirements:

1. **No visible lag or rubber-banding** for the local player, at realistic
   internet latency (up to ~150 ms round trip, 2% packet loss, jitter).
2. **Full integration** with the existing systems: the fixed step, the world
   and its nodes, terrain, destruction, rigid-body physics, effects,
   animation, audio, UI, the shot director, input recording, and the Windows,
   web and headless platforms.

---

## 1. Decisions so far

| Topic | Decision |
| --- | --- |
| Character types | **Online** (default) and **Offline**. An offline character is for playing without internet. Nothing moves from offline to online, ever. |
| Online solo play | The client simulates and the **server owns the outcomes**: loot, XP, inventory, quests and trades. |
| Hub (city/overworld) | Fully multiplayer and **no PvP**, a physical lobby. You can see other players there. Leave through waypoints or a "join" menu. |
| Party forming | **Group circles** in the hub, plus the same lobby through a menu group finder. |
| Co-op play | **Server-authoritative** instance servers. |
| Joining | Anyone can join a party in any act. |
| Quest credit | A quest step counts for a member **only if that quest is available to them** (its prerequisites are done). There is no skipping and no auto-complete. An act 1 player who kills the act 2 boss with an act 2 party gets no story credit. |
| Cheating policy | Plausibility checks **flag** suspicious activity, and bans happen later in waves. Item provenance allows rollback. |
| Item transfers | **Database transactions** in an append-only journal. Each item exists once, every move is version-checked, and trades go through escrow. The server can unwind any transaction and everything that followed from it (section 13). |

Dedicated servers (hub, instances, ledger) run on **Linux**.

Open questions are listed in [section 21](#21-open-questions). What Duck
itself needs is in [section 20](#20-duck-and-toolchain-requirements).

---

## 2. Architecture overview

```text
                         ┌──────────────────────────┐
                         │  Login / session service │  issues connect tokens
                         └────────────┬─────────────┘
                                      │
┌──────────┐   UDP / WebTransport     │        ┌───────────────────────────┐
│  Client  │◄────────────────────────►├───────►│  Ledger (authority) svc   │
│ Windows  │                          │        │  characters, items, XP,   │
│   Web    │                          │        │  quests, trades, provenance│
└────┬─────┘                          │        └───────────▲───────────────┘
     │                                │                    │
     │      ┌─────────────────────────┴───┐                │
     ├─────►│ Hub server (headless Quaxel)│────────────────┤
     │      │ one hub layer per process   │                │
     │      └─────────────────────────────┘                │
     │      ┌─────────────────────────────┐                │
     └─────►│ Instance server (headless)  │────────────────┘
            │ one co-op instance/process  │
            └─────────────────────────────┘
     Party service + chat: small, stateless-ish, beside the login service.
```

* **Solo online play** has no game server at all. The client talks to the
  ledger only (section 13).
* **Hub and co-op** run the real game simulation on a **headless Quaxel
  build** (`Quaxel.Headless.dkp`), using the same Duck code as the client.
* **The ledger** is the only place character state is written. Hub and
  instance servers send it requests, as the solo client does.

### Who simulates what

| Space | Player movement | Enemies | Destruction | Debris physics | Loot / XP / quests |
| --- | --- | --- | --- | --- | --- |
| Offline | Client | Client | Client | Client | Client (`LocalAuthority`) |
| Online solo | Client | Client | Client | Client | **Ledger** |
| Hub | Client predicts, **server** decides | none | **Server** (if any) | Each client, cosmetic | **Ledger** |
| Co-op instance | Client predicts, **server** decides | **Server** | **Server** | Each client, cosmetic (section 10) | **Ledger** |

Gameplay physics bodies (traps, crates) in the hub and co-op are simulated
by **one owner client** at a time, and the server relays and validates them
(section 10.4).

---

## 3. Split simulation from presentation

This is the largest integration task and it comes first. A dedicated server
has to run the game's rules without a camera, a renderer, audio or UI. Today
`HellfeatherGame.FixedStep` (Hellfeather/Source/Game/HellfeatherGame.dk) does
everything in one place: it reads keys, resolves movement from the camera,
moves the player, starts effects, plays sounds and applies breaks.

### Target shape

```text
QuaxelGameInstance (unchanged entry point)
└── Game
    ├── Simulation        pure rules; runs on client, server, tests
    │   ├── Step(world, commands[], tick)
    │   ├── MoveStep(...)            shared movement (section 6)
    │   └── emits SimEvents          "break at", "hit", "enemy died", ...
    ├── Presentation      client only
    │   ├── reads SimEvents → effects, audio, camera shake, UI
    │   └── interpolates remote entities (section 8)
    └── CommandBuilder    client only: keys + camera + mouse → PlayerCommand
```

Rules:

* **The simulation never reads `QuaxelInputState`, the camera, the mouse
  or UI state.** It reads `PlayerCommand`s only (section 5).
* **The simulation never calls effects or audio directly.** It emits
  events, and presentation plays them. A server simply drops them. This also
  fixes double effects during reconciliation replays (section 7.4).
* **The simulation's randomness comes from its own seeded stream**
  (section 15). Presentation randomness, such as `SoundRandom` in
  Core/Audio.dk, stays separate.
* Offline play runs the same Simulation with a single local command source.
  **Offline and online are one code path.**

### Done in Hellfeather (2026-12-12)

- **One rules step.** `HellfeatherSim.SimStep(world, intent, dt)` runs the
  rules. It is the same step offline, on the online client, on the server's
  copy (`StepPuppet`), in the engine's networked step (`NetStep`) and in
  tests. `FixedStep` is the client front: screens, console, UI keys and
  panels. It reads keys, mouse and camera into a `HellfeatherIntent`, then
  calls `SimStep`. After the step it does the client-only work (the network
  send, cutscene triggers, the terrain view).
- **The intent** (`Source/Game/Intent.dk`) is all the rules learn from the
  player:
  - where she walks
  - where the cursor points from her, and the point it meets on her ground
  - the slots pressed this step
  - whether H opened a portal

  A command steers the same way (`SteerByCommand`): direction, aim and
  action.
- **Presentation goes through one gateway.** Rules code plays sounds and
  starts effects only through `ShowSound`, `ShowSoundAt`, `ShowSwing`,
  `ShowFootstep`, `ShowEnemyVoice` and `ShowEffect` (`Source/Game/Show.dk`).
  - Each one is a sim event (`HellfeatherPresentationSink`).
  - Nothing plays on the server or in a game without presentation, and a
    replayed step plays each event only once.
  - An effect that isn't shown gets handle 0, which every effect call treats
    as none.
- **Guards:**
  - `RulesShowOnlyThroughShowAndReadOnlyTheIntent` reads every rules file:
    the folders Combat, Enemies, Player, Sim and Items, and the listed rules
    files elsewhere. It fails on a direct `Sfx`/`StartEffect` call or an
    input read outside tests, comments and text. Its probe test proves it
    catches both.
  - `TheWholeRulesStepReplaysAFightFromItsCommands` records 150 steps of a
    walk and a fight as `.qrec` v2, replays them on a fresh game, and
    compares the whole state every step.
  - `CursorAimIsTheSameWhereverSheStands` checks that reading the aim in the
    front gives the same direction as reading it mid-step.
  - The baseline shot traces (ducks, fight, marsh, trip, each with and
    without presentation) replay byte for byte as before the split.
- **Her pose and enemy facing are data** (2026-12-12). The rules no
  longer read her or an enemy's nodes for anything they decide:
  - Her lower body's transform under her place (where it stands, a fall,
    her facing) is `HellfeatherCharacterAnim.VisualPose`; her node shows it.
  - Weapon breaks take her blade from her pose as data
    (`Wardrobe.PoseBladeSegment`): her place, `VisualPose`, her two kept
    clocks and her waist twist, put together with the world's own socket
    math (`QuaxelWorld.SocketFollowTransform`, `SocketLocal`,
    `PoseVolume`). Only the models are read, which the model library
    shares. `HerPoseBladeIsWhereHerDrawnWeaponIs` holds it to her drawn
    weapon through a walk and a fight, and the baselines are byte for byte
    the same.
  - An enemy's facing is `EnemyController.Facing`, turned with
    `FaceEnemy`; a shield's front reads it.
  - Drift checks: a node that doesn't show `VisualPose` or an enemy's
    `Facing` counts in `AnimationDrift` (a `POSE_DRIFT` line), as clips
    already did.
- **The rules have their own container, `HellfeatherSim`** (2026-12-12).
  `HellfeatherGame : QuaxelGameInstance, HellfeatherSim` keeps the screens,
  the camera, music, sounds and the network; the sim keeps the rules' state
  and methods (`Source/Sim/Sim.dk` lists its fields by group):
  - **State:** her (place, health, mana, actions, afflictions, pose),
    enemies, shots, summons and bodies, her bag, gear, runes, passives,
    stash and home, quests, people and waypoints, portals, the ground,
    the step's tick, command, role and event sequence, the shop's stock,
    the conversation she is in, her trips between levels and the story's
    doors and roads.
  - **Methods:** about 600, among them the whole step (`SimStep`,
    `Source/Sim/Step.dk`): strikes and damage, enemies' moves, skills, the
    story step (talk, travel, waypoints, the gate's archers, featherfall),
    using items and places, portals, her mark, level-up, fall and revival,
    breaks, loot and experience.
  - **The gateway is the sim's.** `ShowEvent`, `ShouldPresentEvent` and the
    `Show*` calls decide on the sim; playing a shown event goes through hooks
    (`PlaySound`, `PlaySwing`, `StartShownEffect`, ...) that do nothing on a
    sim and that the game overrides (`Source/Game/Show.dk`). `Presents()` is
    the sim's too.
  - **Hooks where the rules touch the front** (`Source/Sim/Hooks.dk`,
    `Step.dk`), each doing nothing on a sim alone:
    - windows: the stats and quest log, the reward window, the waypoint
      window and the quay board
    - visuals: falling feathers, the quest fanfare, waypoint fires, portal
      swirls, the mark's and a new level's glow, the hub's lights and chalk
      yard on a trip
    - a scene holding her, the music's mourning, telling the online client
      of a predicted break
    - the step's surroundings (music, air, fires, water), HUD, debris and
      the tutorial's tips
  - **A sim on its own runs the whole rules step.** What stays on the game
    is the front end: screens and menus, the camera, cutscenes, sounds,
    accounts and characters, and the online client.
  - **A sim prepares itself and takes the server's commands**
    (2026-12-12). `PrepareSim` (`Source/Sim/Prepare.dk`) builds her
    character, the rolls, the shops, the ground, her, the enemies and the
    items; the game's `Prepare` is `PrepareSim` with its front filled in at
    the same points (view settings, sounds and music, the camera and globes,
    the menu and the connection). `StepPuppet` (`Source/Game/ServerPuppet.dk`)
    is the sim's: on a sim alone it dresses her and runs `SimStep` on the
    command's intent; on the game it still runs `FixedStep`.
    `ASimAloneFightsWhereTheServerPutsHer` holds a bare `HellfeatherSim` to
    preparing, moving where it is put and killing what is in reach.
  - **The server's areas are sims on one shared world** (2026-12-13).
    `HellfeatherAreaRun` holds only `HellfeatherSim Game` (no `HellfeatherGame`
    and no per-player `QuaxelWorld`). All areas share the server's single
    read-only `QuaxelWorld`, `QuaxelTerrainShapes`, `QuaxelTerrainFootprints`,
    and a pre-built `HellfeatherServerTemplate` (`Source/Sim/ServerTemplate.dk`),
    keeping only their own chunk heights/carves and broken placement overlays.
    `Hellfeather.Server.dkp` excludes `Source/Show/**` plus 23 pure
    presentation files (music, menus, cutscenes, globes, HUD voxels, auto-map,
    atmosphere, fires, water, weather, quest fanfare, options, online shot,
    quest export and client hooks). One difference from before: a scene no
    longer holds the server's copy still while the client plays it (the client
    sends no steering then, but enemies near her keep moving on the server).
  - The baselines replay byte for byte after each move, and the game, server
    and loopback tests pass.
- **Not covered by this split:**
  - UI sounds (`Sfx.Queue`) and purely visual systems (water, fires, the
    hub's lights, cutscenes) call presentation directly. They aren't rules.
  - The server can't forward events to clients yet: an effect's style isn't
    a sendable id. Section 11 needs that.

### Engine-side changes

* `QuaxelGameInstance.FixedStep(world, input, dt)` stays for compatibility.
  A networked game overrides a new hook instead:
  `NetStep(QuaxelWorld& world, QuaxelTickContext& tick)`, where the context
  carries the tick number, the commands for that tick, and whether the
  step is a **replay** (section 7.4).
* `world.AdvanceAnimations`, `AdvanceEffects` and `UpdateSockets` keep their
  order in `QuaxelEngine.Step`. Animation is **simulation**, not
  presentation, because gameplay reads animation frames (Hellfeather's
  `StepWeaponBreak` uses the upper-body animator frame). The headless server
  must therefore load clips and advance animators.
  `AdvanceEffects` is presentation and is skipped on servers.

---

## 4. Ticks and clocks

The fixed step is already the shared language:
`Quaxel.FixedDeltaSeconds()` is 1/60 s (Core/Runtime.dk).

| Rate | Value | Why |
| --- | --- | --- |
| Simulation tick | **60 Hz**, everywhere | Unchanged; matches the existing fixed step. |
| Client → server commands | 60 Hz of commands, sent as **30 packets/s** (2 new commands each, plus redundancy) | Halves the packet count without adding delay to any command. |
| Server → client snapshots | Hub **20 Hz**, co-op **30 Hz** | Interpolation hides the gap (section 8). |

### Tick numbers

Every simulation step has a 32-bit `Tick`. Commands, snapshots, events and
scheduled effects all refer to ticks, never to wall-clock time.

### Net clock mode for `QuaxelFixedStepper`

Today the stepper **drops** time beyond `MaxStepsPerFrame()` (5) after a
hitch (Core/FixedStep.dk, Engine.dk `MaxStepsPerFrame`). That is right for
single-player. Online it would make the client fall behind the server's tick
without noticing. Add a net mode:

* **Catch up** instead of dropping, up to a larger limit (for example 30
  steps), spread over several frames. Rendering keeps going.
* Past that limit, **resync** explicitly: the client asks the server for the
  current tick, jumps there and reconciles. It never drifts silently.
* **Time dilation:** the client step length is scaled by ±0–5% from the
  server's feedback (section 7.2), so the client tick slides smoothly
  instead of jumping.
* `ConsumeWindowStall()` (window drag) and minimize, which today call
  `stepper.Reset`, go through the same catch-up/resync path in net mode.

### Render interpolation for the local player

The renderer currently shows the state of the last completed step. In net
mode the stepper also exposes `Alpha` (the leftover fraction of a step), and
presentation draws the local player between the previous and current
predicted states. This removes 60 Hz stepping judder on high refresh-rate
screens. It's worth having offline too. **Not done yet:** Hellfeather
doesn't override `RenderAlpha`.

### Done (2026-12-12)

* **Engine:** `QuaxelFixedStepper` net mode (catch-up up to 30 steps,
  `NeedsResync`, ±5% `TimeDilation`, `Alpha`), `QuaxelTickContext`, and
  `QuaxelLoopbackLink` with `QuaxelNetSimConfig` (latency, jitter, loss,
  duplication, seed), tested on a toy mover in `Tests/NetLoopback.dk`.
* **Hellfeather's real client over the loopback link:**
  `HellfeatherOnlineClient.Loopback` (a tracked `QuaxelLoopbackLink*`)
  replaces the UDP socket and its clock, and `OnlineClientConnectLoopback`
  connects with the same handshake and pinned server key.
* **The server's move step is shared:** `HellfeatherServerMoves.TakeCommand`
  (Source/Game/MoveStep.dk) starts a dash from her command, then
  `StepPlayerMove` moves her. `HellfeatherServerMain`, the loopback test and
  the client's reconciliation all use it.
* **Test:** `Hellfeather.Loopback.dkp` (`Tests/Loopback/OnlineLoopback.dk`).
  It runs her real game as the client and a `QuaxelNetServer` with its own
  copy of the level, in one process, at 150 ms round trip, 10 ms jitter and
  2% loss. Over 15 s of walking and dashing there are **0 corrections** and
  0 late commands. A second test makes the server dash her shorter and sees
  corrections, so the zero is real.
* **Found and fixed by it:**
  * The command said Dash whenever she asked, even when her rules refused
    (not learned, cooldown, mana, frostbite), and the server dashed her
    anyway. Now it says Dash only on the step her dash started.
  * Her dash ran along her exact aim, the server's along the aim as sent.
    Hers now uses the sent aim too.
  * Reconciliation replayed from her *current* dash timer, and never started
    a dash. Snapshots carry no timers, so the client keeps its own move state
    for the last 128 ticks (`PastMoves`). A replay starts from the state at
    the snapshot's tick, takes each command as the server does, and writes
    the dash back.

---

## 5. Commands replace raw input

`QuaxelInputState` (256 key bits, Core/Input.dk) stays as the device layer. The
client's **CommandBuilder** turns keys, camera and mouse into one
`PlayerCommand` per tick. That is all the simulation and the network ever see.

```text
PlayerCommand                    wire size ≈ 10–14 bytes before compression
  uint   Tick
  short  MoveX, MoveZ   world-space XZ move direction, length ≤ 1, quantized 1/32767
  short  AimYaw         world-space aim direction (0..65535 ↔ 0..2π)
  short  AimDistance    cm, for ground-targeted abilities; 0 = none
  ushort Buttons        bitfield: dash, primary, secondary, ability 1..N, interact
  byte   ActionSeq      increments on each new press (see below)
```

* **World space, not camera space.** Hellfeather resolves movement with
  `HellfeatherMovement.Direction(camera, input)` and the dash with
  `ResolvePlayerAim(...)` from the cursor. Both move into the CommandBuilder,
  so the server never needs the camera or cursor.
* **Presses are edges, not levels.** A tap that starts and ends between two
  packets must not be lost. `ActionSeq` and per-action press counters make
  "pressed once" survive any packet loss.
* **Click-to-move** and pathing are resolved on the client into per-tick
  directions.
* **Input recording:** `QuaxelInputRecorder` (Engine/InputLog.dk, `.qrec` v1)
  gets a v2 format that stores `PlayerCommand`s. The same file then serves
  shots and capture (as today), bug reports, desync debugging (section 17)
  and replay audits (section 13).
* **Shot director:** `shot.Step` injects into `QuaxelInputState` today. It
  keeps doing that, and the CommandBuilder turns the result into commands, so
  scripted shots also work in networked sessions.

---

## 6. Shared movement

One pure function, compiled into both the client and the server:

```text
MoveState MoveStep(MoveState s, PlayerCommand c, MoveContext ctx)
```

* `MoveState` holds **everything that affects next tick's position**. For
  Hellfeather today that is: `Position`, the smoothed `Velocity`
  (`controller.Anim.StepVelocity` feeds into movement, so it is gameplay
  state, not animation), `DashSeconds`, `DashDirection`, the thrust state
  (`StepThrustMovement`), the current speed multipliers (move speed stat,
  `PlayerAfflictions.Slow`, `HinderedPace`, `Hobbled`), `talking`, and a
  `MoveMode` plus `TeleportCounter` for movement the server starts (section 9).
* `MoveContext` gives read-only access to the world it collides with:
  terrain (`Terrain.MoveCircle`, `GroundY`, `IsBlockedColumn`) and the static
  collision the server also has.
* **No hidden inputs:** no frame time, no globals, no camera, no RNG. Every
  value comes from `MoveState`, `PlayerCommand` or `MoveContext`.
* **Players do not collide with each other** anywhere (hub, co-op).
  Predicting against another player's uncertain position is the classic
  source of rubber-banding, and this removes it completely.
* **Players do not collide with debris.** That's already true:
  `Terrain.MoveCircle` tests terrain columns only, not `PhysicsBodies`. Keep
  it that way as a hard rule (section 10).

A unit test runs `MoveStep` over recorded command streams and checks the
result against a stored hash on every platform build (Windows, web, headless).
That turns "the client and server move differently" into a failing test
instead of in-game rubber-banding.

---

## 7. Local player: prediction and reconciliation

### 7.1 Client

1. Each tick: build a command, run `MoveStep` **immediately**, and store
   `(tick, command, MoveState)` in a 256-entry ring buffer (~4 s).
2. Send the newest commands plus the last **5** (redundancy) in every
   packet. One lost packet then costs nothing, and even three in a row cost
   nothing.

### 7.2 Server

* A **jitter buffer** of commands per player. Each server tick consumes
  exactly one command per player.
* Late or missing command: **repeat the last command** for up to 6 ticks
  (with button edges cleared), then use an empty command. The server records
  which ticks were guessed.
* Command for a tick already simulated: dropped.
* **More commands than ticks:** the buffer has a hard cap, and the server
  never runs two commands for one player in one tick. Speed hacks cannot
  work.
* Each snapshot carries, for that player: `LastProcessedTick`, the
  authoritative `MoveState` at that tick, and the **buffer depth**. The client
  uses the depth for time dilation, aiming for 1–2 commands of buffer. That's
  just enough to absorb jitter without adding delay.

### 7.3 Reconciliation

When a snapshot arrives for tick T:

1. Compare the server `MoveState` with the stored prediction for T.
2. If they're equal within epsilon (position < 1 mm, timers exact): **do
   nothing.** This should be the case more than 99.9% of the time.
3. Otherwise: set the state at T to the server's, then **replay** stored
   commands T+1 … now through `MoveStep`.
4. The **visual** position does not jump. The difference between the old and
   new predicted position becomes a render offset that decays over ~150 ms
   (exponential, as `QuaxelAngle.Damp` does). Above 3 m, or after a teleport,
   it snaps.

### 7.4 Replays are silent

Replayed ticks run with `tick.IsReplay = true`. The simulation emits events as
usual, but presentation ignores replay events it has already shown (each
event has a stable id: tick + source + sequence). No double footstep sounds,
dust puffs or break effects.

---

## 8. Remote entities: interpolation

Other players, and in co-op enemies and projectiles:

* Rendered **~100 ms in the past** (2 snapshots at 20 Hz, 3 at 30 Hz),
  interpolating between the two snapshots around render time. The delay
  adapts to measured jitter, within 50–200 ms.
* Snapshots late: **extrapolate** from the last velocity for at most 150 ms,
  then hold position. Never extrapolate through terrain: clamp with
  `MoveCircle`.
* **Animation follows interpolated velocity.** `QuaxelBlendSpace2D`
  (Core/Locomotion.dk) already takes a 2D velocity and picks clips with
  hysteresis, so remote characters get correct walk, run and strafe with no
  extra data. Discrete actions (swing, dash, cast) arrive as events with a
  start tick, and the animator is moved on by the time already passed with
  `world.SkipAnimation(node, seconds)`, which already exists and doesn't
  report the skipped clip calls.
* Entities enter and leave by **interest management** (section 12) with a
  short fade, never a pop.

---

## 9. Movement the server starts

Teleports (waypoints), knockback, stuns, roots, slows, cutscenes and
dialogue.

### Scheduled effects: the main anti-rubber-band tool

The client runs **ahead** of the server. When the server decides at tick T
that a player is slowed, the client has already predicted past T without the
slow, so a correction is unavoidable. Instead, **the server schedules the
effect for a future tick**:

```text
StatusEffect { Kind = Slow, Amount = 30, StartTick = T + Lead, EndTick = ... }
Lead = the player's current command lead + 2 ticks of margin
```

The event reaches the client **before** the client simulates `StartTick`.
Prediction includes it from the start, so there is **no correction at all**.
The cost is that the effect lands about half a round trip later. Players
can't notice that for slows, stuns and roots. Use it for **every** status
effect that affects movement.

### Unavoidable ones

* **Knockback from an enemy hit in co-op:** also scheduled (Lead ticks), and
  the hit animation and sound play at once on the client, so it still feels
  immediate.
* **Teleport:** state changes `TeleportCounter`. Reconciliation sees a
  changed counter and **snaps** with a short fade or effect, which hides it.
  This is a deliberate snap, not rubber-banding.
* **Dialogue (`talking`):** it is part of `MoveState`. It starts from an
  interact button the client predicts itself, so there's no delay.

---

## 10. Physics bodies and destruction

The engine has two very different kinds of "physics":

1. **Destruction:** `QuaxelTerrain.ApplyBreak(world, QuaxelBreakRequest)`
   (Core/Physics/Destruction.dk) carves terrain columns, placements and
   destructible nodes. It changes **what players walk on and through**
   (`IsBlockedColumn`, `GroundY`), and it is **gameplay**.
2. **Debris rigid bodies:** clumps spawned by destruction and simulated by
   `QuaxelTerrain.StepPhysics` (Core/Physics/PhysicsWorld.dk, Solver.dk,
   Collision.dk), 6-iteration sequential impulse, pooled volumes, chunk-based
   sleep. Today they collide with terrain, placements and each other, **not
   with players**, and they don't deal damage. They're **visual**.

Each gets the strategy that fits it.

### 10.1 Destruction: replicate the request, not the voxels

A break is fully described by its `QuaxelBreakRequest` (shape, origin,
direction, radius, power, flags, impulse, `CarveNoise`, clump settings):
about **60–80 bytes**. The carve itself is a deterministic function of the
voxel state and the request. Its "noise" comes from `DestructCellHash(x, y,
z)`, a positional hash, not a random generator.

**Server:**

1. Applies the break at tick T in its own simulation.
2. Broadcasts `BreakEvent { Id, Tick, Request, ChunkHashesAfter[] }` on the
   **reliable ordered** channel to every client whose interest area contains
   it.

**Client:**

1. Applies the same request to its own terrain at once (or at the predicted
   tick, see 10.2).
2. Hashes the affected chunks and compares them with `ChunkHashesAfter`. The
   chunks already track `ChangeRevision`. The hash covers voxel contents.
3. **Mismatch** (float differences between CPUs or compilers, a missed
   event): the client asks for those chunks' **authoritative voxel data**,
   delta-compressed and gzipped (Core/Data/Gzip.dk already exists), and
   replaces them. This is the safety net that makes destruction **never
   permanently desync**, even if determinism fails.

**Determinism work** that makes mismatches rare rather than routine:

* All voxel-index iteration in the carve and flood-fill stays in a fixed
  order (it already is: it's array and loop based).
* `PointInBreakRequest` and the shape tests are float. Compute them in a
  **fixed-point or integer cell space** relative to the chunk, or at least
  avoid fused multiply-add and fast-math differences between the Windows,
  web (wasm) and headless builds. A hash-check test (section 17) proves it.
* The Voronoi clump split in the carve and `jx/jy/jz` jitter already use
  `DestructCellHash`. Keep **every** random-looking choice in destruction on
  positional hashes, never on a running generator, so applying events in a
  different order still gives the same result.

### 10.2 Predicting your own breaks

Hellfeather's dash calls `ApplyWorldBreak` **every tick** of the dash
(`MakeDash`), and attacks carve with `MakeCleaveArc`. If the client waited
for the server, a dash through a fence would be blocked for one round trip
and then slip through: that's rubber-banding.

So **breaks from the local player's own commands are predicted:**

* The client applies them in its simulation at the predicted tick, tagged
  `PredictedBreakId = (tick, action seq)`.
* The server makes the same break from the same command and echoes the same
  id. When the echo arrives the client **does nothing**, because it was
  already applied. The chunk hash is still checked.
* **If the server rejects it** (rare: for example the fence had already been
  broken by someone else, so the voxels differ), the chunk hash differs, and
  the client resyncs the chunk with authoritative data. The movement
  reconciliation, which uses the corrected terrain, fixes the position.

**Reconciliation and terrain:** replaying `MoveStep` uses the current
terrain, not the terrain as it was at each past tick. Rewinding terrain
would cost too much. The error this causes is limited to the few ticks
between a remote break's server tick and its arrival, and only when the
player is touching exactly those voxels. The smoothing in 7.3 hides it.
This is an accepted, measured exception (section 17 metric
`TerrainReplayCorrections`).

### 10.3 Debris rigid bodies: simulated locally, never replicated

* Each client spawns debris from the **break events** it applies, using
  the request's impulse fields, and runs `StepPhysics` locally as it does
  today. **The server does not simulate debris at all.** That saves the most
  expensive part of physics on the server. `CarveToDebris = false` is not
  enough, because it only covers directly carved voxels, and detached
  islands still become clumps. A new terrain flag, `SpawnDebris = false`,
  makes `ApplyBreak` remove those islands with no bodies or volumes spawned.
* Different clients may see a clump land a few centimetres apart. That's
  fine, by the rule below.

**Hard rule: debris never affects gameplay.** It does not block players or
enemies, deals no damage and triggers nothing. This already holds for
players (`MoveCircle` ignores bodies). The plan makes it an explicit engine
flag, `QuaxelRigidBody.Gameplay = false`, and the simulation asserts it
never reads a cosmetic body.

Effects of existing physics behaviour per client:

* **Pool eviction** (`EvictOnePhysicsBody`, `MaxPhysicsBodies`, focus
  `PhysicsFocusPosition`) and **chunk eviction** (`DrainEvictedChunks`) depend
  on each client's camera, so they differ per client. That's fine for
  cosmetic debris.
* A later break that hits debris (`ApplyBreak` also hits "dynamic rigid-body
  debris") only affects the **cosmetic** copy on each client. The server's
  break doesn't include debris, so chunk hashes cover terrain and placements
  only.
* GPU voxel particles (`MinClumpVoxels` overflow, `QuaxelEffectStyle`) are
  presentation, as today.

### 10.4 Physics objects that do affect gameplay: client ownership

A rolling boulder trap, a pushable crate, a collapsing bridge that people
stand on: none exist yet, but the design is ready for them. The goal is to
keep their simulation **off the server**, without letting clients decide
outcomes.

**Rule: a client may decide where a thing is, never what it is worth.**

#### Why not average client reports

Averaging what several clients report was considered and rejected:

* One modified client can pull the average wherever it wants. In a party
  of 2–4 that's 25–50% of the vote.
* The average of two valid states is often invalid. Body left of a pillar
  plus body right of the pillar averages to inside the pillar.
* Reports come from different ticks because each client has different
  latency.
* Settling disagreements still needs the server to run physics.

#### Ownership

Every body flagged `Gameplay = true` has a `NetId` and **exactly one owner
at a time**. The owner is one client, or the server as a fallback.

* **The server assigns the owner:**
  1. The player who interacts with the body (pushes it, triggers it,
     stands on it): the owner changes on first contact.
  2. Otherwise, the nearest player within the body's interest radius.
  3. Otherwise, nobody: the body is put to sleep (it usually already is).
  4. **The server owns it** only when needed: the owner disconnects in the
     middle of an important motion, two players fight over it every few
     ticks (see hysteresis below), or the owner is under investigation.
* **Hysteresis:** ownership only moves when the new candidate has had
  contact for at least 10 ticks, or the old owner has had none for 30.
  This stops ownership flipping back and forth between two players pushing
  the same crate.
* **Handover:** the server sends `OwnerChange { NetId, NewOwner, FromTick,
  State }`. The new owner starts from the last validated state, and nobody
  ever simulates "from nothing".

#### What each machine does

| Machine | Does |
| --- | --- |
| **Owner client** | Runs `StepPhysics` on the body as part of its predicted simulation, so the body reacts to its own character **with no delay**. Sends the body's state at the snapshot rate while awake, and nothing while asleep. |
| **Other clients** | Also simulate the body locally (so it moves smoothly between updates), and are pulled toward the owner's state with a soft correction: position error spread over ~200 ms, velocity matched at once. Snap above 2 m. |
| **Server** | **Relays** the owner's state to the other clients and **validates** it. It does **not** run physics for the body. |

The state message is the same as any physics snapshot: position (quantized
to mm), orientation (smallest-three, 3×10 bits), linear and angular velocity,
and the `Sleeping` bit. The engine already tracks sleep with `Sleeping` and
`ChunkRevisionChecksum`, so resting bodies cost nothing.

#### Server validation (cheap checks, no physics step)

Per update from an owner:

* **Speed:** linear speed ≤ the engine cap (`StepPhysics` already clamps it
  to 28 m/s) and angular speed ≤ 18 rad/s. The change since the last update
  must fit `gravity × dt` plus a bounded contact impulse.
* **Continuity:** the new position must be reachable from the last one at
  that speed. No teleporting.
* **World:** the body's centre must not be inside solid terrain
  (`IsBlockedColumn` and the height map, which the server has).
* **Wake rules:** a sleeping body may only wake from contact with the
  owner's character, a break event, or another awake body nearby.

A failed check **rejects that update**. The server sends the last valid
state as a correction, and records a **strike** against the owner. Several
strikes move ownership to the server and **flag** the player (section 13
policy: flag now, act later).

#### Witnesses: catching cheats without voting

Non-owner clients already simulate the body locally. Every ~1 s each sends
a small hash of the body's position (quantized to 10 cm) at a given tick.
When an owner's reports keep disagreeing with **all** witnesses, the owner
is flagged. Witnesses never change the body; they only produce evidence.
The server can additionally re-simulate a **small random sample** of a
body's steps (about 1%) on a low-priority thread to check the owner.

#### Outcomes stay on the server

A body can be client-owned, but **what it does** is never trusted:

* **Damage, kills and breaks caused by a body** are decided by the server
  from the **validated** state: "was the boulder within 1 m of the enemy at
  that tick, moving at least X m/s?" That's one distance check, not a
  simulation.
* Pressure plates, doors and other triggers that a body sets off are
  checked the same way.
* Loot, XP and quests never depend on a client-owned value.

#### Limits

* At most **32 awake gameplay bodies** per instance. More than that is a
  level design problem.
* Players stand on client-owned bodies (a bridge) only when the same client
  owns both the body and itself. A body that other players stand on is
  owned by the server, because predicting your character on someone else's
  body is a rubber-banding source.

#### What this means for the server

| Kind of physics | Server cost |
| --- | --- |
| Debris (10.3) | **None.** Not simulated, not sent. |
| Gameplay bodies, client-owned | **Relay + a few comparisons** per update. |
| Gameplay bodies, server fallback | Normal `StepPhysics`, but only for the few bodies in fallback. |

### 10.5 Joining a world that already has damage

A player entering a hub layer or co-op instance late needs the current
terrain. The server keeps, per chunk, either the **list of break events**
applied since the seed (when short) or the **current voxel data**,
delta-encoded against the seed-generated chunk and gzipped. It sends
whichever is smaller, chunk by chunk, nearest first. Debris is **not** sent:
the late joiner sees settled rubble from the replayed events, or none,
which is fine because it's cosmetic.

---

## 11. Enemies and combat (co-op instances)

* **Enemies run on the server only.** AI, pathing and attacks (today in
  Hellfeather/Source/Enemies and the enemy loop in HellfeatherGame) move
  into the Simulation, and clients interpolate them (section 8).
* **Enemies are the main server cost, so they're budgeted:**
  - AI **decisions** (target choice, which attack, new path) run at
    10–20 Hz, staggered across enemies. **Movement and attacks** still step
    at 60 Hz, so nothing looks slower.
  - Enemies with no player within their wake radius are **fully asleep**:
    no AI, no movement, no snapshots.
  - Paths are cached per area and shared between enemies with the same
    goal.
* **Local attacks feel instant:** pressing attack starts the swing
  animation, sound and the local break (10.2) at once. The **hit** (damage,
  death) is decided by the server.
* **Lag compensation:** the server keeps ~1 s of enemy position history. It
  checks the player's attack against enemies **as that player saw them**
  (their render time = their tick − interpolation delay). Limit: rewind at
  most 200 ms, so players with high ping can't hit things far in the past.
* **Hit confirmation:** the client may show a predicted hit flash and number
  (style decision: show it greyed until confirmed, or only on confirm).
  Deaths and loot only appear when the server confirms.
* **Animation-driven gameplay** (`AnimationCall`, frame checks in
  `StepWeaponBreak`): runs in the server's simulation. The headless build
  loads the voxel clips (without GPU upload) so frames and calls match.
* **Enemy attacks on players:** server-decided, and the damage and knockback
  use **scheduled effects** (section 9), so they don't snap the player.
* **Projectiles:** the owner's client predicts its own arrow (spawned at
  once, simulated with the same code). The server spawns the authoritative
  one, and the predicted one blends into it when it arrives, matched by
  `(owner, tick, action seq)`. Enemy projectiles are simulated on clients
  from a spawn event (origin, direction, speed, start tick), forwarded to the
  current time, with no per-tick snapshots.
* **Party scaling and hybrid loot (2026-12-13):** Co-op instances support
  up to **5 players**. Enemy max HP scales by `+50%` per additional member
  (`1.0x` solo → `3.0x` at 5 players), XP is shared within 45 m with a
  per-kill cap for under-leveled helpers (25% of current level bar per
  normal/rare kill, 50% per boss kill), and quest credit runs through the
  ledger per member (`Counts` vs `HelpOnly`). **Loot is hybrid**: enemy kill
  drops are **personal and instanced** (`OwnerCharacterId = member`, visible
  and pickable only by that member). **Identified items** dropped by a player
  are public (`OwnerCharacterId = 0`) and go to the first successful claimant.
  Unidentified finds stay personal because the seal belongs to the owner's
  vault. The server tells the owner to identify the item before sharing.

---

## 12. Hub specifics

* **Layers:** one headless process per hub layer, 50–100 players. Friends
  and party members are put in the same layer, and players can join a
  friend's layer.
* **Interest management:** each client only receives entities within a
  radius (for example 60 m). Updates are prioritized: nearby players every
  snapshot, distant ones every 2nd–4th, chosen by a per-entity priority
  accumulator so nobody starves.
* **No combat, no enemies.** The hub server is cheap: movement, emotes, chat
  and interaction. Vendors, stash, trade and crafting are ledger calls.
* **Group circles:** a trigger volume in the hub. Standing in one joins the
  party lobby in the party service. The circle shows `2/5 · Act 2 – <quest>`
  and each member's quest status ("Counts" / "Help only"). The leader starts
  it, the party service asks for an instance server, and everyone is
  teleported (section 9) and handed a connect token for the instance.
* **Offline characters** load the same hub scene with no other players and
  `LocalAuthority`.

---

## 13. Online solo play and the ledger

### Authority interface

Everything the server owns sits behind one interface. The client and
simulation call it the same way in every mode:

```text
Authority
  EnterArea(areaId)               -> AreaSeed, InstanceId
  ReportKill(instanceId, monsterId, tick)
  RollLoot(...)                   (server-side only in online mode)
  Pickup / Equip / Sell / Stash / Craft / Trade
  AwardXp(...)
  QuestStepCompleted(questId, step)
```

* `LocalAuthority`: offline characters. Same code, in-process, writes
  Hellfeather/Source/Game/Saves.dk saves.
* `RemoteAuthority`: online characters. The ledger service runs the same Duck
  rules code.

### Rewards are reported as facts (**done** in Hellfeather, 2026-12-09)

The game never says what it earned. It reports what happened, and the
authority decides the grant with the rules both sides run
(Hellfeather/Source/Game/Grants.dk):

* A fact (`HellfeatherGrantFact`): a reply chosen, a quest moment
  (`HellfeatherQuestEvent`: a quest fight won, the archive saved or burnt, a
  frame cut), an enemy slain or freed (by kind; experience from the enemy
  table).
* The rules (`HellfeatherGrantRules.Decide`): every amount of experience,
  gold, items given and rewards offered. Quest code calls `EarnReply` or
  `EarnEvent` where it used to add them itself; a kill calls `EarnEnemy`, and
  the grant says whether loot drops.
* `HellfeatherLocalAuthority.Submit` records the fact (`ReportKill` or
  `QuestStepCompleted`) and returns the grant, which `ApplyGrant` applies in
  a fixed order: gold, items, offer, experience, loot. A `RemoteAuthority`
  will send the fact and apply the grant the ledger returns.

Trades are facts too (2026-12-10): shop and hoard buys and sells, a hoard
reroll, ground pickups (gold, feathers, items), buying a home, the gold a
thief's strike takes and carving a blank rune. The fact names the item and
its mods; the rules price it from `HellfeatherShop` (a shop asks four times
what it pays), so the game no longer changes gold or feathers anywhere
outside `ApplyPurse`. These go through `Settle`, which needs no world, and
`LocalAuthority` counts them in `TradesReported`: online each becomes a
ledger transaction. A grant can now also spend items (the blank rune, Edda's
twelve feathers) and pay or take feathers.

The authority makes the rolls (2026-12-10). `HellfeatherLocalAuthority`
owns a random stream (`SeedRolls`, from the run seed when pinned, and
reseeded by a movie script's `reseed`), and the rules take it
(`DecideWith(fact, rolls)`): what a thief's strike takes, which rune a blank
one carves into, and a hoard find's rarity and mods, which come back in the
grant (`ItemMods`). Facts carry no rolls. Every merchant's shelves are
stocked from seeds the authority issues (`IssueStockSeed`, at the start and
on each level-up's restock), and a hoard reroll's grant carries the seed for
the new finds, so the server can rebuild any shelf from its own seeds.

Still decided on the client: which bag slot or shelf an item lands on. That
needs the authority to hold the bag and stash, with every item move (drag,
equip, belt, quiver, stash, drop) reported as a fact: the item-moves ledger,
the next step.

Loot is rolled from the authority's stream (**done**, 2026-12-10). A slain
enemy's drops are a rule on the shared enemy table
(Hellfeather/Source/Enemies/LootRules.dk): `EnemyTable.RollKillLoot(request,
rolls)` gives its gear and mods, quest items, coins, potions and arrows, and
`RollKillFeathers` its black feathers. The request holds what the drops
depend on: the kind, the area level and table, a movie script's promised
drop, and the quest items she already has. Offline the game borrows the
authority's stream (`LendRolls`, then `KeepRolls`), because the table lives
with the game; online the server runs the same rule with its own stream and
sends the drops. The game only lays them around the corpse. Where a
Featherfall feather settles is the authority's roll too.
`Spawner.LootRandom` now only turns wandering enemies.

Costs are facts too (2026-12-10): a skill or potion that uses an item
(`UseAction`: a potion, or a skill's black feathers), each arrow a shot takes
(`Shoot`) and each raven portal opened (`UsePortal`). The grant says what is
used up (`Uses`/`UseCount`, `Arrow`, `Portals`) and `ApplyPurse` takes it;
nothing else in the game uses up an item. Mana and cooldowns stay in the
simulation. Only actions that use an item are reported, not every swing.

Identifying is the authority's (2026-12-10). An unidentified find reaches
the game with only its rarity and a ticket (`HellfeatherItemMods.Sealed`);
the authority keeps its mods in a vault (`Seal`). Holding the right button
over it reports an `Identify` fact with the ticket, and the grant brings the
mods (`Unseal`, once); if the authority will not reveal them it stays
unidentified. A client therefore cannot read a rare's mods before it is
identified. Offline the vault is saved with the character (`authority` in
the save); finds from older saves carry their mods and identify as before.
The vault keeps a sold or destroyed find's mods until it is identified,
which it then never is: online the ledger drops them with the item.

Cheats and shortcuts work only offline (2026-12-10). `PlaysOnline()` is true
when the game is a client (connected or connecting) or its authority is
online. Then the console refuses `give` and `testmode` and switches test
mode off; the command-line shortcuts `--hoard`, `--elements`,
`--featherfall` and `--start` are dropped as the game starts; movie scripts
are refused by the game's hooks, and their god mode is ignored.

### Item transactions: no duplication possible

Every change to items, gold or stash is a **database transaction** in the
ledger, recorded in an append-only **journal** that the server can unwind.
Duplication is prevented by the data model, not by catching dupers after
the fact.

#### Data model

```text
Item         ItemId (128-bit, ledger-issued, never reused)
             Template, Rolls (affixes, quality), CreatedBy (TxId)
             Owner (CharacterId | Account stash | Escrow TxId | Ground InstanceId)
             Location (bag slot, stash tab/slot, equip slot)
             Version (incremented by every change)
             Status (Live | Consumed | Destroyed | Quarantined)

Balance      (CharacterId or Account, Currency) → Amount, Version

Tx           TxId, Kind, Actor, RequestId, Created, State (Pending | Committed | Reverted)
             Entries: [ItemMoved(ItemId, from, to, version) |
                       ItemCreated(ItemId, source) |
                       ItemDestroyed(ItemId, reason) |
                       BalanceChanged(owner, currency, delta)]
             RevertedBy (TxId) / Reverts (TxId)
```

#### Invariants (enforced by the database, not by game code)

1. **An item exists exactly once.** `ItemId` is the primary key, and an item
   has **one owner and one location**. Duplicating an item would mean two
   rows with the same key, which the database refuses.
2. **Items are only created by the ledger**, inside a transaction with a
   recorded source (`ItemCreated`: loot roll, crafting, vendor, quest
   reward). Clients and game servers can never create one.
3. **Every move checks the version:** `UPDATE Item SET Owner = B, Version =
   v + 1 WHERE ItemId = X AND Owner = A AND Version = v`. If anything moved
   the item in between, zero rows change and the **whole transaction
   aborts**. Two simultaneous requests for one item can't both succeed.
4. **Balances never go below zero** (a database check constraint), and
   changes use the same version check.
5. **All entries of one transaction commit together or not at all.**
   There's never "removed from A but not yet added to B" (the classic
   crash-dupe) and never "added to B and still on A".
6. **The journal is append-only.** Rows are never edited or deleted.
   Current item and balance rows are a cache of the journal, and can always
   be rebuilt from it and checked against it.

#### Exactly once: idempotent requests

Network retries are the most common dupe source. Every request carries a
client-generated **`RequestId`**, unique per character. The ledger stores it
with the transaction:

* The same `RequestId` arriving again returns the **original result**
  without running the transaction again.
* A client that timed out simply resends. It can never "sell twice" or
  "pick up twice".

#### One writer per character

All requests for one character are processed **in order by one ledger
worker** (requests are partitioned by `CharacterId`). Version checks
(invariant 3) are still the real guarantee. Serializing per character
just means conflicts are rare and the errors a player sees make sense.

#### Trades: escrow in two steps

A trade between characters A and B:

1. **Lock (Tx 1):** each offered item and amount moves from its owner into
   `Escrow(TradeId)`, with version checks. From now on neither player can
   use, sell, drop or stash them, because they no longer own them.
2. Both players see the final offer. Either one changing anything
   **cancels and restarts** the trade (back to step 1 with new versions).
3. **Both confirm, then commit (Tx 2):** escrow items go to their new
   owners, in one transaction.
4. **Cancel, timeout (60 s) or disconnect:** a transaction returns the
   escrow to the original owners.

Escrow is never left behind: a background job returns any escrow older
than the timeout. A crash at any point leaves each item in exactly one
place: the original owner, escrow, or the new owner.

#### Items on the ground

A drop in an instance is a ledger item with `Owner = Ground(InstanceId)`,
and the loot roll itself is the transaction that created it (section
"Solo flow" below). Pickup is a move from `Ground` to the character. When
the instance closes, unclaimed ground items are **destroyed** in a
transaction, so they can't be picked up later from a stale instance.
Dropping an item for a party member is two moves: character → ground →
other character.

#### Game servers and clients

* Hub and instance servers, and solo clients, **request** transactions;
  they never write item state. Their copies of inventories are a view that
  the ledger can correct at any time.
* The client shows a requested move at once (predicted, as everything
  else), marks it pending, and confirms or rolls it back when the ledger
  answers. A rejected move puts the item back with a short message.
* **Offline characters never touch the ledger.** Their items are in local
  saves and can never become online items (section 1).

#### Unwinding: reverting transactions

A committed transaction is never edited. It is undone by a new
**compensating transaction** that applies the opposite entries and links
both ways (`Reverts` / `RevertedBy`).

* **Revert one transaction:** move each item back, undo each balance
  change, and destroy created items. Each step uses the normal version
  checks.
* **Unwind a cheater (cascade):** start from the bad transactions (for
  example loot from a session found to be faked) and follow the journal
  **forward**: every later transaction that used one of those items or that
  currency is found from its entries.
  - **Items** are taken back from whoever holds them now, wherever they
    traded to, and destroyed or quarantined.
  - **Innocent buyers** are not punished: what they paid for a tainted
    item is returned to them from the cheater's side, or by a GM-issued
    compensation transaction if the cheater's side is empty.
  - **Gold (fungible)** can't be followed coin by coin. The cascade
    reverts the tainted amount from the cheater, and from trade partners
    up to what each received from the cheater. A balance that would go
    below zero becomes a recorded **debt** that is settled first from
    future income.
* **Dry run first:** an unwind runs as a preview that lists every affected
  character, item and amount. A GM approves it, and it commits as one
  batch.
* **Quarantine instead of destroy** when unsure: the item stays visible but
  unusable and untradeable until the investigation ends.

#### Audits that find bugs before players do

Scheduled jobs check the invariants against the journal:

* Rebuild item owners and balances from the journal, and compare them with
  the current rows. Any difference is a ledger bug, and an alert.
* Currency created (loot, vendors, quests) minus currency destroyed
  (vendors, repairs, crafting) must equal the total of all balances.
* No item has been in escrow past the timeout, or on the ground of a
  closed instance.
* Items whose `CreatedBy` source doesn't match their template (for example
  an act 4 unique from an act 1 drop) are flagged.

### Solo flow

1. `EnterArea` → the ledger returns the area seed and instance id. The ledger
   now knows every monster the area contains.
   The request names only the area. The ledger's own area rules
   (`DefineArea`: monster count, quickest believable clear, unlock quest)
   decide the rest, and it refuses an area that doesn't exist or that the
   character hasn't unlocked. A character holds one open instance at a time:
   entering another closes the last, and its unclaimed ground loot is
   destroyed, so instances can't be stockpiled.
2. **Online characters: the server runs the area** (2026-12-10), solo exactly
   like co-op, as a `QuaxelCoopInstanceServer` with one member
   (`Open` → `EnterArea`). The client sends commands and listens; it reports
   no kills, and its own grants for kills, freed enemies, replies and quest
   moments are switched off (`HellfeatherGrantRules.ServerWitnesses`).
3. When the server's hit validation kills an enemy, it calls `RecordKill`
   (formerly `ReportKill`): the ledger checks the monster exists and isn't
   already dead, **rolls the loot itself** onto the instance's ground, and
   flags implausibly fast clears. It also calls `OnKill` for quests.
4. **Disconnects:** past the 5-minute window the instance is **voided**: no
   XP or loot.

**Offline characters are unchanged:** they never touch the ledger; the game
runs the area and `HellfeatherLocalAuthority` decides as before.

### Plausibility checks (flags, not blocks)

Minimum clear time per area from path length and max move speed; damage
needed against the equipped gear (which the ledger issued); deaths vs. area
level; XP/hour and drops/hour against population percentiles. All checks use
**item provenance**: every item has a ledger id, drop source (instance,
area, act, party members) and owner history, so a carried low-level friend
with act 4 gear is explained by the record, not flagged.

### Replay audits (later)

Solo clients upload their `.qrec` v2 command log per area. Flagged sessions,
plus a 1–5% random sample, are replayed on headless batch workers to confirm
the kills. This needs bit-exact determinism in the simulation, which section
17's hash tests are already building towards.

### Quest credit (from section 1)

Quests run entirely on the server (2026-12-10, `Ledger/LedgerQuests.dk`).
The ledger holds the quest rules and, per character and quest, the record of
which steps are done (`QuaxelQuestProgress.StepsDone`, a bit per step, with
kill counts toward steps not done yet).

**Rules.** A quest (`DefineQuest`, optionally opened by another) is a set of
steps (`AddQuestStep`). A step is one of: a talk with a person or thing,
choosing one of the replies it accepts (`StepChoice`); kills of a kind,
optionally at a place, a number of times (`StepPlace`, `SetStepCount`);
entering an area; or an event the server's simulation raised, such as a quest
fight won. A step can need other steps of its quest first (`StepNeeds`), one
of several (`StepNeedsAny`), a step or the whole of another quest
(`StepAfter`), and can shut out alternatives (`StepsExclude`). A quest
completes when its last step is done, or the steps named with
`QuestCompletesWith`.

**Only witnessed, valid steps.** Progress comes only from events the server
witnessed: `OnTalk` (the instance checked the member is in reach of that
person, `RequestTalk`), `OnKill` (its own hit validation killed the enemy, told
for each member present), `OnEnter` and `OnEvent`. The ledger moves a step only
if it is valid for that character at that moment: the quest open and not
completed, the step not done, what it needs done, nothing shutting it out,
and the event, subject, reply and place it waits for. Validity is decided for
all quests before anything moves, so one event never finishes a step and also
counts for what that step opens. No message names a quest, a step or
completion; the server authority refuses `QuestStepCompleted`. Every change is
queued as a `QuaxelQuestUpdate` (`PopQuestUpdate`) for the server to send to
that character's client, which only listens. Solo online areas run on the
server too, so their kills count the same way.

**Hellfeather's quests** are written as these rules in
`Hellfeather/Net/Server/HellfeatherQuestBook.dk`: all twelve, each game stage a
step (quest id = log index + 1). The server's game records what it witnesses
(`HellfeatherQuestSignal`: replies at a person or thing, kills by kind and
zone, plus "feathered" kills, arrivals, quest fights won), and
`HellfeatherQuestBook.Feed` hands each to the ledger. Offline nothing records
them. The test `TheStoryWalkedThroughIsValidUnderTheQuestBook` plays the whole
story with the game's own quest code (the quest-graph walk), feeds what it
witnessed to the ledger, and checks all twelve quests complete there from
valid steps only; `TheQuestBookRefusesStepsOutOfOrder` checks skipping is
refused.

**Connected in the server program** (2026-12-10). `HellfeatherServer` keeps a
ledger with the quest book (`HellfeatherQuestService`, `Net/Server`). Each
peer's character is the one its signed connect token names
(`QuaxelServerPeer.CharacterId`; without a token, one made from the client
id). Two reliable messages carry quests (`Net/Shared/Quests.dk`):

- `QuestTalk` (client → server): a reply chosen talking with someone, sent
  by the online client for every reply (`QuestTalksToSend`). The server
  accepts it only if someone or something with that subject stands shown in
  its level within reach of where **the server** has that player, then hands
  it to the ledger, which decides whether it is a valid step.
- `QuestUpdate` (server → client): each step the ledger moved, sent to that
  character's client, which keeps the ledger's record (`LedgerSteps`,
  `LedgerDone`) and shows a banner when a quest completes.

The live 3-process test (`Hellfeather/Tests/multiplayer_udp.py`) sends one
talk over encrypted UDP and checks the server received and checked it.

**Server-run areas** (updated 2026-12-13). `HellfeatherServer` keeps one
`HellfeatherSim` per online player (`HellfeatherAreaRuns`, `Net/Server`),
sharing the server's single read-only `QuaxelWorld` and pre-built
`HellfeatherServerTemplate` (`Source/Sim/ServerTemplate.dk`), and steps each
from that player's commands (`StepPuppet`, `Source/Game/ServerPuppet.dk`):

- Movement uses the player's own streamed area from login onward. A
  launched party moves on its instance terrain.
- Each area runs her enemies, combat and story; cutscenes and menus never
  hold it. Everything it witnesses (kills, quest fights won, levels entered)
  goes to the ledger through the quest book. Talks are checked in her own
  area, against where the server has her.
- Areas live in a growable array (`Runs`) bounded by a soft cap
  `--max-players` (default `64`; the old `--areas` is ignored). Areas open on
  demand via `PrepareFromTemplate` (~37–42 ms local debug, ~79–81 ms staging
  VPS debug, with 10/10 spawn chunks reused from `QuaxelTerrainShapes` and
  0 ms in `EnsureFootprints` via `QuaxelTerrainFootprints`) and reset
  immediately on `Close` to free shared-ground holds. `Warm` and `Refill` are
  gone. Idle staging memory dropped from 565 MB to 186 MB, and worst tick
  during a player join dropped from 5,912 ms to 87 ms (debug `-O0`).

**What an area costs** (2026-12-12). An area is still a whole game and
world, but it no longer holds its own copy of what every area has alike.
Measured as the debug server's private memory on Windows
(`--areas N --max-ticks 900`):

| Areas | Before | Now |
| --- | --- | --- |
| 0 | 398 MB | 192 MB |
| 1 | (about 680 MB) | 228 MB |
| 2 | 951 MB | 240 MB |
| 4 | 1,485 MB | 271 MB |
| 8 | (about 2.7 GB) | 333 MB |

An area now costs about 16 MB instead of about 285 MB (figures in
parentheses are estimates from that), and prepares in about 0.6 s (debug).
Four things changed:

- **Models are shared through the model library.** A kept model's volumes
  in each world are hollow (sockets and bounds, no voxels) and point at the
  library's one copy (`QuaxelWorld.ShareVolume`, `Source/Core/ModelCopy.dk`).
  Every read of a shared volume goes to the library (`VolumeCells`,
  `GetVoxel`, `GetVolumeBounds`, `CopyVolume` and the rest in `World.dk`);
  the first write gives that world its own copy (`OwnVolume`), so a break
  or a recolor stays in its world. Models built by code are kept the same
  way (`QuaxelAssets.KeptBuilt` / `KeepBuilt`): Ravenford's buildings, the
  house, the church and the wind-bent copies of swaying props.
- **Chunk columns are made when a slot first takes a chunk**
  (`QuaxelTerrain.GiveColumns`), not for all 100 slots of the window at
  start; a server area uses about 14.
- **Ground nobody draws keeps only what the rules read**: heights, kinds,
  surfaces and carves. The view heights, colors and shells are made only
  when `DrawVoxels` is on.
- **Areas on one level share their generated ground**
  (`QuaxelTerrainShapes`, `Source/Core/Terrain/Shapes.dk`, server only:
  `ShareGround`). A chunk's kinds, surfaces and generated heights are kept
  once per process, keyed by everything that shapes them (config seeds,
  sites, every placement as it stands, the realm). An area that needs a
  chunk another already generated takes it instead of generating it. Its
  heights stay its own, so its breaks stay its own; a refreshed footprint
  gives the chunk its own copy first (`OwnShape`). A shape is freed when
  no chunk slot holds it any more.

Still per area: the game's own state, enemies, items and placement nodes,
the ground under her (heights and carves, about 1 MB), and generation
buffers. Making an area plain data that prepares in milliseconds (no
`Warm`, `Refill` or `--areas`) needs an area to be a `HellfeatherSim`
without a world. Areas are `HellfeatherSim`s now (section 3), with no
front end, but each still has its own `QuaxelWorld`: the sim still makes
nodes for what it spawns, and breaks still cut the world's voxels.

**Character records: the ledger as cloud save** (2026-12-10). An online
character's save lives in the ledger, not on the player's machine
(`Net/Server/Ledger/LedgerRecords.dk`):

- A record is the game's own save of her (packed JSON, about 1 KB: quests,
  bag, equipment, runes, level, passives, gold) plus the ledger's quest
  progress for her. Only server code writes one (`WriteRecord`); no client
  message reaches it. Each write names the version it replaces, so a stale
  copy can't overwrite a newer one, and one character can't play in two
  areas at once.
- On disk (`--records`, default `Records`) each record is two snapshots,
  `<id>.a.rec` and `<id>.b.rec`; a write replaces the older, so a crash
  mid-write keeps the last good one. A restarted server reads them back.
- When she claims her area, her record is loaded into it (`LoadRecord`):
  data only, nothing is rebuilt. Without a record the server makes one from
  a fresh level-1 character: character creation happens on the server.
- Her record goes to her client as a fragmented transfer
  (`HellfeatherSaves.RecordTransferId`), and the client plays from it. An
  online game never writes a local save slot.
- The server writes her record back when she leaves, every two minutes, and
  when it stops. What she earns in her area (XP, gold, quest rewards) is in
  it.

**Item moves** (2026-12-10). Everything she does to her own items is an
item action (`Hellfeather/Source/Game/ItemActions.dk`): bag lifts and drops,
worn slots, belt and quiver pockets, putting the held item away, her chest
(lift, place, store, to bag, Shift-store), the rune board (place, lift, open
a socket), and what an action uses up (potions and feather skills, arrows,
portals).

- Offline nothing changes. Online her client does the action at once and
  logs it, numbered; the log goes to the server as `ItemAction` messages.
- The server's copy of her does each action again through the same code
  (`DoItemAction`), so the server decides what happened: out-of-range
  cells, slots and pockets do nothing, and her chest works only where the
  server has her standing at it.
- After her actions the server sends her items as it has them: her record,
  in a transfer whose id carries the number of the last action it did. Her
  client takes the items from it (`LoadItems`: bag, worn, belt, quiver,
  gold, portals, chest, vault, runes, and since 2026-12-14 more, below) only when no action of hers is still
  on its way, so a refused move snaps back and nothing flickers. The first
  record, as she joins, is loaded whole.

Since 2026-12-14 the same channel carries her passives, action bar,
cutscenes and tips seen, rewards taken and shop trades, and corrections
carry her action bar, lit waypoints, the merchants' shelves and her quests
(forward only); see section 25, item 5.

Not yet:
- **Items from outside her own** all go through the server since
  2026-12-14: the ground, identifying and the rest (section 25, item 6).
- **What she sees.** The copy's enemies aren't sent to the client, which
  still runs its own; the two can disagree about what was hit.
- **Level travel.** The client doesn't ask the server to travel, so the copy
  stays in the overworld and level arrivals don't happen online yet.
- The online client still runs its own quest code for dialogue and the log
  during a session; the server's copy plays the same replies and the
  corrections bring its quests back forward-only.

---

## 14. World identity: NetIds

`QuaxelWorld` node ids are local: they start at 1, are never reused, and each
machine creates different extra nodes (effects, debris, UI previews). **Never
send node ids over the network.**

* Replicated entities get a server-issued `NetId` (32-bit). Each client keeps
  a `NetId → local node` map.
* Spawn messages carry an **archetype id** plus initial state. The client
  builds the node tree (visual rig, sockets, upper body on the `waist` socket,
  as `PlayerController` does) itself.
* Despawn is reliable and has a reason (died, left interest, logged out), so
  presentation can play the right thing.
* Level travel: `ClearDebris` / `ClearPhysicsBodies` and the CoW volume reset
  on level travel already exist and run as today on both sides. The NetId map
  is cleared at the same point.

---

## 15. Randomness

Three separate streams, never mixed:

| Stream | Seeded by | Used for | Where |
| --- | --- | --- | --- |
| **Ledger** | Ledger only | Loot, item rolls | Ledger service |
| **Simulation** | Area seed + tick + entity | Enemy AI choices, crits, gameplay | Server (co-op), client (solo, offline) |
| **Presentation** | Anything local | Sound picks (`SoundRandom`), effect jitter, debris particles | Each client |

Destruction and terrain generation use **positional hashes**
(`DestructCellHash`, the layout seed in Core/Terrain/Layout.dk), so they need
no stream. Simulation randomness that is predicted on the client (for
example a crit on your own predicted hit) is derived from
`(tick, entity, action seq)` with a hash, so the server rolls the same value.

---

## 16. Transport and protocol

### Platform API

There is no networking in the engine yet. Add `Source/Platform/Api/Net.dk`,
using the same build-time binding as everything else (Docs/Platform.md):

```text
QuaxelNet
  bool Open(QuaxelNetAddress local)
  int  Send(QuaxelNetAddress to, byte* data, int length)
  int  Receive(QuaxelNetAddress& from, byte* data, int capacity)   // non-blocking
  Close()
```

| Backend | Implementation |
| --- | --- |
| Windows | Winsock UDP (linked like User32/Kernel32 are today) |
| Headless (server) | **Linux** (done, section 20): Duck's `Net` on POSIX sockets, `poll` + `recvmmsg`. The same headless build also runs on Windows. |
| Web | **WebTransport** datagrams + one stream, through `browser.js`. Browsers cannot open UDP. Servers listen for both. |

Receiving runs on a **network thread** that timestamps packets on arrival and
queues them, so a slow render frame doesn't delay acknowledgements or skew
round-trip measurement (Platform/Native already has a thread pattern for
audio).

### Protocol layers

1. **Connection:** connect tokens from the login service (netcode.io-style:
   signed, short-lived, include the server address and client id). There are
   no passwords on game servers.
2. **Encryption:** every packet is authenticated and encrypted
   (X25519 key exchange, ChaCha20-Poly1305). Do this from day one.
3. **Channels:** *unreliable sequenced* (commands, snapshots), *reliable
   ordered* (break events, spawns and despawns, status effects, chat, ledger
   results), *reliable unordered* (large chunk data, split into fragments).
4. **Acks:** each packet has a sequence number plus a 32-bit ack bitfield,
   giving round-trip time and loss measurement for free. Reliable messages
   are resent until acked.

### Snapshot encoding

* Positions quantized relative to the area origin (1 mm units in a known
  range), yaw 16-bit, orientations smallest-three, velocities 16-bit.
* **Delta against the last snapshot the client acknowledged**, per entity,
  with a bitmask of changed fields. A standing player costs almost nothing.
* Budget: about **8–16 KB/s downstream** per hub player, and **2–4 KB/s
  upstream**.

---

## 17. Testing, tools and metrics

All of these exist **before** real networking is exposed to players.

* **Loopback mode:** client and server in one process, connected through a
  **network simulator** with configurable latency, jitter, loss, duplication
  and reordering. Tests run it headless, like Tests/HeadlessEngine.dk and
  MockClock tests do today.
* **Movement hash test:** `MoveStep` over recorded command streams on every
  backend, compared against a stored hash (section 6).
* **Destruction hash test:** apply a recorded list of break requests on
  every backend and compare chunk hashes (section 10.1).
* **Desync debugger:** in debug builds the server includes a full
  `MoveState` hash per tick. When a correction happens, both sides dump the
  `MoveState` and command around it to a file, which shows the exact field
  that differs.
* **Bots:** headless clients replaying `.qrec` v2 logs or simple wander AI,
  for load-testing a hub layer to 100 players.
* **Metrics** (shown in a debug overlay, recorded through the existing
  `QuaxelPerfRecorder` / Tools/PerfInspector traces):
  - corrections per minute, and the largest correction distance
  - `TerrainReplayCorrections` (section 10.2)
  - ownership changes per minute, rejected owner updates, witness
    disagreements (section 10.4)
  - command buffer depth on the server, client lead in ticks, time dilation
  - interpolation delay, extrapolation time used
  - round-trip time, loss, bandwidth up and down
  - server tick time (must stay well under 16.7 ms)

**Target, measured with the simulator at 150 ms RTT, 20 ms jitter, 2% loss:**
less than **1 visible correction per 10 minutes** of normal play for the
local player, and no extrapolation snaps for remote players.

---

## 18. Integration checklist

| Existing system | File(s) | Change |
| --- | --- | --- |
| Fixed stepper | Core/FixedStep.dk | Net mode: catch up, resync, time dilation, render `Alpha` |
| Engine loop | Engine/Engine.dk | `NetStep` hook with tick context; skip `AdvanceEffects` and audio on servers; network pump each frame |
| Game instance | Core/World.dk (`QuaxelGameInstance`) | New hooks: `NetStep`, `IsReplay`; `FixedStep` stays for single-player |
| Input | Core/Input.dk | Unchanged device layer; new `PlayerCommand` and CommandBuilder |
| Input recording | Engine/InputLog.dk | `.qrec` v2 with commands; used for desyncs, bots, audits |
| Shot director | Engine/ShotDirector.dk | Unchanged; its injected keys go through the CommandBuilder |
| World / nodes | Core/World.dk | `NetId → node` map; node ids never sent |
| Animation | Core/Animation.dk | Simulation-side; the headless server loads clips |
| Locomotion | Core/Locomotion.dk | Remote players feed the blend space from interpolated velocity |
| Terrain | Core/Terrain/Terrain.dk | Chunk content hash; chunk delta export and import; server interest residency |
| Destruction | Core/Physics/Destruction.dk | Replicated `BreakEvent`; server flag to skip debris spawning; fixed-point shape tests |
| Rigid bodies | Core/Physics/RigidBody.dk, PhysicsWorld.dk, Solver.dk | `Gameplay` flag; cosmetic bodies stay local; gameplay bodies get `NetId`, owner, soft correction for non-owners, and server validation (section 10.4) |
| Effects, audio, music | Core/Effects.dk, Core/Audio.dk | Presentation only, driven by sim events; dedupe replays |
| UI | Core/Ui | Net overlay, connection state, layer/party UI |
| Data | Core/Data/Gzip.dk, Json.dk | Chunk deltas (gzip); configs |
| Platform | Platform/Api + backends | New `QuaxelNet`; Winsock, WebTransport; Linux headless (done) |
| Hellfeather game | HellfeatherGame.dk, Movement.dk, Breakables.dk, Enemies, Saves.dk | Split into Simulation / Presentation / CommandBuilder; `MoveStep`; Authority interface; LocalAuthority over saves |

**Statics audit:** a server may later host several worlds per process. Any
`#` (static) state that belongs to a world or game must move into instances
first. For example, `QuaxelEngine` keeps render state in statics, which is
fine (servers don't render). Constant tables such as `HellfeatherRunes` are
fine too. Anything that holds per-player or per-world state in a static is
not.

---

## 19. Build phases

Each phase ends with something testable. No phase needs a later one.

1. **Simulation split (offline still works).** Hellfeather Simulation /
   Presentation / CommandBuilder, `PlayerCommand`, `MoveStep`, sim events,
   `LocalAuthority`. *Done when* single-player plays exactly as today, and
   the `.qrec` v2 replay of a session reproduces the same final state hash.
   **Done 2026-12-12** (section 3, "Done in Hellfeather").
2. **Ticks and loopback.** Net clock mode, tick context, a loopback
   transport with the network simulator, client and server in one process.
   *Done when* movement in loopback at 150 ms / 2% loss shows no corrections.
   **Done 2026-12-13** (section 4, "Done"; local-player `RenderAlpha`
   interpolation and decaying `RenderOffset` wired in `QuaxelEngine` and
   `HellfeatherGame`).
3. **Reconciliation and interpolation.** Prediction buffer, replay with
   silent events, visual smoothing, remote interpolation, the desync
   debugger. *Done when* the correction target in section 17 is met in
   loopback with two players. **Done 2026-12-13** (live desync inspector +
   JSON diff dumps wired in `HellfeatherNetClient`; two-player loopback test
   at 150 ms RTT, 20 ms jitter, 2% loss passes with 0 corrections and 0
   remote extrapolation snaps).
4. **Destruction replication.** `BreakEvent`, predicted own breaks, chunk
   hashes and resync, cosmetic debris per client, the destruction hash test.
   *Done when* two loopback clients dash through the same fences with no
   permanent terrain difference. **Done 2026-12-13** (two-client loopback
   simultaneous break test passes with identical final chunk hashes across
   server and both clients).
5. **Real transport.** `QuaxelNet` Winsock, connection, encryption, channels,
   acks, snapshot delta encoding, network thread. Dedicated headless server
   **built for Linux** (section 20: Linux target, `Standard/Net` fixes,
   crypto). *Done when* two Windows clients play the hub over the internet
   on a Linux server. **Done 2026-12-13** (encrypted UDP v2 over Duck's
   native receive-worker `NetChannel` + `UdpBatch` `sendmmsg`, per-IP
   handshake rate limit and peer cap, bounded UDP drain, fuzz/load tests
   `transport_load.py` and `multiplayer_udp.py`, and staging Linux server
   verified).
6. **Hub.** Layers, interest management, emotes and chat, group circles,
   party service, bots load test to 100. **Done 2026-12-13** (`QuaxelHubServer`
   wired live into `HellfeatherServerMain` and `HellfeatherNetClient`:
   soft/hard layer caps 80/100 with friend co-location, 60 m interest
   management and 24-entity prioritized snapshots via `QuaxelNetServer`,
   reliable `EntitySpawn`/`EntityDespawn`, scoped rate-limited chat
   `/say`/`/hub`/`/p`, floating emotes `/emote`, parties `/party` &
   `/joinlayer`, live Orra's Crossing Chalk Yard 6-circle occupancy sync,
   in-process 100-bot benchmark in `HubTests.dk`, and live 100-bot encrypted
   UDP load test `Tests/hub_load_100.py` passing at 10 ms worst tick).
7. **Ledger and online solo.** Ledger service with the item transaction
   model (journal, version checks, idempotent requests, escrow trades,
   compensating reverts, invariant audits), `RemoteAuthority`, kill events,
   server loot, provenance, plausibility flags. *Done when* a stress test
   with retries, duplicate requests, killed connections, simultaneous trades
   of the same item and a ledger crash mid-trade ends with the invariant
   audits clean, and a cascade unwind of a test "cheater" previews and
   commits correctly. **Done 2026-12-13** (SQLite/Postgres persistence via
   Duck `Standard/DB` in `QuaxelLedgerStore`, unified accounts/roster/records/
   quests/flags/journal/escrows in `ledger.db` with one-time legacy A/B import,
   startup/periodic invariant audits, operator `--audit` / `--unwind-preview` /
   `--unwind-commit` CLI, and multi-restart crash-recovery stress test passing).
8. **Co-op instances.** Server enemies, lag compensation, scheduled
   effects for enemy hits, predicted projectiles, quest credit per member.
   **Done 2026-12-13** (party cap raised to **5 players** across engine/hub/UI;
   compact 32 B/enemy `EnemyState` 20 Hz batched transport + `GroundLoot`
   codecs in `CoopCodec.dk`; `HellfeatherCoopRuns` shared 1–5 player
   instances on `HellfeatherSim` with `+50%` HP scaling per extra member
   (`1.0x`–`3.0x`), 15 Hz staggered AI targeting + 60 Hz movement + wake/sleep,
   200 ms hard-capped `QuaxelLagCompHistory` hit validation & `HitConfirm`,
   `QuaxelScheduledEffect` knockback/slow verified at 0 corrections over 150 ms
   RTT loopback, authoritative projectiles, prerequisite-gated per-member quest
   credit & capped helper XP, hybrid personal-kill / public-player-drop loot
   wired into `QuaxelLedgerService`, `/coop` console command, 5-player unit
   test, live 2-client encrypted UDP `Tests/coop_udp.py` with clean offline
   `--audit`, and Linux staging deploy verified).
9. **Web.** WebTransport backend.
10. **Later.** Gameplay physics bodies with client ownership, validation and
    witnesses (10.4); replay audits (13); multiple worlds per server
    process. *Done when* (for 10.4) two loopback clients push the same crate,
    ownership moves without visible snaps, and a test client that sends
    impossible states is rejected and flagged. **Done 2026-12-13**
    (`QuaxelTerrain.SpawnGameplayBody` + debris-eviction protection in
    `PhysicsWorld.dk`; bit-packed `BodyState` batch + reliable
    `BodyOwnerChange`/`BodyWitness` codecs in `PhysicsNet.dk` wired through
    `ServerSession`/`ClientSession`; `QuaxelServerGameplayBodies` server
    fallback physics stepping, 1% sampled re-simulation audit, wake rules,
    server-decided boulder outcomes, and persistent SQLite
    `QuaxelPlausibilityFlag` recording; live client/server co-op wiring and
    §17 overlay telemetry; two-client loopback crate-push & tamper-flagging
    test passing with 0 snaps at 150 ms RTT + 2% loss; live encrypted UDP
    `Tests/physics_ownership_udp.py` passing with 0 snaps and 0 rejections;
    headless `.qrec` v2 `--record-commands` + `--replay-audit` verified by
    `Tests/replay_audit.py`; `HellfeatherWorldPool` multi-world per process
    verified across distinct seeds with clean statics audit; Linux staging
    deploy verified).

---

## 20. Duck and toolchain requirements

What the plan needs from Duck (language, runtime, `Standard/`) and the
toolchain, checked against the Duck repository on 2026-12-08.

### Already there

| Need | Where |
| --- | --- |
| UDP and TCP sockets | `Standard/Net/Net.dk` + `Windows.cpp` (`Net.BindUdp`, `UdpSocket`, `UdpEndpoint` with IPv6) |
| Web client transport | `Standard/Net/WebTransport.dk` (`Net.ConnectWebTransport`, streams **and datagrams**) |
| Threads and locks | Worker tasks (`P{ }`, `Stop`/`Join`, `P.Stopping`), `${ }` ordered blocks |
| 128-bit ids | `u16` / `i16` (byte-width integers) for `ItemId` |
| Compression, JSON | Quaxel `Core/Data/Gzip.dk`, `Core/Data/Json.dk` |
| No float contraction | Codegen emits plain `fmul`/`fadd` with no fast-math flags, so LLVM doesn't fuse them into FMA. That's good for determinism; keep it that way. |

### Required: Linux server target (the server runs on Linux)

**Done (2026-12-09).** What landed, and where it differs from the list below:

* duckc `--target linux`, and `duck build --target linux|linux-arm64` with
  `--sysroot` (or `toolchain.linux_sysroot`, or `DUCK_LINUX_SYSROOT`) from
  Windows. `Tools/linux-sysroot.sh` packs a sysroot. Configuring Duck with
  `DUCK_LINUX_SYSROOTS` builds `linux-<cpu>/libduck_net.a` beside duckc for
  programs that use `Net`. On Linux itself, `native` builds Linux programs.
  Hellfeather's headless build cross-compiles from Windows and runs on Linux.
* Every runtime has its Linux form: pthread tasks and locks, UTF-8 files,
  `Print`/`PrintErr`, `P.Stopping` on SIGTERM/SIGINT/SIGHUP, `Sleep`,
  `UtcNow`. The Linux output is x86-64 and AArch64 from the same IR.
* `Standard/Net/Linux.cpp`: one worker per subscribed socket waits in `poll`
  on the socket and an eventfd. With a single socket per worker, `poll`
  costs what `epoll` would. UDP workers read 16 datagrams per `recvmmsg`.
  `UdpBatch` + `UdpSocket.SendBatch` send a tick's queued datagrams with one
  `sendmmsg` per 64 (a `sendto` loop on Windows). Quaxel's server does not
  use it yet: Platform/Headless/Net.dk sends each packet with its own call.
* Quaxel: `Source/Platform/Native/{Windows,Linux}/` hold `Process.dk` and
  `Thread.dk`. `{system}` in a source pattern picks the build's own, so
  **`Quaxel.Headless.dkp` and `Quaxel.Server.dkp` serve both systems** and no
  separate `Quaxel.Linux.Headless.dkp` exists. **The headless clock stays
  absent on both systems** (Tests/Headless.dk checks this), so headless runs
  match. Server time comes from `QuaxelNet.NowTicks()`, which is
  `CLOCK_MONOTONIC` on Linux.
* Determinism: `Tests/Determinism.dk` checks destruction (every break shape,
  chunk hashes) and rigid-body physics against hashes recorded on Windows,
  and Linux reproduces them. Movement has its own recorded hash in
  Hellfeather (`MoveStepMatchesRecordedHash` in
  Source/Game/NetPhase1Tests.dk), since `MoveStep` is Hellfeather's.

The original list:

Before this work, the compiler and its runtimes were Windows-only outside wasm64:
worker tasks call `CreateThread` (Compiler/Private/TaskRuntime.cpp), the file
runtime uses `_wfopen` and friends (FileRuntime.cpp), `Standard/Net` is
Winsock (Windows.cpp), and Quaxel's native helpers use Win32
(`Platform/Native/Process.dk`: `_wsystem`, `GetModuleFileNameW`;
`AudioThread.dk`: `Sleep`, `SetThreadPriority`). Needed:

1. **Target `x86_64-linux-gnu`** in duckc and the build tool (`--target
   linux`), cross-compiled from Windows with clang and a Linux sysroot, so
   the whole team keeps building on Windows.
2. **Runtimes for Linux:** tasks on pthreads, the file runtime on UTF-8
   `fopen`/`opendir` (the wasm64 path already does this conversion), and
   `${ }` locks on pthread mutexes.
3. **`Standard/Net/Linux.cpp`** with the same C ABI as Windows.cpp, using
   `epoll` and `recvmmsg`/`sendmmsg` (many datagrams per system call).
4. **Quaxel:** a `Platform/Native` split (Windows / Linux) for process and
   thread helpers, `clock_gettime` for the headless clock, and a
   `Quaxel.Linux.Headless.dkp` that the dedicated server builds from.
5. **CI:** build and run the headless tests on Linux, including the
   movement and destruction hash tests (section 17) against Windows
   results.

### Required: `Standard/Net` fixes before game traffic

**Done on Windows (2026-12-08)**, covered by a new case in Duck's
`Tests/net.py`: the reset bug, the event-driven wait, arrival timestamps
(`Net.Ticks()`, `packet.Ticks`), no-copy calls (`SendRaw`, `ReceiveRaw`,
`OnPacket`) and `SetBufferSizes`. **Linux (2026-12-09)** has all of these,
with batch receive (`recvmmsg`). The original findings:

* **Server-breaking bug:** on Windows, after sending to a client whose port
  has closed, `recvfrom` fails with `WSAECONNRESET`. `udpResult` turns that
  into `-1`, and the receive loop then marks the handler **finished**: the
  socket stops receiving for everyone. Disable it with `SIO_UDP_CONNRESET`
  on bind, and treat per-peer errors as non-fatal. (Linux doesn't report
  this on unconnected sockets, but the client and test servers run on
  Windows.)
* **Latency:** the receive loop polls a non-blocking socket and sleeps
  `sleepMs` (default **5 ms**) when empty, which adds up to 5 ms to every
  packet. Use a blocking wait (`WSAPoll`/event on Windows, `epoll` on
  Linux) that wakes as soon as data arrives.
* **Copies and allocations:** `SendTo`/`ReceiveFrom` copy through 64 KB
  stack buffers byte by byte, and callback dispatch builds a new `byte []`
  one byte at a time per packet. Add pointer-and-length calls into
  caller-owned, reused buffers.
* **Arrival timestamps:** each received datagram carries a high-resolution
  timestamp taken on the network thread, for round-trip time and the clock
  sync (section 4).
* **Socket options:** receive and send buffer sizes, and batch receive.

### Required: cryptography

**Done (2026-12-09)** on Windows and Linux: Duck's `Crypto` namespace
(`Standard/Crypto`), built into duckc like `Net`, on vendored Monocypher
4.0.3. `Random` (`BCryptGenRandom` / `getrandom`), X25519 (`PublicKey`,
`SharedKey`), XChaCha20-Poly1305 in place (`Seal`, `Open`), Ed25519
(`SigningKeys`, `Sign`, `Verify`), BLAKE2b (`Hash`, `KeyedHash`, and
`CryptoHash` for data in pieces), SHA-512, HMAC-SHA-512, constant-time
`Equal` and `Wipe`. Also session keys per direction
(`ClientSessionKeys`/`ServerSessionKeys`, libsodium's `crypto_kx`), HKDF
(`DeriveKey`), Argon2id (`PasswordHash`/`PasswordCheck`) and random numbers
(`RandomLong`, unbiased `RandomBelow`). Tested against RFC 7748, RFC 8032
and Monocypher's reference vectors and hashlib, the same on both systems
(Duck `Tests/crypto.py`). **Differences from the list below:** no SHA-256 (BLAKE2b
or HMAC-SHA-512 cover MACs and hashing; add SHA-256 only if an outside
service requires it). The web build has it too, from the same Monocypher code
with `crypto.getRandomValues` as its random source (2026-12-16).

The original requirement:

Connect tokens and packet encryption (section 16) need X25519,
ChaCha20-Poly1305, a signature or MAC for tokens (Ed25519 or HMAC-SHA-256),
SHA-256 and a secure random source (`BCryptGenRandom`, `getrandom`,
`crypto.getRandomValues` on web). **Don't write these in Duck.** Bind a
vetted C library through `extern "C"`: **Monocypher** (two C files, no
dependencies, builds for wasm64 too) or libsodium. A thin
`Standard/Crypto` module with buffer-based calls is enough.

### Required for the ledger and services

* **Database client** (**done**, 2026-12-09, Windows and Linux): Duck's
  `DB` namespace (`Standard/DB`), built into duckc like `Crypto`. The
  connection string picks the database (`sqlite:path` or `postgres://...`),
  and every query is MySQL syntax that the runtime translates for it, so the
  ledger can run on SQLite in development and Postgres in production. SQLite
  3.55.0 is built in; libpq is loaded when a program first connects to
  Postgres, so programs that do not use it need no Postgres files. It has
  `?` parameters on prepared statements, `db.Transaction(...)` (commit,
  rollback, savepoints, and automatic retry on `DbError.Retry`, which covers
  serialization failures and deadlocks), `DbError` kinds that mean the same
  on both (`Duplicate`, `ForeignKey`, `NotNull`, `Check`, ...) plus the raw
  SQLSTATE, and numbered `.sql` migrations (`db.Migrate`). A query that
  cannot run the same way on both databases is refused with its line and
  column. Tested on SQLite and on Postgres 16 (Duck `Tests/db.py`,
  `Tests/db_sql.cases`). Queries written as `SQL"..."` literals are checked
  by duckc at compile time, on every database. Not done: `UPDATE`/`DELETE`
  with `LIMIT` (refused, since Postgres has no
  form of them). On Windows, Postgres needs `libpq.dll` from a Postgres
  installation.
* **HTTPS client** (**done** on Windows and Linux, 2026-12-09): servers call
  the login service and the ledger; clients log in over HTTPS. Duck's `Http`
  namespace (`Standard/Http`): WinHTTP on Windows, libcurl loaded at run time
  on Linux. Requests run on worker threads and are polled with `Done()`, or
  blocked on with `Wait()`. `Trust(file)` pins a private certificate
  authority for development and internal services. The web build (**done**,
  2026-12-09) runs the same requests over the browser's `fetch`
  (`Standard/Http/HttpFetch.js`): poll `Done()` each frame; `Wait()` blocks
  only under JSPI, which the Quaxel web build uses. The browser decides trust
  and CORS, so the login service must allow the game's origin. The login
  service and the ledger are Duck programs, so they also need JSON and an
  HTTP server.
* **JSON** (**done**, 2026-12-09, Windows and Linux): Duck's `Json` namespace
  (`Standard/Json`). `Json.Parse(text)` with `doc["player"]["gold"].Long()`,
  through Duck's new `[]` declarations on containers, and `JsonWriter` to
  build replies. The web build (**done**, 2026-12-09) runs the same parser,
  compiled by emcc when the page links.
* **HTTP server** (**done**, 2026-12-09, Windows and Linux): `Http.Serve` and
  `Http.ServeHttps` in Duck (`Standard/Http/Server.cpp`, `ServerTls.cpp`,
  `Hpack.cpp`) for the login service and the ledger: HTTP/1.1 and HTTP/2,
  HTTPS through SChannel on Windows and OpenSSL on Linux, with certificate
  reload for renewals. Requests are taken with `Next` and answered with
  `Reply`, now or later. Not done: HTTP/3 (QUIC; Caddy in front gives it), and
  getting certificates (ACME) inside Duck. Next: the login service.
* **Wall-clock UTC time** (**done**, 2026-12-08): `UtcNow()` returns the
  current UTC `datetime` (C11 `timespec_get`; 100 ns resolution on Windows),
  for transaction times, escrow timeouts and token expiry.
* **Number-to-text formatting** (**done**, 2026-12-08): `(string)n` and
  `(name)n` for integers and floats; floats give the shortest text that
  reads back exactly, identical on every platform (Duck README, casts).
  Server logs, metrics, SQL and HTTP all need numbers in text. Padding and
  fixed decimals (for example `12.50`) are still to come, as a `Standard`
  helper.
* **Process basics for a service:** environment variables, a SIGTERM
  handler for graceful shutdown (finish the tick, flush the ledger queue),
  and log lines to stdout. **Logging done (2026-12-08):** `Print` writes
  whole lines under threads and flushes each one when stdout is a pipe or
  file (systemd, Docker); `PrintErr` writes to stderr. No logging library:
  the service manager timestamps lines. **Stop request done on Windows
  (2026-12-08):** `P.Stopping` is true in Main and in every task once the
  process is asked to stop (Ctrl+C/Break, console close, logoff, shutdown);
  a second request ends it. The handler installs on the first read, so
  programs that never check keep the default Ctrl+C. **On Linux (2026-12-09)**
  SIGTERM, SIGINT and SIGHUP set it too. **Environment
  variables done (2026-12-09):** `Environment(name)` returns one as a
  `string`, `""` when it is not set.

### Required for determinism

* **Deterministic math in the compiler** (**done**, 2026-12-08): float
  `Sin`, `Cos`, `Tan`, `Asin`, `Acos`, `Atan`, `Atan2`, `Sinh`, `Cosh`,
  `Tanh`, `Exp`, `Exp2`, `Log`, `Log2`, `Log10`, `Pow`, `Cbrt` and `Hypot`
  no longer go to LLVM intrinsics or the C library. duckc emits its own
  code for them (Compiler/Private/DeterministicMath.cpp): plain IEEE
  `+ - * /` and `sqrt` in double, no FMA, rounded to float once. The
  compile-time evaluator runs the same kernels, so `#Math.Sin(x)` equals
  `Math.Sin(x)` at runtime, and LLVM cannot fold them with the host library
  because they are ordinary IR.
  - Not correctly rounded (that is what CORE-MATH does, and it is heavier),
    but at most **1 ulp** off against CORE-MATH over about a million inputs
    per function. Being correctly rounded isn't needed: every machine
    runs the same instructions, so every machine gets the same bits. Tested
    bit-identical across `-O0`, `-O2` and compile time
    (Tests/deterministic_math.py).
  - Built-in `vec`, `quat`, `rot` and `mat` methods (`FromEuler`,
    `FromAxisAngle`, `Rotate`, `Slerp`, `ToEuler`, `Normalize`, `Inverse`,
    …) are covered too: their trig goes through the same kernels and the
    rest is IEEE arithmetic in a fixed order. The test compiles every
    method and fails if the IR calls a platform math function or has a
    fast-math flag.
  - Sin/Cos/Tan are accurate for |x| < 2^20, deterministic up to 2^30, and
    give NaN beyond that.
  - Speed is close to the C library: sin/cos about 8 ns against 7 for
    MSVC's, exp and log within about 1 ns, atan2 faster (11 against 14),
    and pow slower (23 against 15).
  - `double` Math still uses the platform library; the simulation uses
    float. Quaxel's only double trig is audio (MusicVoice) and the JSON
    number parser (`Math.Pow(10, n)` in Json.dk). The parser matters if
    the ledger or the protocol ever parses JSON numbers on both sides. The
    test runs on Linux too (Duck's CI, x86-64 and AArch64), and on wasm64
    (**done**, 2026-12-09): duckc's wasm64 code, built by emcc at `-O0`
    and `-O2` and run in Node, gives the same bits as native for every
    function. The vector, quaternion, rotation and matrix methods are
    checked bit for bit too: every method over 600 inputs, 75,000 results,
    identical at `-O0` and `-O2`, on wasm64, and between Windows and Linux.
    So browser clients and the server agree.

  The movement and destruction code (sections 6 and 10, `QuaxelAngle`,
  `QuatMath.Integrate`, `Locomotion`) needs no changes.
  `Sqrt`, `Floor`, `Ceil`, `Round`, `Trunc`, `Abs` and `Mod` (`fmod`) are
  exact.
* **Float bit casts** (**done**, 2026-12-08): `Bits(f)` gives a float's
  bits as `uint32` (a double's as `uint64`), and `FloatFromBits(u)` /
  `DoubleFromBits(u)` turn them back, at runtime and compile time. Use them
  for state hashes and snapshot packing.
* **No fast-math ever** (**done**, 2026-12-09): the profiles use only `-O0`
  and `-O2`, and project files cannot pass compiler options. `duck build`
  and `duck test` refuse to run when `CCC_OVERRIDE_OPTIONS` (clang) or, for
  wasm64, `EMCC_CFLAGS` would add an option that reorders, fuses,
  approximates or flushes float math (`-ffast-math`, `-Ofast`,
  `-ffp-contract=fast`, `-fassociative-math`, denormal flushing, and their
  `-mllvm` forms). Duck's `Tests/build_tool.py` covers it. duckc's own IR
  has no fast-math flags; `Tests/deterministic_math.py` checks that.

### Required for the network thread

**Done (2026-12-08):** `NetChannel` in `Standard/Net` (portable ring in
`Channel.cpp`, so Linux reuses it). `socket.DeliverTo(channel)` stores
datagrams from the receive worker with no Duck code on that thread;
`while channel.Next(packet)` drains them on the game thread, with
`packet.Ticks` arrival times. Full or oversized datagrams are dropped and
counted. Tested with 5 million datagrams across two threads. The original
requirement:

Socket callbacks run on the native receive thread, where Duck's static
checks can't see (accesses through native code aren't checked). Add a
**`Channel`** to `Standard`: a bounded single-producer single-consumer
ring of fixed-size packet slots with timestamps. The network thread pushes,
and the game thread pops at the start of each frame. It needs no locks
held across frames. (Duck queues can only hold numbers and similar values,
not byte buffers.)

### Nice to have

* A bit-level `BitWriter`/`BitReader` with quantization and varints (plain
  Duck library code in Quaxel, no language change).
* A fast non-crypto hash (xxHash-style) in Duck for state and chunk hashes.
* Server-side WebTransport (HTTP/3) for web clients: **done** (2026-12-22). The
  game server takes browsers itself through `QuaxelWebGateway`
  (`Source/Net/Server/WebGateway.dk`) with `--web-port`, `--web-cert`,
  `--web-key` and one `--web-origin` per page allowed to connect. A browser's
  packets then go the same way as UDP ones, encrypted a second time by our own
  channel with the pinned server key, and limits count its real IP. A packet too
  big for one datagram goes as two (`Source/Core/WebFraming.dk`).

---

## 21. Open questions

* **Level gap in co-op:** an act 1 character can join an act 2 party. Scale
  monsters per player, protect low-level members, or leave it? An XP-per-kill
  cap for low-level members is needed in any case.
* **Web build online:** needed at launch, or Windows first? This decides
  whether phase 9 is a launch requirement.
* **Ledger technology:** run the ledger as a Duck headless service (reuses
  the rules code, recommended) or something else. Either way it needs a
  database with real transactions, constraints and conditional updates
  (for example PostgreSQL), not a key-value store.
* **"Take a copy offline":** allow cloning an online character into a new
  offline one?
* **Helper rewards** for "help only" party members.
* **Server hosting:** which provider, and whether hub and instance servers
  are packed several per machine. Servers run on Linux (decided).

---

## 22. Known gaps (as of 2026-12-10)

Everything known to be missing or unsafe in online play, in one place.
Sections above describe what is done; this is what isn't.

### Items and rewards online

- **Enemies** run only on the server, solo and co-op (section 25, item 7;
  section 26). Items themselves are only ever made by the server
  (section 25, item 6).
- **XP, gold and loot from the server's kills** reach her client with the
  next record sent: at join, after an item action or a played reply, and
  when her copy levels up. Not after an autosave alone.
- **Two item models.** The ledger's item rows (minted loot, trades, escrow,
  provenance, cascade unwinds) and the character record (her save, holding
  her items as the game sees them) are separate. Trading between players
  needs one model, or a defined bridge, first.
- **Health and potions.** Her health in solo online is the server's (it
  comes in every frame header). Co-op keeps its members' health apart in
  the instance, and the frames it sends carry none (section 26).

### Quests online

- Her client still runs its own quest code for dialogue and the quest log
  during a session. Corrections now carry her quests too, but only forward
  (section 25.5), so a step her client took that the server refused stays
  on her client until she joins again.
- A reply the ledger moves a step for is played even when the server's copy
  would not offer it, because her copy can lag behind her client (feathers
  picked off the ground never reach it). So `GiveFeathers` at Edda is still
  taken on the ledger's word alone, as before. Replies with no quest step are
  played only when offered.
- Replies the server leaves to other messages: roads (`TakeTheRoad`, and
  the trip after Act I's interlude) are her client's travel request; the
  Ravens' hoard and `Browse` open a shop, whose trades are item actions;
  `TryHome` is a look inside; the tavern's rest only heals.
- Quest rewards for a step still come from the game's grant rules, not
  from the ledger completing the step.

### The server's areas

- **Lag compensation for her solo blows** is not done: her area judges a
  blow where its enemies are when the command arrives. Co-op rewinds up to
  12 ticks. A blow her client showed that the server's copy missed is
  counted (`hitsUnconfirmed`) and its number fades.
- **Predicted blows** cover swings, the thrust and arrows. Summons,
  fireball, ring and burn damage show only when the server's frames do.
- **Level travel.** The client doesn't ask the server to travel, so the
  copy stays outdoors and level arrivals don't happen online.
- **Soft player cap** (`HellfeatherAreaRuns.Limit`, `--max-players`, default
  64; `--areas` is ignored). Areas open on demand in milliseconds against the
  server's single shared `QuaxelWorld` and `HellfeatherServerTemplate` and
  release their ground holds immediately on `Close` (no `Warm`, no `Refill`).
- **Startup and memory.** Staging idle memory is ~186 MB (down from 565 MB);
  each player area prepares on demand in ~37–42 ms locally / ~79–81 ms on
  staging VPS (debug `-O0`, 10/10 chunks reused, 0 ms footprints; release
  `-O2` is unmeasured on staging).
- **Terrain breaks** are applied to the shared game's terrain only, not to
  the area copies.
- **Movement** comes from the shared move step, starting at the world
  origin, not the game's own spawn point.
- **Party launches** don't set the instance owner, so party kills roll no
  loot; and they check only the leader's area unlock.

### Ledger and storage

- Only character records (with her ledger quest progress) are kept on
  disk. The journal, item rows, balances, instances and flags are in
  memory and lost on restart. Section 21 asks for a real transactional
  database.
- Records are plain files, one pair per character, written by one server.
  Several servers sharing records need one ledger service in front of them.
- Sealed mods of finds sold or destroyed before identifying stay in the
  offline vault for good.

### Protocol

- Item action numbers are 16-bit and wrap; a record transfer whose number
  wraps while another transfer is under way may be ignored.
- One fragmented transfer per peer at a time: a record waits for a chunk
  resync and the other way round.
- The first record, as she joins, replaces any item moves she made before it
  arrived; the server does them again and corrects her after.
- A command that reaches the server too late is replaced by a guess, which
  starts no dash. Her client dashed, so she is corrected. In loopback at 250 ms
  round trip, 30 ms jitter and 5% loss that's about 11 corrections in 15 s
  (none at 150 ms, 10 ms, 2%). A larger lead under jitter would help.
- On shared ground the server dashes her for the length its own game has,
  not her runes' (`DashSecondsTotal`), and starts no thrust: a dash rune or a
  thrust online corrects her. Her area's run has her whole game and is right.

### Accounts

- **Password hashing runs on the server's main thread.** Each registration
  or login that reaches the hash (Argon2id, 19 MiB, 2 passes) stalls every
  player on that server for its duration. Per-address limits cap it, but
  many addresses together are not capped. It belongs on a worker thread
  with a global budget, or in a separate login service.
- **No email confirmation, password reset or password change.** An email
  is checked for form only, and nothing is sent to it.
- **Accounts live with one game server.** Several servers need one login
  service in front of them, which gives out signed connect tokens
  (`QuaxelConnectToken` already exists).
- **Characters are listed per account** (up to 8, section 24). A record
  made before the roster existed is adopted under the account's own id.
- **The release server's address and key are never in the source.** They
  live in `client.env` (gitignored; `client.env.example` shows the form).
  `build.ps1` runs `Tools/online_config.py`, which checks each value against
  a strict pattern and writes `Source/Generated/OnlineConfig.dk` (also
  gitignored), so they end up only in the built client. Without `client.env`,
  Online Play says no server is set. Rotating the key or moving the server
  needs a new client build; there's no list of keys or servers.
- **The pepper can't be rotated** without every player logging in again
  under a re-hash scheme that doesn't exist yet.
- **The Terms of Service address** is `HellfeatherAccountKeys.TermsUrl`, a page
  in `Hellfeather/Web`. Acceptance isn't stored with a version or date beyond the account's creation time.
- **Typing follows a US keyboard layout** (virtual-key codes, not the
  system's text input), so other layouts type the wrong symbols. Pasting
  isn't supported.
- **Before login** a peer is still connected and shown to others, standing
  where it joined.
- **`--insecure` servers** can't be logged into at all (accounts need an
  encrypted connection).
- **Accounts are kept as one file** rewritten whole on each registration,
  which won't scale past many thousands; a database replaces it.
- **The game doesn't remember her user name** between runs.

### Builds and tests

- The web build fails in `Source/Platform/Web/Backend/Net.dk:21`
  (`WebTransportSession*` return type).
- The movement hash is recorded on Windows only; not yet run on Linux or in
  the web build.
- Three Quaxel tests fail when the suite runs from the Hellfeather folder
  (`NativeFilesRead`, `EngineAdvancesLoadedAnimationsOnEachStep`,
  `LoadsAVoxelModelFromDisk`): they look for `Tests/Fixtures` relative to
  the working folder.
- The live test runs two clients on one machine over loopback; nothing has
  run across a real network or on a Linux server yet.

---

## 23. Accounts: registration and login (2026-12-10)

Online play now needs an account. Offline play never asks.

**In the game.** Connecting (`--connect`) shows the account screen
(`Hellfeather/Source/UI/Menus/AccountScreen.dk`) until the server lets her
in. **Log in** takes a user name or email and a password. **Register** takes
an email, a user name, a password, the password again, and a box to accept
the Terms of Service, which are a link that opens in her browser. Fields
take only their allowed characters, up to their maximum length, as they're
typed; passwords show as stars. The same rules are checked before sending,
to say what's wrong at once, and the typed passwords are wiped from memory
as soon as they're sent.

**The rules** (`Source/Net/Shared/Accounts.dk`, the same code in game and
server; only the server's check counts):

| Field | Rule |
| --- | --- |
| Email | 6–100 characters, `local@domain`. Local part 1–64 of `A-Z a-z 0-9 . _ % + -`, no dot first, last or doubled. Domain labels 1–63 of `A-Z a-z 0-9 -`, not starting or ending with `-`; the last all letters, 2 or more. Unique, ignoring case. |
| User name | 3–20 of `A-Z a-z 0-9 _`, starting with a letter. Unique, ignoring case. |
| Password | 8–64 printable ASCII characters (space to `~`), not the user name. |
| Password again | Must match exactly. |
| Terms | Must be accepted. |

**Only over a verified, encrypted session.** The server's long-term X25519
key comes from its secrets file, and every client is pinned to the matching
public key (`--server-key`, or `HellfeatherAccountKeys.ServerPublicKey` in
release builds). The handshake fails against any other key, and a server
that only shows the right public key, without its secret, can't decrypt
anything the client sends (test
`PinnedClientsRefuseOtherServersAndImpostorsCannotRead`). The client sends a
login or registration only when its session is encrypted to that pinned key,
and otherwise wipes it unsent and says the server can't be verified. The
server, for its part, reads account messages only from encrypted peers.

**On the wire.** One `Account` reliable message: a kind byte, then each
field as a length byte and its bytes. The server checks every length against
that field's maximum and against what's left of the message before copying
a byte, refuses anything left over, and stores fields in fixed buffers no
larger than their maximum; Duck traps any index out of range. Accounts need
an encrypted connection; a peer that isn't encrypted is told so and nothing
is read.

**Injection.** No field is ever run, put in a query, used as a path or file
name, put in a command or printed to the log. Names and emails are limited
to letters, digits and a few marks, so quotes, semicolons, backslashes,
angle brackets, control bytes and anything outside ASCII are refused.
Passwords may hold any printable character because they're only ever
hashed. Accounts are stored as length-prefixed binary fields, and the file
is read back with every length bounds-checked, as if it came from a client.
The only command the game runs is opening the Terms page, whose address is
a constant checked for plain URL characters.

**The server's secrets** (`Source/Net/Server/Secrets.dk`) live in a `.env`
file beside it (`--secrets <file>`, default `.env`), never in source and
listed in `.gitignore`:

```
SERVER_SECRET_KEY=<64 hex digits>   long-term X25519 key; clients pin its public key
PASSWORD_PEPPER=<64 hex digits>     mixed into every password hash
```

`HellfeatherServer --make-secrets <file>` writes a new one from secure
random bytes, prints the public key to give clients
(`SERVER_PUBLIC_KEY=...`), and never replaces an existing file. The server
refuses to start without a usable one (except `--insecure`, where nobody can
log in). The file is parsed strictly: both names exactly once, exactly 64
hex digits each, printable ASCII only. Keep it readable by the server's user
alone (`chmod 600`) and back it up separately from the accounts: **losing
the pepper makes every password unusable**, and losing the key means
shipping clients a new public key.

Why a pepper and not a secret salt: each account's salt only has to be
unique, so it's random and stored beside its hash, which is standard and
safe even with the source public. The pepper is one server-wide secret, so
a stolen accounts file (or a stolen database later) can't be cracked
without the `.env` file too.

**On the server** (`Source/Net/Server/Accounts/AccountService.dk`):
- What's hashed is HMAC-SHA512(pepper, password), with Argon2id (RFC 9106),
  a random 16-byte salt per account and the cost it was hashed with
  (OWASP's minimum: 19 MiB, 2 passes), compared in constant time. Without a
  pepper nothing registers or logs in.
- **One registration per address per 24 hours** (an IPv6 address counts by
  its /64). The record of who registered when is saved with the accounts,
  so a restart doesn't reset it. `--registrations-per-day N` raises it, for
  tests on one machine.
- **5 wrong passwords lock an account for 15 minutes.** A login doesn't say
  whether an account exists: an unknown name gets the same answer, after a
  hash of the same cost.
- **Per address, in 15 minutes:** 10 failed logins, or 30 logins that reach
  the hash, and that address is refused for the rest of the window. These
  are checked before hashing.
- One connection per account: a second login while she plays is refused.
- Until a peer logs in, the server reads nothing else from it: no moves, no
  area, no item actions, talks or chunk requests. After login her character
  is her account's (the account id is the character id), loaded from the
  ledger as before.
- Accounts are kept in `--accounts <dir>` (default `Accounts`), as one file
  written in turn to two copies; a crash during a write keeps the last good
  copy. A registration that can't be saved is undone.

### A key for every connection (2026-12-22)

- The server makes a new X25519 key for each connection and forgets its
  secret half at once. The session's keys come from that one and the pinned
  one together (`QuaxelSessionCipher`), so the pinned key, if it is ever
  stolen, opens nothing that was recorded before.
- `ConnectAccept` carries the one-time public key and a 16-byte proof made
  with the pinned key. A client that finds it wrong stays unconnected and
  sends nothing. The client ignores a second `ConnectAccept`, which would
  have started its replay protection over. Protocol 4: older games must update.
- Tests: `QuaxelSessionCipher` in `Quaxel.dkp`, and
  `EveryConnectionHasItsOwnKeyAndASwappedOneIsRefused` in `Quaxel.Loopback.dkp`.

### Finding out who has an account (2026-12-22)

- One address is told "email taken" 5 times a day and "user name taken" 20
  times in 15 minutes. Then every registration from it gets `TooManyAttempts`,
  whether the email is taken or not.
- A name without an account locks after 5 wrong passwords like a real one
  (`QuaxelAccountGhost`), so `Locked` says nothing either.
- Emails aren't confirmed yet, so anyone can register one that isn't theirs.

### The login window, for itch.io (2026-12-22)

itch.io serves every game from one address, so another game there can read
what is typed into ours. With `--shared-storage` the game has no form:

1. It makes a random 32-byte code, tells the server over its own connection
   (`QuaxelAccountCodec.Await`) and opens `https://hellfeather.net/login/`
   (`Hellfeather/Web/login`) in a window.
2. The page takes the code by `postMessage`, only from the page that opened it
   and only from itch.io's game addresses. It sends the code and the form over
   WebTransport to `/login` on the game server's web port (`LoginWindow.dk`),
   which lets in only pages from `--login-origin`.
3. The server checks the form like any other, by the window's own address, and
   logs in the connection that waits with the code. Codes last 15 minutes and
   work once. Neither page gets a token, and there is no kept login.

What stays possible: a hostile game on itch.io can use the login while she
plays, or open a window that only looks like ours. It never sees her password
in the real one. The page may keep its opener, so nginx sends it
`Cross-Origin-Opener-Policy: unsafe-none`; every other page has `same-origin`.
Tests: `Tests/web_udp.py --only itch window`, live, and `QuaxelLoginWaiters`.

### Stay logged in (2026-12-21)

- The login form has a **Stay logged in** box. Ticked, an Ok
  answer carries a random 32-byte token (`QuaxelAccountToken`), which the
  game keeps in `Saves/login.bin` with a hash of the server's address, port
  and key, so it only ever goes back to that server. On the next connect
  the game sends it (`QuaxelAccountCodec.Resume`) instead of showing the
  form. It never holds her password.
- The server keeps only a BLAKE2b hash of each token, its account and when it
  runs out (`AccountSessions.dk`): 30 days from its last use, at most 10 per
  account (the oldest goes). A token works once: logging in with it gives a
  new one. One the server doesn't know answers `SessionExpired` and counts
  as a failed login from that address; the game deletes it and shows the
  form. One made for a login that can't reach her, or that ends as
  AlreadyPlaying, is revoked at once.
- **Log out** on the online character list sends `Forget` with the token
  and deletes the file. Escape (Back) leaves it, as does quitting.
- Stored in the `account_sessions` table (a row each, written as they
  change) or, without a database, in `sessions.a.bin`/`sessions.b.bin` in the
  accounts folder. Logins from older games, without the flag, still decode.
- The game keeps one kept login. Logging in without the box ticked deletes
  it only if it was for that same server, so a login to a test or staging
  server never logs her out of the one she plays on.
- Tests: `QuaxelAccountCodec` and `Account`/`Session` filters in
  `Quaxel.Server.dkp` (rotation, expiry, cap, restart from files and from
  sqlite), `AKeptLoginBelongsToItsServer`, and live
  `Hellfeather/Tests/kept_login_udp.py`: a hidden client registers with
  `login register remember` (the script's way to tick the box), then a fresh
  client with no test user gets in on the kept login alone.

**Checked by tests.** Field rules against injection strings, quotes,
control bytes, non-ASCII and over-long fields; messages with every possible
lying length byte; registration limits by address and day; lockouts and
address limits; restart and tampered files. The live 3-process test has
client 1 send a registration with `x';DROP--` as its user name, straight to
the server past the screen, which is refused, before both clients register
and play; it also checks no password reached the accounts file.

---

## 24. Characters and nicknames (2026-12-10)

### The start screen

- **Online Play** (large) connects to the release server and asks her to
  log in or register. **Offline Play** (smaller) lists the characters saved
  on this PC. Options and Exit Game sit under them.
- Online, after login she sees her characters **on the server**, with Play,
  New Character, Delete and Log out. Offline she sees her saves, with Back.
- Going online or logging out rebuilds the game (`RestartOnline`,
  `RestartToMenu`): the online world must use the server's seed.

### Nicknames

- Every character has a nickname: 3–20 characters, a letter first, then
  letters, digits or `_` (`HellfeatherNames.ValidNickname`). She is shown as
  `Wren "nickname"`.
- `HeroName()` gives the full name anywhere in code; dialogue text can use
  `{hero}` (the full name) and `{nick}` (the nickname alone), filled in by
  `HellfeatherNames.Expand`.
- Offline, the nickname is saved with the character. Online, the server
  checks it again and keeps it unique per server, ignoring case.

### The roster on the server

- `HellfeatherRoster` (`Net/Server/HellfeatherRoster.dk`) maps each
  character id to its account and nickname, kept on disk next to the
  accounts as two alternating copies (`roster.a.bin`, `roster.b.bin`).
- The client asks with `Characters` messages (`HellfeatherRosterCodec`):
  List, Create, Play, Delete. The server answers with one Entry per
  character and a Done carrying the result. Every field has a length limit
  and is checked on decode; a nickname is checked against the rules again
  on the server.
- **Play** opens her area from her record and only then counts her
  messages and movement; until then nothing she sends does anything.
- **Names**: when two players are playing, the server sends each the
  other's nickname (`Name`), and the client draws `Wren "nickname"` over
  their heads.
- Each connection uses a random client id unless `--client-id` is given.
  Before this, every client used id 1, so a second player took over the
  first one's slot on the server.
- **Main Menu keeps her logged in** (`Leave`): the server saves her character
  and takes her out of the world as if she had disconnected, then sends her
  list once nothing about that character is still on its way. The client shows
  it over the world she played in; playing again is a new run that takes the
  same connection over. Only Log out on that list ends the session. Live test:
  `Tests/menu_rejoin_udp.py`.

### Gaps

- **Deleted characters** are only marked deleted in the roster; their
  records stay on disk.
- **No rename.** A nickname can't be changed once made.
- **Name plates** show only for players whose name the server has sent;
  players who started before the other joined get it when the second one
  plays.


### Online start-up (2026-12-10)

Clicking Online Play used to rebuild the whole game before connecting: about 5.5 s in a debug build before the login form showed. Now the online run's `Prepare` only connects and shows the login form; the world is built a stage a frame behind it (`Hellfeather/Source/Game/StagedBuild.dk`: five terrain stages, then the player, then enemies, camera and ground, then the menu scene). The longest stage is about 1 s in a debug build. While building, the client ignores terrain breaks and chunk syncs (there is no ground yet) and shows no other players. Text fields read the engine's typed-key queue (`QuaxelPlatform.TakeTextEvent`), so keys typed during a long frame are kept, in order, in the keyboard's own layout.

### Level travel online (2026-12-10)

Online, every trip to another level is the server's (`QuaxelPacketKind.Travel`, `Hellfeather/Source/Game/OnlineTravel.dk`). Before this, her client changed level on its own while the server kept moving her on the shared Ravenford ground. The server's corrections then put her back near where she had stood, on a level that has no ground there, so she saw only the dark backdrop (seen at Orra's Crossing).

- **Asking:** the loading screen's trip (`RunPendingTravel`) sends what she used, a waypoint index or a spot index (door, stairs, exit, road, portal), and waits on the screen for the answer (up to a minute).
- **Checking:** the server starts the same trip in her own area copy (`PuppetTravel`), with the game's checks. A waypoint must be lit, its act open, and she must stand within reach (3 m + 1.5 m slack) of a lit fire on her level. A spot must be in reach and lead to another level. A raven portal is opened in her area when she uses one (`DoItemAction` with `UsePortal`), so going through it can be checked the same way.
- **Building without stalling:** the new level's ground is built over the server's next ticks (`StepTrip`, `QuaxelTerrain.BeginReconfigure` and a budgeted `Stream`), with nothing built all at once, so other players' ticks don't wait. Meanwhile she stands still on the server. In a debug build a trip to the Crossing takes about 600 ticks (about 10 s), at about 8 ms a tick with a worst tick of about 134 ms.
- **Answering:** once built, the server puts her where the trip landed (teleport counter + 1) and answers. Her client makes the trip itself and stands where the server says. A refused trip leaves her where she was, with a banner.
- The server moves each solo player on her area's ground (`HellfeatherAreaRuns.Move`). A terrain break in the Fenmarch changes only that copy. Any chunk resync uses the same copy.
- **Server ground:** the server's copies wait for ground only 1 chunk around her (`ShowRadius = 1`, `ForceRadius = 0`); the rest streams in as they step.

- The server separates players by realm and layer and removes the old neighbours on travel. Section 28 covers the current hub and party rules.
- The story starts in `Cast.dk` and `ActTwoCast.dk` run offline. Online characters start in private Ravenford.

### Lost connections (2026-12-10)

A trip used to freeze the client for as long as its new ground took to build (about 13 s to the Crossing in a debug build). The server dropped it after 5 s of silence and then ignored its packets, while the client went on showing CONNECTED and sending. Now:
- **No freeze:** the client builds a trip's ground a piece per tick behind the loading screen (`StepClientTrip`, `TripBudget`), sending idle commands meanwhile.
- **Server patience:** the server drops a silent player after 15 s (`peerTimeoutSeconds`).
- **Client notices:** the client counts the connection lost after 8 s with nothing from the server (`HellfeatherOnlineServer.SilenceSeconds`). It disconnects and returns to the start screen, saying "Connection to the server was lost".

---

## 25. Live playtest issues (2026-12-13, release `20261213-200359-f230a65bda`)

Live test on `0.0.0.0:7777` confirmed that connection stability and waypoint teleportation work well, but surfaced **three major solo-online blockers** before 2-player co-op was even tested:

### 1. Quest progress does not save and does not track individual steps — **Fixed (2026-12-14)**
- **Observed:** Picking up a quest from Mat (and advancing dialogue/quest actions) is not tracked step by step and does not persist across sessions.
- **Requirement:** Quest tracking online must persist and sync **individual sub-steps** (every quest pickup, talk stage, and objective step), not only coarse top-level milestones.
- **Root causes fixed:**
  - `QuaxelLedgerService` (`LedgerQuests.dk` / `LedgerStore.dk`) already persisted `ledger_quest_progress` (`steps_done`, `completed`, 64-byte per-step `counts`) in SQLite, but `HearQuestNotice` (`QuestSignals.dk`) only wrote to unused `LedgerSteps`/`LedgerDone` arrays instead of projecting every step and partial count into `Quests`.
  - Added `CopyCharacterQuests` and `QueueQuestSnapshot` on `QuaxelLedgerService`, `ApplyLedgerQuest` + `SyncQuestSpots` on `HellfeatherSim`, and `HellfeatherQuestBook.ApplyLedgerToSim` to hydrate all 12 quests' individual sub-steps, partial kill counts (`DucksCleared`, `HangedCut`), and quest-gated NPC visibility/positions from SQLite on both server and client.
  - Wired `HellfeatherAreaRuns` (`ClaimRun`, `Talk`, `StepRun`/`Step`) and `HellfeatherCoopRuns` (`Open`, `LoadMemberRecord`, `Talk`) to hydrate `Quests` from the ledger, apply server-witnessed `EarnReply` grants (e.g., Mat's 25 gold, XP, and reward offers) with ledger gold conservation, flag `RecordToSend`, and save immediately to SQLite (`SaveSlot` / `SaveMember`); added `+1.5 m` horizontal latency slack in `HellfeatherQuestService.SubjectInReach` and quest-talk logging in `HellfeatherServerMain.dk`.
  - Wired `HellfeatherServerMain.dk` `Play` to queue a full `QueueQuestSnapshot(playId)` on login, preserved `QuestUpdate` notices across `OnlineMenuOnly` menu-to-game handover (`HeldQuestNotices` in `HellfeatherNetClient.dk`), and extended `Saves.dk` `LoadItems` to also sync `LoadProgress` (XP/level) and `LoadRewards` (NPC reward offers).
- **Verified:** `Quaxel.Server.dkp` (41/41 including `QuestSnapshotPreservesIndividualStepsAndPartialCountsAcrossRestart`), `Hellfeather.Server.dkp` (11/11 + sim suite including `QuestProgressPersistsAcrossServerRestartAndHydratesBothServerAndClient`), `Hellfeather.Loopback.dkp --filter QuestBook` (2/2), live encrypted UDP restart test `Tests/quest_persistence_udp.py` (talk to Mat → 25g + `QuestUpdate` → server restart on same SQLite DB → relog restores `moult=1 active=1 ledgerSteps=1 gold=25 notices=1`, `--audit` clean), plus `multiplayer_udp.py`, `coop_udp.py`, and `physics_ownership_udp.py`.

### 2. Cannot leave Ravenford in online solo mode — **Fixed (2026-12-14)**
- **Observed:** Starting online solo play and trying to walk out of Ravenford blocked the player at the bridge (`Z = 31.5 m`).
- **Root cause:** Each chunk is `128 × 0.125 = 16 m`; `game.Terrain` starts at `(0, 0)` with `ShowRadius = 1` (`X, Z ∈ [-16, 32)`) and never calls `Stream(...)`. Because `HellfeatherServerMain.dk` routed Fenmarch movement to `game.Terrain` instead of each player's own streamed `HellfeatherAreaRun`, walking past the bridge hit unloaded chunk `(0, 2)` at `Z = 32 m` (`CircleBlocked` returns blocked for non-resident columns).
- **Fix:**
  - Routed online player movement on Fenmarch through `HellfeatherAreaRuns.Move` (her own area's streamed terrain, which calls `StreamFor` every tick and shares generated chunk shapes via `QuaxelTerrainShapes`), with `EnsureWalkChunks` checking all 4 circle corners (`±PlayerRadius`) so fast dashes never hit an unloaded border; `--hub-only` peers without an area still fall back to `game.Terrain`.
  - The earlier shared Ravenford break handling was superseded by private areas in section 28. `GroundPrint` and `ChunkSync` use the player's own Fenmarch terrain.
  - Wired incremental terrain streaming (`StreamFor` round-robin per tick + target-chunk check in `Move`) into `HellfeatherCoopRuns.dk` so co-op parties can also leave Ravenford freely.
  - Pre-loaded all enemy animations once in `HellfeatherServerTemplate.Capture` (`ServerTemplate.dk`) so waking Ford Road enemies outside Ravenford never stalls a live 60 Hz tick on disk I/O, and fixed `CheckDesync` (`HellfeatherNetClient.dk`) to use `PlayerPlace.Position` instead of `(0, 0, 0)` when a prediction-buffer slot misses after a clock resync.
- **Verified:** `HellfeatherAreaRuns.SoloPlayerWalksOutOfRavenfordPastTheBridgeWithoutHittingAnUnloadedWall` (8/8 `HellfeatherAreaRuns` tests passed), live encrypted UDP test `Tests/leave_ravenford_udp.py` (`LEAVE_TOWN_SMOKE_OK px=0 pz=50 corrections=13 maxCorrCm=40`, `groundMismatches=0`, `auditClean=1`), plus `quest_persistence_udp.py`, `multiplayer_udp.py`, `coop_udp.py`, and `physics_ownership_udp.py`.

### 3. Breaking anything causes massive desyncing (destruction & physics split)
- **Observed:** Breaking any breakable object in live play causes severe rubber-banding and desync. Live server logs (`2026-12-13 20:12:28–20:13:16`) recorded **`133–274 ms` server tick stalls (`sim=129–271 ms`)** on breaks while `game.Terrain.ApplyBreak(world, req)` ran full voxel carving/connectivity/chunk-hash/delta work synchronously on the main tick (`HellfeatherServerMain.dk:149`), starving snapshots and diverging client vs. server physics/collision state.
- **Direction — split destruction & physics into three clear tiers:**
  1. **Client-only visual effects (for show):** Flying debris, voxel splinters, rubble piles, and visual shatter effects stay strictly client-side. The server never simulates, carves, or syncs them.
  2. **Gameplay-affecting world changes (server-tracked, lightweight):** When breaking something removes an obstacle or opens a path, track and replicate the **logical obstacle/footprint removal** (so client and server agree on walkability without heavy voxel carving or physics stalling the server tick).
  3. **Future real server physics (opt-in):** Keep a clean, isolated path for true server-simulated/validated gameplay physics objects if future gameplay mechanics specifically require them.

### 4. Talks and dialogue choices are not remembered online — **Fixed (2026-12-14)**
- **Observed:** Compared with an offline save, an online character forgot
  much of what she said and to whom (Edda telling her of the hoard, the
  pilgrims told, Jessa's boots, bearers freed, frames cut, how the
  checkpoint went). Only the quest fields the ledger's steps map to
  (`ApplyLedgerQuest`) reached her record.
- **Root cause:** replies were carried out in `Answer`/`AnswerActOne`,
  which lived in `Source/Show/**` and are left out of the server build. The
  server's copy only applied the ledger's steps and `EarnReply` when a step
  moved, so the rest stayed in her client's memory until she logged out.
- **Fix:**
  - `Answer` and `AnswerStory` are the sim's (`Source/Story/Replies.dk`),
    and Act I's replies are too (`AnswerActOne` in
    `Source/Acts/ActOne/ActOneQuests.dk`). Jessa's death clip, the mark's
    visuals and the close-up go through the hook `ShowJessaDying`; her pain
    hold (`MarkSeconds`) is the sim's. Offline play is unchanged.
  - Her client sends every reply, farewells too (`SignalTalk`).
  - The server (`HellfeatherQuestService.OnReply`, used by
    `HellfeatherAreaRuns.Talk`) finds the spot in reach, rebuilds the
    conversation her copy would show there (`ReplyOffered`: the one still
    open, as an interlude, or the one `OpenTalkAt` opens, which keeps what
    opening it changes, such as `HoardTold`), feeds the ledger as before,
    and plays the reply through the same story code (`ReplayReply`) when it
    was offered or the ledger moved a step. Then it saves her record and
    flags it to send.
  - A reply that was not offered and moves no step is refused and counted
    (`RepliesNotOffered`). A repeat is no longer offered, so nothing is
    granted twice.
- **Verified:** `TalksAreRememberedInHerRecordAcrossServerRestart` (Edda's
  farewell remembered across a restart into a joining client's record,
  boots claimed at Edda's refused, Matthew's commission granted once),
  `Hellfeather.Server.dkp` 171 + 12, `Hellfeather.dkp` 539,
  `Hellfeather.Loopback.dkp --filter QuestBook` 2/2, and live
  `quest_persistence_udp.py`, `multiplayer_udp.py` and `coop_udp.py`.

### 5. What her offline save keeps but her online record did not — **Fixed (2026-12-14)**
- **Observed:** Compared side by side, the offline save kept things the
  online record lost or took only from her client: passive points, the
  action bar, cutscenes and tips seen, rewards taken from the reward
  window, shop trades (the shelves were even stocked from different seeds),
  buying a home, carving a rune, and in co-op every reply the ledger did not
  move a step for. Corrections carried her items but not her quests, the
  action bar or lit waypoints.
- **Fix:**
  - New item actions (`Source/Game/ItemActions.dk`): `AllocatePassive`,
    `RefundPassive`, `AssignAction`, `SeeCutscene`, `SeeTip`, `AskTopic`, `TakeReward`,
    `ShopBuy`, `ShopSell`, `ShopReroll`. The passive screen and action bar
    log theirs like the bag does; `EndCutscene`, `MarkTip`, `TakeReward`
    and the trades log as they happen. The server does each again in her
    copy: a passive must touch the tree, a slot only takes a known action, a
    trade needs her within reach of that merchant. Gold a trade moves goes
    to the ledger (`HellfeatherAreaRuns.DoItem`).
  - Trades (`ApplyShopRequests`, `BuyFromHoard`, `SellAtHoard`,
    `SellFeathers`) and reward taking moved into the sim
    (`Source/Items/Trades.dk`, `Source/Items/Rewards.dk`); sounds and the
    reward window go through the hooks `TradeSound`, `QueueUiSound` and
    `CloseRewardWindow`.
  - Her record carries every merchant's shelves (`"shelves"`, written by
    `HellfeatherShop.WriteShelves`). Online only the server's copy restocks
    on a level-up, and the level-up flags her record to send, so her client
    trades from the server's shelves at the same indices.
  - `LoadItems` (each correction) also loads the action bar, the lit
    waypoints and the shelves, and merges her quests forward only: the
    larger number, true over false, the bits of both (`HellfeatherSaveFields.Merging`).
    Whether the checkpoint's Cuffs stand is the server's word.
  - `BuyHome` and `Carve` are replayed on the server (`ReplayReply`); a
    door for sale opens its offer there (`OpenTalkAt` → `OfferHome`).
  - Co-op: a member's reply is checked and played as in a solo area, in the
    instance's game with her own quests, items, level, rewards and home put
    in for the call; foes it calls up join the instance's tracking.
    Item actions sent from inside an instance are done on her member record
    (`HellfeatherCoopRuns.DoItem`); chest and shop actions are refused there.
  - Topics she has asked about are now kept in the save, offline too
    (`HellfeatherQuests.TopicsAsked`, `"topicsAsked"`): before, the dialogue
    marked them asked only for one conversation. `Discuss` marks the topic
    (`MarkTopic`), and `AddTopics` shows one asked before as asked. Online
    it goes as an `AskTopic` item action, since a talk message carries only
    the reply, not which topic.
- **Still not kept online:** nothing her save keeps. The ground and
  identifying followed in item 6.
- **Verified:** `TopicsAskedAreRememberedInTheSave`,
  `WhatOnlyHerSaveKeptIsKeptOnline` (passive, action bar,
  cutscene, tip, topic, reward, a sale out of reach refused, a sale and buy-back at
  Marra with gold in the ledger, then a client correction with all of it
  and the same shelves, and quests not taken back),
  `BuyingAHomeIsPlayedByTheServer`, `Hellfeather.Server.dkp` 173 + 13,
  `Hellfeather.dkp` 541, `Hellfeather.Loopback.dkp --filter QuestBook` 2/2,
  and live `quest_persistence_udp.py`, `multiplayer_udp.py` (its item-action
  counts now allow the tips she sees) and `coop_udp.py`.

### 6. Items made anywhere but the server — **Fixed (2026-12-14)**
- **Rule:** online (solo and co-op) only the server makes items. Her client
  shows what the server sends and asks for everything else.
- **Observed:** online, loot from the server's kills lay only on the
  server's ground and was never sent; picking up and dropping changed only
  her client and the next correction took it back; feathers from a
  featherfall were made by her client; identifying used the vault in her
  client's copy of her record, so a modified client could read a find's
  mods before identifying it; co-op showed mods re-rolled from a seed that
  could differ from the server's, and its unidentified finds were never
  sealed; and the dev-only duck-trophy scene left a second, real hand axe
  on the ground.
- **Every way an item comes to be, and how it goes online:**

  | Where an item comes from | Online | Test |
  |---|---|---|
  | Loot and feathers from a kill | The server's copy rolls it (`Earn` is skipped on her client); it reaches her client in the ground snapshot | `TheServerMakesEveryItemAndHerClientOnlyShowsThem` |
  | Feathers settling in a featherfall | Only the server places them (`Cast.dk`) | same |
  | Picking up, gold walked over, dropping | `GroundPickUp` / `GroundDrop` item actions, checked for reach and for a drop the server made; gold is picked up by the server's copy as she walks | same |
  | Identifying | `Identify` item action; the server reveals from its vault, which is never sent to her client (`WriteRecordForClient`) | same, and `CoopFindsAreSealedAndIdentifiedByTheServer` |
  | Shop buys, sells, rerolls, hoard finds | Item actions (item 5) | `WhatOnlyHerSaveKeptIsKeptOnline` |
  | Quest rewards, reply items | The server plays the reply; overflow lands on its ground and is sent | same, `TalksAreRemembered...` |
  | Carving a rune, buying a home | Replies the server plays | `BuyingAHomeIsPlayedByTheServer` |
  | Chest, bag, belt, runes, what an action uses up | Item actions (section 13) | existing item-action tests |
  | Her starting gear | The server makes her record (`HerCharacterComesFromTheLedgerAndGoesBackToIt`) | existing |
  | Co-op loot | Rolled by the instance; its mods are the seed's (`RollAs`), the same her client shows; an unidentified find sends no seed and is sealed into her vault when taken | `CoopFindsAreSealedAndIdentifiedByTheServer`, `coop_udp.py` |
  | Dev tools (console spawns, `--elements`, the hoard on start, the duck-trophy prop) | Dev-only. Online anything her client makes alone is taken away by the next ground snapshot or correction, and the server never takes it | the last part of the ground test |

- **The ground snapshot** (`Source/Items/ServerGround.dk`): her area gives
  every ground entry a drop id; when the ground changes, the server sends
  all of it (drop id, place, amount, and the item as a save writes it) as
  a fragmented transfer (`HellfeatherSaves.GroundTransfer`), one at a time
  so the newest wins. Her client lays its ground out to match: what is
  gone goes, what is new is placed, and anything of its own is removed. A
  lost or reordered message cannot leave the two grounds apart.
- **Verified:** server tests above (`Hellfeather.Server.dkp` 173 + 15),
  `Hellfeather.dkp` 541, `Hellfeather.Loopback.dkp --filter QuestBook`
  2/2, and live `quest_persistence_udp.py`, `coop_udp.py` and
  `multiplayer_udp.py`, which now requires each client to lay out the
  server's ground (`grounds=1`).

### 7. Enemies run on her client as well as on the server — **Fixed (2026-12-14)**
- **Rule:** online (solo and co-op) only the server spawns, steps, hurts,
  heals and slays enemies, as plain data with no nodes. Her client shows
  the server's enemies with the offline show code and runs no enemy rules.
- **Observed:** in solo online the enemies ran twice, on her client and in
  the server's copy of her area, and nothing about them was sent: spawns,
  moves, blows and deaths disagreed, and a kill her client saw counted for
  nothing unless the server's copy died too. Co-op drew enemies through a
  second, thin list (`HellfeatherRemoteEnemy`) that showed a model and five
  clip tags, with no health bars, statuses, shots or summons.
- **What changed** (details in section 26):
  - One way in and out: every enemy joins through `AddMember` with a
    session-stable `NetId`; every blow, heal, kill and removal goes through
    the sim's damage path, refused where enemies are only mirrored
    (`EnemiesRunHere`, `MirrorsEnemies`).
  - The server sends each player a 20 Hz frame of every enemy, enemy shot
    and summon near her, nearest first, split over as many datagrams as it
    needs; her client applies it to the same `Enemies` records the show
    code draws (`Sim/ActorMirror.dk`, `Sim/BodyMirror.dk`).
  - Her blows show at once from a server-made roll pool, with no shared
    seed (`Sim/HitRolls.dk`, engine `RollPool.dk`); the server's hit notes
    settle them.
  - Co-op uses the same frames; `RemoteEnemies`, `EnsureCoopRemoteEnemy`,
    `ClipTagFor`, the engine's `QuaxelEnemyWireState`,
    `QuaxelEnemyBatchPacket`, `SendEnemyBatch(Udp)`, `ConsumeEnemyBatch` and
    the `EnemyState` packet kind are gone. Co-op's crit roll is now the
    instance's own `QuaxelRandom`, seeded from the system's randomness, in
    place of a hash of tick, member and press that a client could work out.
    Its blow damage was already the member's, computed on the server from
    the items in her record (`ValidateMemberAttack` takes no damage from a
    client's message).
- **Exceptions, named:**
  - Co-op keeps its own simplified rules (chase and attack AI, flat member
    damage, its projectiles) on the instance's `run.Game`; only the way its
    enemies are sent and shown is shared. Moving co-op onto the full sim
    rules needs one sim with several players in it.
  - Her co-op client has no roll blocks, so its blows show only when the
    frames do (`hitRollsMissing` counts them).
  - Dev and test spawns (`SpawnTestEnemy`, `--area-test-enemies`, shot
    hooks) go through `AddMember` and work only where enemies run.
- **Verified:** `Hellfeather.Server.dkp` 185 + 15, `Hellfeather.dkp`
  553, `Hellfeather.Loopback.dkp` 7 + 561, engine `Quaxel.Server.dkp` 41
  and `Quaxel.NetClient.dkp` 7. Live: `multiplayer_udp.py` 5/5 (both
  clients mirror the server's enemies; client 2 fights them: 4–6 blows
  predicted per run, all confirmed, none corrected, 2 unpredicted in one
  run, no missing rolls, no events dropped), `coop_udp.py` 2/2 (both
  members ~148 frames, none refused, hits and loot as before) and
  `quest_persistence_udp.py`.
- **Offline cost:** none. Windows Ravenford benchmark, release, 6 runs
  each, alternated: main-thread CPU 0.644 → 0.564 ms, GPU 2.295 → 2.296
  ms, frame 2.507 → 2.513 ms (within noise).
- **Recount:** no `Enemies +=` outside `AddMember` (the kept-level list
  is a copy, not a spawn); every rule write to an enemy's health is in
  the damage path and refused where enemies are mirrored; the only write
  on her client is applying the server's view; 0 uses of the deleted
  co-op and engine enemy types.

### 8. Cutscenes shake her, and online they kick her — **Fixed (2026-12-15)**
Both came from the same hole: whatever held a step early (a cutscene, the
pause menu, the options, the command line, lying dead) skipped the end of
the step. She was drawn swinging over the last step she ran, and online
nothing was sent, so the server dropped her after `--peer-timeout` (15 s)
while the opening runs up to 20.5 s. See section 27.

## 26. The actor stream and the roll pool (2026-12-14)

### Who runs enemies
`HellfeatherSim.EnemiesRunHere()` is true offline and on the server (the
server's copy of each player's area, and each co-op instance's `run.Game`);
`MirrorsEnemies()` is true on every online client. Spawning, encounter
rolls, enemy steps, respawns, enemy blows against her, kills, XP and loot
run only where enemies run. The server's enemies are records with a clip
clock (`QuaxelAnimator`) and no nodes (`WakeEnemyUnseen`).

### Frames (GameState, unreliable)
- Engine: `QuaxelPacketKind.GameState` and `GameEvent` carry the game's
  own bytes (`Net/Shared/GameChannel.dk`); the server seals and sends them
  with `SendGameUdp` / `SendReliable`, her client takes them with
  `TakeGameDatagram` / `PopReliable`.
- Game format (`Source/Sim/ActorView.dk`, version byte 2): a 46-byte
  header (stream, tick, part, parts, her health, mana and hindrance, the
  item sequence) and per actor a kind byte, then a 63-byte enemy view
  (id, kind, place, facing, health, move and phase, statuses, flags, clip
  and clip time) or a 39-byte body view (enemy spit and bolts, raised
  skeletons, crows).
- The server writes one frame per player at 20 Hz: every actor within her
  wake radius plus a margin, nearest first, packed by bytes (up to 1100 per
  datagram, at most 12 parts). A complete frame is the roster: an id
  missing from it leaves her client.
- Each area or instance has its own stream id; co-op's set the top bit.
  A new stream makes her client forget what it mirrored.
- A frame whose health is `NoPlayerState` (-1) omits the player's state.
  Co-op sends the receiving member's health and item sequence in the same
  header as a solo area.

### The roll pool (GameEvent, reliable)
- No seed is ever shared. The server's `QuaxelRollPool` is seeded from the
  system's randomness (`Crypto.Random`; `rollSeedsFromClock` counts the
  fallback). It makes a block of 32 rolls per press, keyed by her 32-bit
  press count (`ActionSeq`, now `uint32` in the command; protocol 3).
- The server sends blocks for up to 8 presses ahead of the last it has
  seen, so her client can read the rolls of the presses she is about to
  make and nothing further.
- A blow reads roll slots by the enemy (`NetId % 12`, a pair: dodge and
  damage) and then sequential slots from 24 (arrow, thrust). Offline the
  same calls read the game's own `CombatRandom`, so offline play and the
  benchmark are unchanged.
- Her client shows the number, the flinch and a predicted loss on the
  health bar at once (`PredictHit`), never a death. The server's hit notes
  (`HitEvent`: press, enemy, blow) settle each one: kept, corrected, or a
  miss that fades. Counters: `hitsPredicted`, `hitsConfirmed`,
  `hitsCorrected`, `hitsUnconfirmed`, `hitsUnpredicted`, `hitRollsMissing`.

### Shots and summons
Enemy shots, raised skeletons and crows are made only where enemies run,
each with a `NetId`, and travel as body views. Her client makes the bodies
the frames name with the same `Make*Body` calls and removes the ones that
leave (a skeleton leaves with its bone burst).

### Two-player verification
See section 28 for local Windows verification. The public server still
needs a deployment and a separate two-player check.

## 27. Held steps and cutscenes (2026-12-15)

### What every step owes
`HellfeatherGame.FixedStep` wraps the step's work (`StepFront`), which may
return wherever something holds the game. Whatever it did:
- She is drawn from where the step started (`NotePlayerStepStart`), so a
  held step draws her still.
- An online client speaks to the server once (`SpeakToServer`). A step that
  was held before it spoke ends in `HoldOnline` (`Source/Show/Game/
  OnlineHold.dk`): the next tick, an idle command, and her own move step on
  it (`StepHerMove`, the one `SimStep` takes). She brakes to the same spot
  on both sides, so nothing is corrected.

A new screen or hold needs no networking of its own.

### Cutscenes
- Online a scene waits for her to come to a stop (`SceneAhead`), then her
  client logs `StartCutscene` (scene, first tick) with her item actions.
- The server checks it (`Source/Story/ServerScene.dk`): her place, her
  quests, not seen before. From that tick her area holds still as the game
  does offline, so nothing can hurt her.
- The server ends it on `SeeCutscene` (over or skipped), when she moves or
  acts, or at the scene's longest, counted in commands she sent. It is then
  in her record, so in the ledger, and only then are the opening's three
  spared ducks made. Her client keeps the scene's ducks standing until the
  server's show.
- A command the server makes up for a late or lost one (`Guessed`) ends no
  scene. It also keeps her `ActionSeq` and aim: a made-up count of 0 read as
  a press, so one hitch over 6 ticks used to end the scene and set the
  spared ducks on her while it still played.
- Gone before its end, she sees it again at the next login, as after
  quitting offline.
- In a co-op instance no scene plays; it waits for her own world.
- A new scene that plays online needs its place in `StartServerScene`, its
  length in `Longest`, and what it leaves behind in `FinishServerScene`.

### Falling and getting up
- Her client falls when the server's health for her reaches 0
  (`TakeServerHealth`) and lies there until the server has her up; its own
  clock doesn't count.
- Her area raises her after `RespawnSeconds` (`RevivePlayer`) and the server
  takes her there (`HellfeatherAreaRuns.TakeRaised`) through
  `HellfeatherServerMoves.PutAt`, the one way the server puts her anywhere
  (trips and co-op landings too). Its `TeleportCounter` tells her client to go
  along, and, fallen, to get up (`TakeServerTeleport`): she rises and arrives
  in the same step. `Tests/respawn_udp.py` plays it live.
- Her area's own changes to her place are otherwise overwritten by the move
  state each step. Whatever should move her must go through the move state.

### Pushes and pulls
- `Knock` is the one way an enemy (or the first Severing) moves her. Offline
  it moves her at once. On the server it is kept (`PuppetPushes`) and sent
  as a `Shove` scheduled effect for a tick her client has yet to reach
  (`HellfeatherAreaRuns.TakePush`); her client alone never pushes her.
- Both sides apply it on that tick in the shared move step
  (`HellfeatherMoveState.Shove`), as far as offline, so nothing is corrected.
  One that arrives late comes as an ordinary correction.
- A trip or getting up after a fall cancels those on their way.
- Her client keeps effects for `ReplayTicks` after they land, so a
  correction's replay pushes her again. `Tests/knock_udp.py` plays it live.

### Ticks on the wire
- A tick a client compares with another must come from a count nothing sets
  back. An area's frames go by `FrameTick`; numbered by the step count that the
  minute's status line clears, they were stale to her client until it caught
  up, and her enemies and her health stood still meanwhile.
- A co-op instance has no clock of its own: `HellfeatherCoopRun.ServerTick` is
  the server's tick. Knockback is scheduled on it, and body batches carry it.
- A part 2 s behind its stream's newest means the count started over, and her
  client follows it from there (`MirrorRestarts`).
- `QuaxelDesyncDebugger.NoteStream` reports 0.5 s without an applied frame: a
  `STREAM_STALL` line, and the desync inspector on the net overlay.
- A teammate's shot is drawn from its origin on arrival, not fast-forwarded,
  since the enemies it flies at are shown as late (`HearRemoteShot`).

## 28. Private online play, the hub and co-op (2026-12-19)

### Playing together

1. Sign in with two different accounts. Each character starts alone in a
   private online copy of Ravenford. Travel to Orra's Crossing using
   the waypoint. Players in the same hub layer see each other move.
   The roster and chat are visible with network diagnostics
   turned off. **F10** toggles the diagnostics.
2. Stand in the same Chalk Yard circle or select the same row at the
   Party Board. The server checks that each player is at the board and
   sends them to the selected circle. The first member leads the party.
   The roster marks the leader with a star. Step out to leave the lobby.
3. Wait until everyone appears in the roster. The leader presses **F6**
   to start. Each member enters the same instance and loads its terrain.
   The six circles currently select lobbies. All runs start in the
   Fenmarch, where co-op combat uses the instance rules in section 26.
4. Press **F7** to return to solo play in Ravenford. Remaining members
   can keep playing. Leave co-op before using solo waypoints or doors.

The tilde key opens the console. In Orra's Crossing, away from the circles, use
`/party create 1` and have the others type `/party join <id>` with the
number on the roster. `/party launch` and `/party leave` also work.
Use `/p <message>` for party chat and `/emote wave` to wave.

### What the server keeps in sync

- Orra's Crossing is the only public hub. Entering a layer introduces
  players by name. A normal waypoint trip out of the hub clears the
  player's lobby and visibility in both directions. Each solo character
  has independent enemies, loot and breakable terrain in the Fenmarch,
  even at identical coordinates. Only the owner receives terrain changes.
- A launched co-op instance shares movement and combat only among
  its members. Co-op terrain stays intact. The server checks its
  fingerprint against the private run. Leaving with **F7** clears
  the old teammate list before the next movement snapshot.
- A party launch saves every member's area before the instance reads
  their records. The areas release their slots only after the instance
  opens, without writing another version. Leaving reverses that order.
  If the server cannot reopen an area, the member stays in co-op and
  can retry. The server refreshes the roster and visible teammates on
  each departure. Unlocked waypoints survive the round trip.
- Identify finds before dropping them for a teammate. Only the owner sees
  and can recover a dropped unidentified item. A rejected ledger transfer
  leaves the item on the ground and the player's bag and vault unchanged.
- The server sends each member's health in actor frames. A health potion
  consumes an item and heals that member. A fallen member rises in place
  after three seconds on the server clock. Co-op chat and emotes stay
  within the instance.

### Regression checks

From the Hellfeather checkout, build the debug Windows game and server.
Run `python Tests/hub_visibility_udp.py` for two real Windows clients
on a temporary local encrypted server. The test compares each remote
avatar's rendered position with the other player's coordinates, joins
both players to a circle and checks movement together in co-op. One
returns to town first and disappears from the instance. Both must be
alone after leaving, meet again in the hub and return through a waypoint
to separate copies of Ravenford. The test checks rendered models, remote
poses in snapshots and the ledger audit. Run `python Tests/multiplayer_udp.py`
to check that solo players receive no introductions, chat, emotes or
terrain breaks from another game. Use `--release` with the visibility
test for a release client and `--server <path>`
to select the server executable. Run `python Tests/coop_udp.py` for hits,
projectiles, shared drops and pickup.

The server tests in `Hellfeather.Server.dkp` cover inventory and quest
state across a handoff, failed return, potions, per-member health and
recovery. Local tests use disposable accounts. They do not update or
verify the public server.
