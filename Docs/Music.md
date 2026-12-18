# Listening to the adaptive score

Before the first note, `MusicForm.dk` writes a score for the whole song.
The inspector displays the route and marks the current section in brackets.
Each section has a role. A first statement establishes the idea, an answer
settles it, and a climb opens the cadence into a return. A retreat thins
the texture. The peak finally releases the reserved high note. The farewell
leaves the final beat to the room.

The score remembers the instrumentation and the first sung interval of
each section. Instrument choices have a separate random stream from the
theme. A change in danger or grief can reshape the remaining sections.
The quartet writes a bar ahead. Live bands commit to notes at the downbeat.
An attack or a boss phase change takes the next beat. A change of route
or a return from combat takes the next half bar. The engine holds combat
for 1.4 seconds after contact to bridge brief gaps. If a cue cuts the
climax short before the high note, the composer schedules that peak again.

* **Menu** — Listen for G–E♭–C in the opening bar. The second violin
  answers in half the time in bar four. The verse turns the falling third
  upward, then the original rhythm returns over a lower cello. Custom chord
  progressions keep the general quartet writer. See `MusicQuartetTheme.dk`.
* **Exploration** — Listen for the gap between the first two plucked notes.
  The reed keeps that gap even when the refrain stretches the high note.
  The seed and song number choose one of three rhythmic variants. The
  composer leaves the French horn out of all arrangements. See `MusicWayside.dk`.
* **Journey** — The map, quest log and footsteps on a path or bridge
  raise Purpose. At 0.5 purpose or 8% road coverage outdoors the same
  leap stretches over a moving bass. The walking rhythm continues under
  the held notes, with a frame drum pickup every other bar. See `MusicJourney.dk`.
* **Skirmish** — Danger of 0.5 or more takes precedence over travel.
  The leap comes twice as soon. The reed's reply starts an eighth late
  against the bass, guitar and drum. The climb compresses the opening
  into two beats. The refrain holds its high notes. See `MusicSkirmish.dk`.
* **Boss battle** — The guitar groups eight sixteenths into 3 + 3 + 2. Its
  verse runs downward, while the chorus holds the leap. The bass can sustain
  through multiple kicks. The guitars leave a beat for the bass to answer.
  At the change of mode, the next chorus brings the peak forward. The two
  guitars have independent strings. MIDI pitch 28 calls for the large drum. See
  `MusicBattle.dk` and `MusicVoice.dk`.

## Terrain

Hellfeather samples resident terrain once a second in a 40-unit radius,
with a second, denser pass over the nearest 10 units. Unloaded points do
not vote. An entirely empty survey keeps the last reading. The engine
smooths most shares over four seconds. Roads and purpose use a faster
response with a 160 ms time constant on entry and 1.35 seconds on exit.

| Terrain | Musical response |
|---|---|
| Plain | More sustained pads and wind, less metal |
| Road or bridge | More picked strings, bass, frame drum and shaker |
| Buildings or yards | More bells and hammered dulcimer |
| Water | More tuned drops, bells and dulcimer |
| Mountains | More bass and low drum with a larger room sound |

## Reproduce the previews

From Hellfeather after a headless debug build, run these PowerShell commands.
Add `--stems` to isolate the parts. Use `--samples none` for the synthesis path.

```powershell
$game = '.duck/build/debug/Hellfeather.exe'
& $game --export-music Menu-Final.wav --zone menu --seconds 220
& $game --export-music Fenmarch-Final.wav --zone Fenmarch --seconds 158 --seed 23 --plains 0.6 --water 0.16 --then 17 --roads 0.12 --mountains 0.25
& $game --export-music Mardra-Final.wav --boss Mardra --seconds 88 --finale 82
& $game --export-music Quest-Take3.wav --zone Fenmarch --seconds 64 --finale 61 --seed 23 --plains 0.6 --then 6 --purpose 1 --danger 0.95 --fight 19 43
& $game --export-music Road-Take3.wav --zone FordRoad --seconds 59 --finale 56 --seed 14 --roads 0.14
& $game --export-music Fight-Take3.wav --zone Undercroft --seconds 45 --seed 52 --danger 1 --fight 0 42 --finale 42
```

## Listening references

The original themes use [phrase repetition and fragmentation](https://openmusictheory.github.io/sentence.html).
Listening comparisons included [Ben Houge's quartet](https://arcanumclub.org/sierra/media/media-soundtrack.html),
[Dvořák's Lento](https://commons.wikimedia.org/wiki/File:Dvorak_American_Quartet_2nd_Movement_Seraphina.ogg)
and [Sharon Isbin playing Asturias](https://commons.wikimedia.org/wiki/File:20091104_Sharon_Isbin_-_Isaac_Alb%C3%A9niz%27s_Asturias.ogv).
Further reference material included [Houge's background](https://benhouge.com/about)
and [Matt Uelmen on guitar and percussion](https://www.diablofans.com/news/46530-uelmen-talks-history-with-shacknews).
For variation over long play sessions, see [Koji Kondo on the overworld](https://www.nintendoworldreport.com/feature/13120/koji-kondos-gdc-2007-presentation-interactivity)
and [thematic recall in Undertale](https://www.queensradio.org/news/composer-of-the-month-toby-fox).
