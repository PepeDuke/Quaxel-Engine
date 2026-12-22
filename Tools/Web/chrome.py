"""Drives a Chrome or Edge of its own over the DevTools protocol, for tests.

Uses a fresh profile, never the user's, and only Python's standard library.
"""
import base64
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request

PLACES = [r"%ProgramFiles%\Google\Chrome\Application\chrome.exe", r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
          r"%LocalAppData%\Google\Chrome\Application\chrome.exe", r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"]


def find_browser():
    for place in PLACES:
        path = Path(os.path.expandvars(place))
        if path.is_file():
            return path
    raise RuntimeError("neither Chrome nor Edge is installed")


class Socket:
    """The client end of one WebSocket, text messages only."""

    def __init__(self, url):
        host, path = url.removeprefix("ws://").split("/", 1)
        name, port = host.split(":")
        self.raw = socket.create_connection((name, int(port)), 10)
        key = base64.b64encode(os.urandom(16)).decode()
        self.raw.sendall((f"GET /{path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self.stream = self.raw.makefile("rb")
        if b"101" not in self.stream.readline():
            raise RuntimeError("the browser refused the DevTools connection")
        while self.stream.readline().strip():
            pass
        self.raw.settimeout(None)

    def send(self, text):
        data = text.encode()
        mask = os.urandom(4)
        size = len(data)
        head = struct.pack("!BB", 0x81, 0x80 | size) if size < 126 else (
            struct.pack("!BBH", 0x81, 0xFE, size) if size < 65536 else struct.pack("!BBQ", 0x81, 0xFF, size))
        # XOR with the repeated mask, as one big number.
        key = (mask * (size // 4 + 1))[:size]
        self.raw.sendall(head + mask + (int.from_bytes(data, "big") ^ int.from_bytes(key, "big")).to_bytes(size, "big"))

    def receive(self):
        whole = b""
        while True:
            head = self.stream.read(2)
            if len(head) < 2:
                return None
            size = head[1] & 127
            if size == 126:
                size = struct.unpack("!H", self.stream.read(2))[0]
            elif size == 127:
                size = struct.unpack("!Q", self.stream.read(8))[0]
            data = self.stream.read(size)
            if head[0] & 15 == 8:
                return None
            if head[0] & 15 > 2:
                continue
            whole += data
            if head[0] & 128:
                return whole.decode()


class Page:
    """A page, or a page embedded in one. `log` holds its console, errors and refused requests."""

    def attach(self, address):
        self.log, self.answers, self.next, self.bound = [], {}, 0, {}
        self.arrived = threading.Condition()
        self.socket = Socket(address)
        threading.Thread(target=self.listen, daemon=True).start()
        for domain in ("Page", "Runtime", "Log"):
            self.call(domain + ".enable")

    @staticmethod
    def wait(ready, seconds, what):
        deadline = time.monotonic() + seconds
        while not ready():
            if time.monotonic() > deadline:
                raise TimeoutError(f"waited {seconds} s for {what}")
            time.sleep(0.1)

    def listen(self):
        while True:
            try:
                text = self.socket.receive()
            except OSError:
                text = None
            if text is None:
                return
            message = json.loads(text)
            method, params = message.get("method"), message.get("params", {})
            if method == "Runtime.consoleAPICalled":
                self.log.append(" ".join(str(a.get("value", a.get("description", ""))) for a in params["args"]))
            elif method == "Runtime.exceptionThrown":
                detail = params["exceptionDetails"]
                self.log.append("EXCEPTION " + detail.get("exception", {}).get("description", detail["text"]))
            elif method == "Log.entryAdded":
                self.log.append("BROWSER " + params["entry"]["level"] + " " + params["entry"]["text"] + " " + params["entry"].get("url", ""))
            elif method == "Runtime.bindingCalled" and params["name"] in self.bound:
                self.bound[params["name"]](params["payload"])
            if "id" in message:
                with self.arrived:
                    self.answers[message["id"]] = message
                    self.arrived.notify_all()

    def call(self, method, seconds=30, **params):
        with self.arrived:
            self.next += 1
            number = self.next
            self.socket.send(json.dumps({"id": number, "method": method, "params": params}))
            if not self.arrived.wait_for(lambda: number in self.answers, seconds):
                raise TimeoutError(method)
            answer = self.answers.pop(number)
        if "error" in answer:
            raise RuntimeError(f"{method}: {answer['error']}")
        return answer["result"]

    def bind(self, name, hear):
        """Gives the page, and those after it, a function whose text goes to hear, which must not call the page."""
        self.bound[name] = hear
        self.call("Runtime.addBinding", name=name)

    def go(self, url):
        self.call("Page.navigate", url=url)
        self.wait(lambda: self.run("document.readyState") == "complete" and self.run("location.href") != "about:blank", 30, url)

    def run(self, script, seconds=30):
        result = self.call("Runtime.evaluate", seconds, expression=script, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"].get("exception", {}).get("description", "script failed"))
        return result["result"].get("value")

    def picture(self, path):
        Path(path).write_bytes(base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"]))


class Frame(Page):
    """A page of another site inside a page, which the browser runs apart."""

    def __init__(self, address):
        self.attach(address)

    def go(self, url):
        self.run(f"window.leaving = true; location.href = {json.dumps(url)}; 1")

        def there():
            try:
                return self.run("!window.leaving && document.readyState == 'complete'")
            except RuntimeError:
                return False
        self.wait(there, 30, url)


class Browser(Page):
    """A browser with one page."""

    def __init__(self, shown=False, size=(1280, 720), sound=False):
        self.profile = Path(tempfile.mkdtemp(prefix="quaxel_chrome_"))
        command = [str(find_browser()), f"--user-data-dir={self.profile}", "--remote-debugging-port=0", "--no-first-run",
                   "--no-default-browser-check", "--disable-extensions", "--autoplay-policy=no-user-gesture-required",
                   "--disable-popup-blocking", f"--window-size={size[0]},{size[1]}"]
        if not sound:
            command.append("--mute-audio")
        if not shown:
            command.append("--headless=new")
        self.process = subprocess.Popen([*command, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            port_file = self.profile / "DevToolsActivePort"
            self.wait(lambda: port_file.is_file() and port_file.read_text().count("\n") >= 1, 30, "the browser's port")
            self.port = port_file.read_text().split()[0]
            self.attach(next(t for t in self.targets() if t["type"] == "page")["webSocketDebuggerUrl"])
        except BaseException:
            self.close()
            raise

    def targets(self):
        return json.load(urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json", timeout=10))

    def frame(self, url):
        """The embedded page whose address starts with url."""
        found = []
        self.wait(lambda: found.extend(t for t in self.targets() if t["type"] == "iframe" and t["url"].startswith(url)) or found, 30, url)
        return Frame(found[0]["webSocketDebuggerUrl"])

    def window(self, url):
        """The window some page opened, by the start of its address."""
        found = []
        self.wait(lambda: found.extend(t for t in self.targets() if t["type"] == "page" and t["url"].startswith(url)) or found, 30, url)
        return Frame(found[0]["webSocketDebuggerUrl"])

    def close(self):
        # The browser's own processes only: taskkill /T follows this one.
        if self.process.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.process.pid)], capture_output=True)
            else:
                self.process.kill()
            self.process.wait(timeout=15)
        for _ in range(20):
            shutil.rmtree(self.profile, ignore_errors=True)
            if not self.profile.exists():
                break
            time.sleep(0.25)
