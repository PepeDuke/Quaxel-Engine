"""Stage a static web build in site/ beside the compiled game.

Every file but the page and launch.json carries its content's hash in its name.
A host can let browsers keep those files for good, a new version downloads only
what changed, and two versions never mix. The index inside describes byte
ranges in the asset pack's gzip stream.
"""
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tomllib
import zipfile

ENGINE = Path(__file__).resolve().parents[2]
HOST = ENGINE / "Source/Platform/Web"
manifest = Path(sys.argv[1]).resolve()
project = tomllib.loads(manifest.read_text(encoding="utf-8"))["project"]
if project.get("kind") == "library":
    sys.exit(0)
game = project["name"]
build = manifest.parent / project["build_dir"] / "wasm64" / sys.argv[2]
out = build / "site"
if out.exists():
    shutil.rmtree(out)
out.mkdir()

names = {}  # what the page calls a file: its name in site/


def stage(name, data):
    """Writes a file under a name with its hash in it, and gives that name."""
    path = Path(name)
    digest = hashlib.sha256(data).hexdigest()[:16]
    hashed = path.with_name(f"{path.stem}-{digest}{path.suffix}").as_posix()
    (out / hashed).parent.mkdir(parents=True, exist_ok=True)
    (out / hashed).write_bytes(data)
    names[name] = hashed
    return hashed


def fill(text):
    """Replaces @name@ by the staged file's name."""
    text = text.replace("@GAME@", game)
    for name, hashed in names.items():
        text = text.replace(f"@{name}@", hashed)
    return text


for suffix in (".js", ".wasm"):
    stage(game + suffix, (build / (game + suffix)).read_bytes())
for shader in sorted((HOST / "Shaders").glob("*.wgsl")):
    stage(f"Shaders/{shader.name}", shader.read_bytes())

assets = manifest.parent / "Assets"
extensions = set(sys.argv[3:])
index = []
packed = build / "assets.pack.tmp"
count = 0
with packed.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=6) as pack:
    for path in sorted(assets.rglob("*")):
        # Names with their folder's case and "/" on every system, so the same
        # assets give the same pack.
        if not path.is_file() or (extensions and path.suffix.lower() not in extensions):
            continue
        try:
            data = path.read_bytes()
        except PermissionError:
            # A shading cache only saves work: the game shades that model live.
            if path.suffix != ".qvoxc":
                raise
            print(f"WARNING: left out {path.name}, which can't be read. If this stays, restart the computer.")
            continue
        index.append([path.relative_to(manifest.parent).as_posix(), len(data)])
        pack.write(data)
        count += 1
stage("assets.gz", packed.read_bytes())
pack_bytes = packed.stat().st_size
packed.unlink()
stage("assets.json", json.dumps(index).encode())

page_files = ("shell.css", "ticker.js", "shadows.js", "graphics.js", "browser.js")
for name in page_files:
    stage(name, (HOST / name).read_bytes())
listed = {name: hashed for name, hashed in names.items() if name not in page_files}
stage("files.json", json.dumps({"names": listed, "packBytes": pack_bytes}).encode())

html = fill((HOST / "shell.html").read_text(encoding="utf-8"))
if ".js@" in html or ".css@" in html or ".json@" in html:
    sys.exit("package.py: shell.html names a file that wasn't staged")
# Static hosts such as itch.io require the entry page to be index.html.
for name in (game + ".html", "index.html"):
    (out / name).write_text(html, encoding="utf-8", newline="\n")
# Arguments for the game on this host; a host that needs some serves its own.
(out / "launch.json").write_text('{"arguments": []}\n', newline="\n")

# The upload for itch.io, where strangers' games share our address and storage.
with zipfile.ZipFile(build / (game + "-itch.zip"), "w", zipfile.ZIP_DEFLATED) as archive:
    archive.writestr("launch.json", '{"arguments": [], "shared": true}\n')
    for path in sorted(p for p in out.rglob("*") if p.is_file()):
        if path.name in ("launch.json", game + ".html"):
            continue
        # The pack is already compressed; deflating it again only costs time.
        archive.write(path, path.relative_to(out).as_posix(),
                      zipfile.ZIP_STORED if path.suffix == ".gz" else zipfile.ZIP_DEFLATED)
# Keep Duck's standard HTML entry point usable from the build directory.
(build / (game + ".html")).write_text(
    '<!doctype html><script>location.replace("site/" + location.pathname.split("/").pop() + location.search + location.hash)</script>')
(build / (game + "-web.zip")).unlink(missing_ok=True)  # its name before
print(f"Packaged {count} assets ({pack_bytes / 1e6:.1f} MB) in {out}, and {game}-itch.zip beside it")
