"""End-to-end two-process Windows UDP integration test.

Builds two completely separate executables:
  1. Server.exe referencing Quaxel.Server.dkp (server-only, no quaxel_net_client)
  2. Client.exe referencing Quaxel.Windows.dkp (client-only, no quaxel_net_server)

Launches both processes and verifies real Winsock UDP + NetChannel handshake,
command delivery, authoritative snapshot reconciliation, and reliable BreakEvent
delivery across process boundaries.
"""
import argparse
from pathlib import Path
from queue import Queue
import subprocess
import sys
import tempfile
from threading import Thread

ROOT = Path(__file__).resolve().parents[1]

parser = argparse.ArgumentParser()
parser.add_argument("--builder", type=Path)
parser.add_argument("--compiler", type=Path)
args = parser.parse_args()

duck_root = ROOT.parent / "Duck"
if args.builder:
    BUILDER = args.builder.resolve()
else:
    candidates = [duck_root / "build/Release/duck.exe", duck_root / "build/Debug/duck.exe", duck_root / "build/duck"]
    BUILDER = next((p for p in candidates if p.is_file()), None)
    if BUILDER is None:
        sys.exit("Duck build tool not found; pass --builder")

if args.compiler:
    COMPILER = args.compiler.resolve()
else:
    # Prefer the newest duckc.exe (Debug may be newer than Release during Duck development).
    candidates = [duck_root / "build/Debug/duckc.exe", duck_root / "build/Release/duckc.exe"]
    existing = [p for p in candidates if p.is_file()]
    if not existing:
        sys.exit("duckc not found; pass --compiler")
    COMPILER = max(existing, key=lambda p: p.stat().st_mtime)

SERVER_SRC = r"""
QuaxelNetEndpoint ToEndpoint(QuaxelNetAddress addr)
{
    QuaxelNetEndpoint ep
    ep.Family = addr.Family
    ep.Port = addr.Port
    for i : 0; i < 16; i++ { ep.Address[i] = addr.Bytes[i] }
    return ep
}

QuaxelNetAddress ToAddress(QuaxelNetEndpoint ep)
{
    QuaxelNetAddress addr
    addr.Family = ep.Family
    addr.Port = ep.Port
    for i : 0; i < 16; i++ { addr.Bytes[i] = ep.Address[i] }
    return addr
}

double NowSeconds(long freq, long originTicks)
{
    if freq <= (long)0 { return 0.0 }
    return (double)(QuaxelNet.NowTicks() - originTicks) / (double)freq
}

FlushOutbox(QuaxelPacketOutbox& outbox)
{
    QuaxelNetEndpoint to
    uint8 [1200] data
    int len = 0
    while outbox.Pop(to, data, len) {
        QuaxelNet.QueueSend(ToAddress(to), &data[0], len)
    }
    QuaxelNet.FlushSendBatch()
}

Main()
{
    if !QuaxelNet.OpenHost("127.0.0.1", (uint16)0) {
        Print("SERVER_OPEN_FAILED")
        return
    }
    uint16 port = QuaxelNet.LocalPort()
    Print((int)port)
    Print(null)

    long freq = QuaxelNet.ClockFrequency()
    long originTicks = QuaxelNet.NowTicks()
    QuaxelNetServer server
    server.SnapshotIntervalTicks = 1
    if !server.EnableSecurity() {
        Print("SERVER_CRYPTO_FAILED")
        return
    }
    QuaxelPacketOutbox outbox

    QuaxelNetAddress fromAddr
    uint8 [1200] buf
    long arrival = (long)0
    bool sentBreak = false
    int stepped = 0
    double lastStepSec = 0.0
    double doneAtSec = -1.0

    for iter : 0; iter < 5000000; iter++ {
        double now = NowSeconds(freq, originTicks)
        int got = QuaxelNet.Receive(fromAddr, &buf[0], 1200, arrival)
        while got > 0 {
            double arrSec = freq > (long)0 ? (double)(arrival - originTicks) / (double)freq | now
            server.OnDatagram(ToEndpoint(fromAddr), buf, got, arrSec, outbox)
            got = QuaxelNet.Receive(fromAddr, &buf[0], 1200, arrival)
        }

        if server.ConnectedCount() > 0 && now - lastStepSec >= 0.016 {
            lastStepSec = now
            server.BeginTick()
            QuaxelPlayerCommand cmd
            bool guessed = true
            if server.GetLastCommand((uint32)42, cmd, guessed) && !guessed {
                stepped++
                QuaxelNetMoveState st
                st.Position = vec3((float)cmd.Tick, 0.0, 0.0)
                st.Velocity = vec3(5.0, 0.0, 0.0)
                server.SetPeerMoveState((uint32)42, st)
                if !sentBreak && cmd.Tick >= (uint32)3 {
                    sentBreak = true
                    uint8 [256] payload
                    payload[0] = (uint8)77
                    server.SendReliable((uint32)42, QuaxelPacketKind.BreakEvent, payload, 1)
                }
            }
            server.EndTickUdp(now, outbox)
            if stepped >= 5 && sentBreak && doneAtSec < 0.0 {
                doneAtSec = now
            }
        }
        FlushOutbox(outbox)

        if doneAtSec >= 0.0 && now >= doneAtSec + 0.08 {
            break
        }
        if now > 5.0 { break }
    }

    QuaxelNet.Close()
    if stepped >= 5 && sentBreak {
        Print("SERVER_OK")
    } else {
        Print("SERVER_TIMEOUT")
    }
}
"""

CLIENT_SRC = r"""
QuaxelNetEndpoint ToEndpoint(QuaxelNetAddress addr)
{
    QuaxelNetEndpoint ep
    ep.Family = addr.Family
    ep.Port = addr.Port
    for i : 0; i < 16; i++ { ep.Address[i] = addr.Bytes[i] }
    return ep
}

QuaxelNetAddress ToAddress(QuaxelNetEndpoint ep)
{
    QuaxelNetAddress addr
    addr.Family = ep.Family
    addr.Port = ep.Port
    for i : 0; i < 16; i++ { addr.Bytes[i] = ep.Address[i] }
    return addr
}

double NowSeconds(long freq, long originTicks)
{
    if freq <= (long)0 { return 0.0 }
    return (double)(QuaxelNet.NowTicks() - originTicks) / (double)freq
}

FlushOutbox(QuaxelPacketOutbox& outbox)
{
    QuaxelNetEndpoint to
    uint8 [1200] data
    int len = 0
    while outbox.Pop(to, data, len) {
        QuaxelNet.QueueSend(ToAddress(to), &data[0], len)
    }
    QuaxelNet.FlushSendBatch()
}

uint16 ReadPortFromFile(string path)
{
    file f
    if !f.Open(path) { return (uint16)0 }
    string text = f.ReadText()
    f.Close()
    int val = 0
    for i : 0; i < Length(text); i++ {
        int ch = (int)CodeUnitAt(text, i)
        if ch >= 48 && ch <= 57 {
            val = val * 10 + (ch - 48)
        }
    }
    return (uint16)val
}

Main()
{
    uint16 serverPort = ReadPortFromFile("server_port.txt")
    if serverPort == (uint16)0 {
        Print("CLIENT_BAD_PORT")
        return
    }
    if !QuaxelNet.OpenHost("127.0.0.1", (uint16)0) {
        Print("CLIENT_OPEN_FAILED")
        return
    }

    long freq = QuaxelNet.ClockFrequency()
    long originTicks = QuaxelNet.NowTicks()
    QuaxelNetEndpoint serverEp = QuaxelNetEndpoint.LoopbackV4(serverPort)
    QuaxelNetClient client
    if !client.EnableSecurity() {
        Print("CLIENT_CRYPTO_FAILED")
        return
    }
    QuaxelPacketOutbox outbox
    client.ConnectUdp((uint32)42, serverEp, 0.0, outbox)
    FlushOutbox(outbox)

    QuaxelNetAddress fromAddr
    uint8 [1200] buf
    long arrival = (long)0
    uint32 sentTicks = (uint32)0
    bool gotReliableBreak = false
    double lastSendSec = 0.0

    for iter : 0; iter < 500000; iter++ {
        double now = NowSeconds(freq, originTicks)
        int got = QuaxelNet.Receive(fromAddr, &buf[0], 1200, arrival)
        while got > 0 {
            double arrSec = freq > (long)0 ? (double)(arrival - originTicks) / (double)freq | now
            client.OnDatagram(ToEndpoint(fromAddr), buf, got, arrSec, outbox)
            got = QuaxelNet.Receive(fromAddr, &buf[0], 1200, arrival)
        }

        if client.State == QuaxelNetConnectionState.Connected {
            if sentTicks < (uint32)12 && now - lastSendSec >= 0.008 {
                lastSendSec = now
                sentTicks++
                QuaxelPlayerCommand cmd = client.Commands.Build(sentTicks, vec3(1.0, 0.0, 0.0), 0.5, 0.0, (uint16)QuaxelCommandButtons.Dash)
                client.SendCommandUdp(cmd, now, outbox)
            }
            client.FlushReliableUdp(now, outbox)
            QuaxelReliableMessage rel
            while client.PopReliable(rel) {
                if rel.Kind == QuaxelPacketKind.BreakEvent && rel.Length == 1 && (int)rel.Data[0] == 77 {
                    gotReliableBreak = true
                }
            }
        }
        FlushOutbox(outbox)

        if client.LastServerAckedTick >= (uint32)5 && gotReliableBreak {
            break
        }
        if now > 5.0 { break }
    }

    QuaxelNet.Close()
    if client.State == QuaxelNetConnectionState.Connected && client.Cipher.Ready && client.LastServerAckedTick >= (uint32)5 && gotReliableBreak {
        Print("CLIENT_OK")
    } else {
        Print("CLIENT_FAILED")
    }
}
"""


def build_exe(work_dir: Path, name: str, ref_manifest: Path, src: str, deps: list[str]) -> Path:
    sub = work_dir / name
    sub.mkdir(parents=True, exist_ok=True)
    (sub / "Main.dk").write_text(src, encoding="utf-8")
    dep_list = ", ".join(f'"{d}"' for d in deps)
    manifest = sub / f"{name}.dkp"
    manifest.write_text(
        f'version = 1\n'
        f'references = ["{ref_manifest.as_posix()}"]\n'
        f'[project]\nname = "{name}"\nentry = "app"\n'
        f'[modules.app]\nsources = ["Main.dk"]\ndepends = [{dep_list}]\n',
        encoding="utf-8",
    )
    cmd = [str(BUILDER), "build", str(manifest), "--compiler", str(COMPILER)]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if res.returncode != 0:
        raise RuntimeError(f"Failed to build {name}:\n{res.stdout}\n{res.stderr}")
    return sub / ".duck" / "build" / "debug" / f"{name}.exe"


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="quaxel_udp_peer_") as tmp:
        work = Path(tmp)
        server_exe = build_exe(
            work,
            "UdpServer",
            ROOT / "Quaxel.Server.dkp",
            SERVER_SRC,
            ["quaxel_core", "quaxel_platform", "quaxel_net_shared", "quaxel_net_server"],
        )
        client_exe = build_exe(
            work,
            "UdpClient",
            ROOT / "Quaxel.Windows.dkp",
            CLIENT_SRC,
            ["quaxel_core", "quaxel_platform", "quaxel_net_shared", "quaxel_net_client"],
        )

        with subprocess.Popen(
            [str(server_exe)],
            cwd=work,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as server:
            try:
                q: Queue[str] = Queue()
                Thread(target=lambda: q.put(server.stdout.readline()), daemon=True).start()
                port_line = q.get(timeout=10).strip()
                port = int(port_line)
                assert 0 < port <= 65535, f"Invalid port from server: {port_line!r}"
                (work / "server_port.txt").write_text(str(port), encoding="utf-8")

                client_res = subprocess.run([str(client_exe)], cwd=work, capture_output=True, text=True, timeout=15)
                server_out, server_err = server.communicate(timeout=15)

                assert client_res.returncode == 0, f"Client failed: {client_res.stdout}\n{client_res.stderr}"
                assert server.returncode == 0, f"Server failed: {server_out}\n{server_err}"
                assert "CLIENT_OK" in client_res.stdout, f"Unexpected client output: {client_res.stdout!r}"
                assert "SERVER_OK" in server_out, f"Unexpected server output: {server_out!r}"
                print(f"Two-process Windows UDP test PASSED on 127.0.0.1:{port} (SERVER_OK + CLIENT_OK)")
            finally:
                if server.poll() is None:
                    server.kill()


if __name__ == "__main__":
    main()
