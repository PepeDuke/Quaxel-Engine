# Playing the game through MCP

Claude can play a running game: send it input, see a picture and the state as
JSON, and save what it played as a `.qshot` test.

```text
Claude  <- MCP, standard input/output ->  QuaxelMcp.exe  <- named pipe ->  Hellfeather.exe
                                                         <- named pipe ->  agent.py  <- DevTools ->  Chrome
```

`QuaxelMcp.exe` (`Tools/Mcp`) is written in Duck and keeps running when the game
crashes or is rebuilt. Windows only.

## Setting it up

Build the bridge once, and again after changing `Tools/Mcp`:

```powershell
..\Duck\duck.cmd build Tools\Mcp\QuaxelMcp.dkp --profile release
```

`.mcp.json` in this folder and in Hellfeather starts it. Claude Code asks once
whether to trust it. The game must be a build with the `MCP` flag: Windows, or the
browser's debug build.

## The tools

| Tool | Does |
| --- | --- |
| `game` | `launch`, `replay` a `.qshot`, `stop`, `build`, `log`, `film`, `freeze`, `unfreeze` |
| `act` | Runs `.qshot` lines and tells how each went, with the state, the longest frame and a picture; `frames` adds pictures from along the way |
| `look` | A full-size picture and the state |
| `review` | Looks back at the film: pictures over a stretch of time with the command and state at each |
| `save_test` | Saves what was played as a `.qshot` and replays it to prove it works |

**Time stands still** between an agent's lines, so it can think for as long as it
likes. A server's time cannot be stopped, so online it runs on.

To play online, `launch` with args `--online --test-user testuser.env`, then `act`
`login`, `enter` and `wait until playing`. Cheats such as `spawn` work only offline.

## The browser build

`launch`, `replay` and `build` take `platform: web`. Everything else is the same,
and an offline run plays step for step as it does on Windows.

A page can open no pipe and write no file, so `Tools/Web/agent.py` runs in the
game's place. It serves the packaged site to a Chrome of its own with a fresh
profile, passes requests on over the DevTools protocol, and writes the pictures,
film and traces. Chrome closes with it. It needs Python and Chrome or Edge.

Saves are gone when the run ends. To play online, use a local server that takes
this page: start it with `--web-origin http://127.0.0.1:<n>` and its other `--web-`
options, and give the game `--page-port <n>` beside `--connect`. The real servers
refuse a page from this computer.

## The film

Every run is filmed from its launch: a half-size JPEG each half second of game time
(`film_every` changes that, 0 turns it off), in the game's `.duck/agent/film/1` to
`5`. The folders take turns, so the last five runs are kept, at most 2,400 pictures
each. `film.jsonl` beside them has a line for each picture: its time, the `.qshot`
line then running and the whole state.

The film is written while the game plays, so it is there after a crash. `review`
shows it: first the whole run, then `from` and `to` around what went wrong.

Taking a picture does not hold the game up. The GPU copies the frame into one of
four buffers, a later frame notices that it has finished, and a thread shrinks,
packs and writes it. When all four are busy, a film's picture comes a little later.
In a browser the page copies its canvases and packs them itself, between frames.

## Recording tests

Everything run since `launch` or `replay` is recorded. `save_test` writes it as a
script and runs that twice with `--verify`:

- Lines that failed are left out, and listed. If that script does not pass, it is
  saved with them as `try <line>`, which repeats every step.
- It warns when no `check` or `expect` held, since the script then tests little.
- Online runs are saved but not replayed, as a server's world does not repeat.
- With no failed lines it is also compared with what was played, step by step.

To repair a failing script, `replay` it: the game stops at the line that failed and
stays open there. Try other lines with `act`, then `save_test`.

## Keeping it out of a release

`MCP` is a build flag (`[defines]` in the project files), true only for the `debug`
and `playtest` profiles of the Windows projects and the `debug` profile of the web
ones. It is set per project and not in
`Hellfeather.flags.toml`, because the deployed server is a debug build and shares
that file. A source file tests it with `#if MCP`.

Even a build that has it opens the pipe only with `--agent <name>`. The pipe takes
one client, on this PC only, and the game ends when that client goes away. A page
listens only when `agent.py` opened it.

## Where things are

| File | Holds |
| --- | --- |
| `Source/Engine/Agent.dk` | Requests and replies, frozen time |
| `Source/Engine/ShotDirector.dk` | Running lines live (`Live`, `Add`, `Results`) |
| `Source/Platform/Windows/AgentPipe.dk` | The named pipe |
| `Source/Platform/Windows/Vulkan/Picture.dk` | Copying pictures of the running window |
| `Source/Platform/Windows/PictureWriter.dk` | The thread that packs and writes them |
| `Source/Platform/Web/Backend/Agent.dk`, `Source/Platform/Web/Agent.c` | The same for a page |
| `Tools/Web/agent.py` | The pipe, the browser and the files of a page |
| `Tools/Mcp` | The bridge: MCP, the game's process, films, recordings |
| Hellfeather `Source/Show/Dev/AgentState.dk` | The game's state, from `DescribeState` |

A new `.qshot` word for a game works through `act` at once; list it in
`Tools/Mcp/Help.dk` so Claude knows it.
