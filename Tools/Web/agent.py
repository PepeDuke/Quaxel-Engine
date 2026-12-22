"""Stands in for the game's program when an MCP bridge plays the browser build.

    python Tools/Web/agent.py SITE_FOLDER [the game's own arguments]

A page can open no pipe and write no file, so this serves the site to a browser
of its own, passes the bridge's requests between the pipe and the page, writes
the page's pictures, notes and traces, prints its log and ends with its exit
code (Docs/Mcp.md). It must run in the game's folder, and writes only to .duck there.

    --hidden         no window and no sound
    --page-port N    the page's port, so a local server can be started with
                     --web-origin http://127.0.0.1:N; any free one unless given
"""
import base64
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import queue
import re
import sys
import threading
import time
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chrome import Browser  # noqa: E402
import serve  # noqa: E402

# Arguments that name a file the page needs in its own file system.
FILES = ("--shot-file", "--test-user")
HOLD = """{
    const save = Quaxel.save.bind(Quaxel);
    // What the game writes for tools goes to the real .duck folder.
    Quaxel.save = (path, bytes) => {
        if (!path.startsWith('/.duck/')) return save(path, bytes);
        quaxelHost(JSON.stringify(bytes === null ? {op: 'remove', path} : {op: 'write', path, data: bytes.toBase64()}));
        return 0;
    };
}"""
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateNamedPipeW.restype = kernel.CreateJobObjectW.restype = wintypes.HANDLE
kernel.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR] + [wintypes.DWORD] * 6 + [ctypes.c_void_p]
kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
kernel.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
for name in ("ReadFile", "WriteFile"):
    getattr(kernel, name).argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]


class Pipe:
    """The pipe a Windows build opens itself (Source/Platform/Windows/AgentPipe.dk)."""

    def __init__(self, name):
        # Both ways, only if the name is free; never waiting, refusing other computers.
        self.handle = kernel.CreateNamedPipeW("\\\\.\\pipe\\" + name, 0x80003, 9, 1, 1 << 20, 1 << 20, 0, None)
        if self.handle == wintypes.HANDLE(-1).value:
            raise OSError("the agent pipe cannot be opened")

    def read(self):
        """Bytes, empty when there are none yet, or None once the client has gone."""
        kernel.ConnectNamedPipe(self.handle, None)
        data, done = ctypes.create_string_buffer(65536), wintypes.DWORD()
        if kernel.ReadFile(self.handle, data, len(data), done, None):
            return data.raw[:done.value]
        return None if ctypes.get_last_error() == 109 else b""  # ERROR_BROKEN_PIPE

    def write(self, data):
        """How many bytes it took, which may be fewer than given."""
        done = wintypes.DWORD()
        return done.value if kernel.WriteFile(self.handle, data, min(len(data), 65536), done, None) else 0


def end_with_us(process):
    """The browser ends when this program does, even when it is killed."""
    job = kernel.CreateJobObjectW(None, None)
    limits = (ctypes.c_byte * 144)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000  # KILL_ON_JOB_CLOSE
    if not kernel.SetInformationJobObject(job, 9, limits, len(limits)) or not kernel.AssignProcessToJobObject(job, int(process._handle)):
        print("WARNING: the browser may stay open if this program is killed", flush=True)
    return job


class Host:
    def __init__(self, site, args):
        self.root = Path.cwd().resolve()
        self.shown = "--hidden" not in args
        self.port = 0
        self.stored = {}
        self.size = (1280, 720)
        self.args = []
        i = 0
        while i < len(args):
            if args[i] == "--page-port":
                self.port = int(args[i + 1])
                i += 2
                continue
            self.args.append(args[i])
            if args[i] in FILES and i + 1 < len(args):
                data = (self.root / args[i + 1]).read_bytes()
                inside = f"/agent/{i}{Path(args[i + 1]).suffix}"
                self.stored[inside] = data
                self.args.append(inside)
                size = re.search(rb"^\s*resolution\s+(\d+)x(\d+)", data, re.M)
                if args[i] == "--shot-file" and size:
                    self.size = (int(size[1]), int(size[2]))
                i += 1
            i += 1
        self.site = serve.server(site, self.port, "https://127.0.0.1:*", quiet=True)
        self.outgoing = queue.Queue()
        self.pipe = None
        self.wanted = None

    def place(self, path):
        """Where a file of the page's goes here."""
        real = (self.root / path.lstrip("/")).resolve()
        if not real.is_relative_to(self.root / ".duck"):
            raise PermissionError(f"the page may not write {path}")
        real.parent.mkdir(parents=True, exist_ok=True)
        return real

    def hear(self, text):
        """A message of the page's, in the order it sent them."""
        message = json.loads(text)
        op = message["op"]
        try:
            if op == "send":
                self.outgoing.put(base64.b64decode(message["data"]))
            elif op == "open":
                self.wanted = message["pipe"]
            elif op == "write":
                self.place(message["path"]).write_bytes(base64.b64decode(message["data"]))
            elif op == "note":
                with self.place(message["path"]).open("a", encoding="utf-8", newline="\n") as target:
                    target.write(message["text"] + "\n")
            elif op == "remove":
                self.place(message["path"]).unlink(missing_ok=True)
        except OSError as error:
            print(f"ERROR: {error}", flush=True)

    def run(self):
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        page = Browser(self.shown, self.size, sound=self.shown)
        self.job = end_with_us(page.process)
        page.log = Log()
        try:
            return self.play(page)
        finally:
            page.close()

    def play(self, page):
        page.bind("quaxelHost", self.hear)
        page.call("Emulation.setDeviceMetricsOverride", width=self.size[0], height=self.size[1], deviceScaleFactor=1, mobile=False)
        url = f"http://127.0.0.1:{self.site.server_port}/"
        page.go(url + "launch.json")
        game = re.search(r'data-game="([^"]+)"', (Path(self.site.RequestHandlerClass.keywords["directory"]) / "index.html").read_text(encoding="utf-8"))[1]
        for name, data in self.stored.items():
            page.run(f"localStorage.setItem({json.dumps(f'quaxel/{game}/{name}')}, '{base64.b64encode(data).decode()}')")
        page.go(url + "?" + urlencode([("arg", a) for a in self.args]))
        page.run(HOLD)
        left, asked, told = b"", 0.0, False
        while True:
            busy = False
            if self.wanted and not self.pipe:
                self.pipe = Pipe(self.wanted)
            if self.pipe and not told:
                data = self.pipe.read()
                if data is None:
                    # Nobody is left to play; the game ends by itself.
                    told = True
                    page.run("quaxelAgent.gone = true", 600)
                elif data:
                    busy = True
                    page.run(f"quaxelAgent.hear('{base64.b64encode(data).decode()}')", 600)
                if not left and not self.outgoing.empty():
                    left = self.outgoing.get()
                if left:
                    taken = self.pipe.write(left)
                    left = left[taken:]
                    busy = busy or taken > 0
            if page.process.poll() is not None:
                print("The browser was closed", flush=True)
                return 1
            now = time.monotonic()
            if now - asked > 0.25:
                asked = now
                hidden, text = page.run("[document.querySelector('#status').hidden, document.querySelector('#status-text').textContent]", 600)
                closed = re.search(r"closed \((-?\d+)\)", text)
                if not hidden and closed:
                    return int(closed[1])
                if not hidden and not text.startswith(("Loading ", "Preparing ")):
                    print(text, flush=True)
                    return 1
            if not busy:
                time.sleep(0.002)


class Log(list):
    """The page's console, printed as it comes."""

    def append(self, line):
        print(line, flush=True)


if __name__ == "__main__":
    if len(sys.argv) < 2 or not (Path(sys.argv[1]) / "index.html").is_file():
        sys.exit("agent.py: no packaged site there; build the debug web version first (build.ps1 -Platform web)")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(Host(Path(sys.argv[1]).resolve(), sys.argv[2:]).run())
