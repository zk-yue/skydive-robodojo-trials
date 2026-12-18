#!/usr/bin/env python3
"""Mac-only static UI and WebSocket relay. Uses the system Python and OpenSSH."""
import argparse
import base64
import fcntl
import json
import mimetypes
import os
import select
import shlex
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
STATE = ROOT / ".local"
CONTROL = STATE / "control.sock"
TUNNEL = STATE / "tunnel.sock"
LOG = STATE / "console.log"
CONFIG = ROOT / "skydive.local.json"
LOOPBACK = "127.0.0.1"
CONSOLE_PORT = 18671
SIMULATOR_ADDRESS = f"{LOOPBACK}:18672"
URL = f"http://{LOOPBACK}:{CONSOLE_PORT}/"
HOSTS = {f"{LOOPBACK}:{CONSOLE_PORT}", f"localhost:{CONSOLE_PORT}"}
SSH = [
    "/usr/bin/ssh", "-T",
    "-oBatchMode=yes", "-oStrictHostKeyChecking=yes", "-oConnectTimeout=8",
    "-oControlMaster=no", "-oControlPath=none",
    "-oServerAliveInterval=5", "-oServerAliveCountMax=3",
]


def load_remote():
    try:
        config = json.loads(CONFIG.read_text(encoding="utf-8"))
        host = config["ssh_host"]
        directory = config["remote_dir"]
    except FileNotFoundError:
        raise RuntimeError("请复制 skydive.example.json 为 skydive.local.json 并填写连接配置。") from None
    except (KeyError, TypeError, ValueError):
        raise RuntimeError("skydive.local.json 需要包含 ssh_host 和 remote_dir。") from None
    if not isinstance(host, str) or not host or host.startswith("-") or any(c.isspace() for c in host):
        raise RuntimeError("ssh_host 应填写有效的 SSH 主机名或别名。")
    if not isinstance(directory, str) or not directory.strip() or directory.startswith("~") or "\x00" in directory:
        raise RuntimeError("remote_dir 应填写绝对路径或相对于 SSH 登录目录的路径。")
    return host, directory


def remote_service(action):
    host, directory = load_remote()
    command = f"cd -- {shlex.quote(directory)} && bash server/service.sh {action} >&2"
    if action == "start":
        command += " && cat runtime/key"
    result = subprocess.run(
        [*SSH, "-oClearAllForwardings=yes", "--", host, command],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, check=True, timeout=45,
    )
    if action == "start":
        # Never put the secret in argv, the UI, or the console log.
        key = result.stdout.strip()
        if not (1 <= len(key) <= 512 and all(33 <= c <= 126 for c in key)):
            raise RuntimeError("服务器没有返回有效的连接密钥")
        return key


def keep_tunnel(stop, host):
    # Use a private Unix socket instead of exposing a second TCP port on the Mac.
    command = [*SSH, "-N", "-oExitOnForwardFailure=yes", "-oStreamLocalBindUnlink=yes",
               "-L", f"{TUNNEL}:{SIMULATOR_ADDRESS}", "--", host]
    while not stop.is_set():
        with subprocess.Popen(command, stdin=subprocess.DEVNULL) as proc:
            while proc.poll() is None and not stop.wait(0.25):
                pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        TUNNEL.unlink(missing_ok=True)
        if not stop.is_set():
            print("SSH 隧道断开，两秒后重连。", flush=True)
            stop.wait(2)


class Console(BaseHTTPRequestHandler):
    # Each HTTP request uses a separate socket. Never reuse the connection after
    # tunnelling, and never buffer any bytes from the first WebSocket frame.
    rbufsize = 0
    timeout = 8

    def log_message(self, *args):
        pass

    def reply(self, code, body, mime="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            self.route()
        except (OSError, ValueError):
            # Browser reloads and interrupted SSH streams are normal.
            return

    def route(self):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        if host not in HOSTS or (origin is not None and origin != f"http://{host}"):
            return self.reply(403, b"Forbidden")
        path = unquote(urlsplit(self.path).path)
        if path in ("/ws", "/health"):
            return self.proxy(path, origin)
        asset = (WEB / (path.lstrip("/") or "index.html")).resolve()
        if not asset.is_relative_to(WEB) or not asset.is_file():
            return self.reply(404, b"Not found")
        mime = mimetypes.guess_type(str(asset))[0] or "application/octet-stream"
        self.reply(200, asset.read_bytes(), mime)

    def proxy(self, path, origin):
        lines = [f"GET {path} HTTP/1.1", f"Host: {SIMULATOR_ADDRESS}"]
        if path == "/ws":
            if not origin or self.headers.get("Upgrade", "").lower() != "websocket":
                return self.reply(403, b"Expected local WebSocket")
            challenge = self.headers.get("Sec-WebSocket-Key", "")
            if (self.headers.get("Sec-WebSocket-Version") != "13"
                    or len(base64.b64decode(challenge, validate=True)) != 16):
                return self.reply(400, b"Bad handshake")
            lines.extend(["Connection: Upgrade", "Upgrade: websocket",
                          "Sec-WebSocket-Version: 13", f"Sec-WebSocket-Key: {challenge}"])
        else:
            lines.append("Connection: close")
        if not self.server.key:
            return self.offline()
        # Rebuild the request from an allowlist. No client-supplied cookies,
        # authorization, arbitrary paths or HTTP headers reach the simulator.
        header = ("\r\n".join(lines) + "\r\nX-Skydive-Key: ").encode()
        with socket.socket(socket.AF_UNIX) as peer:
            peer.settimeout(5)
            try:
                peer.connect(str(TUNNEL))
                peer.sendall(header + self.server.key + b"\r\n\r\n")
                first = peer.recv(65536)
            except OSError:
                return self.offline()
            if not first:
                return self.offline()
            self.connection.sendall(first)
            if path == "/health":
                while chunk := peer.recv(65536):
                    self.connection.sendall(chunk)
                return
            # Keep the frames untouched, including ping/pong and close frames.
            pipes = {peer: self.connection, self.connection: peer}
            while True:
                readable, _, _ = select.select(list(pipes), [], [], 60)
                if not readable:
                    return
                for source in readable:
                    chunk = source.recv(65536)
                    if not chunk:
                        return
                    pipes[source].sendall(chunk)

    def offline(self):
        self.reply(503, b'{"ready":false,"status":"connecting"}', "application/json")


def serve():
    host, _ = load_remote()
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    with ThreadingHTTPServer((LOOPBACK, CONSOLE_PORT), Console) as http:
        http.key = None
        CONTROL.unlink(missing_ok=True)
        with socket.socket(socket.AF_UNIX) as ctrl:
            ctrl.bind(str(CONTROL))
            ctrl.listen(2)
            ctrl.settimeout(0.4)
            worker = threading.Thread(target=keep_tunnel, args=(stop, host))
            worker.start()
            threading.Thread(target=http.serve_forever, daemon=True).start()
            try:
                while not stop.is_set():
                    try:
                        client, _ = ctrl.accept()
                        with client:
                            client.settimeout(2)
                            with client.makefile("rb") as reader:
                                msg = reader.readline(1024).strip()
                            if msg == b"stop":
                                stop.set()
                            elif msg.startswith(b"key "):
                                http.key = msg[4:]
                            else:
                                continue
                            client.sendall(b"ok")
                    except OSError:
                        continue
            finally:
                stop.set()
                http.shutdown()
                worker.join()
                CONTROL.unlink(missing_ok=True)


def notify(msg):
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(3)
            sock.connect(str(CONTROL))
            sock.sendall(msg + b"\n")
            return sock.recv(2) == b"ok"
    except (FileNotFoundError, ConnectionRefusedError):
        return False


def start(open_browser):
    print("正在连接 RoboDojo…", flush=True)
    key_message = b"key " + remote_service("start")
    if not notify(key_message):
        with LOG.open("ab") as log:
            proc = subprocess.Popen([sys.executable, str(ROOT / "mac.py"), "_serve"],
                                    cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=log, start_new_session=True, close_fds=True)
        for _ in range(60):
            if notify(key_message):
                break
            if proc.poll() is not None:
                raise RuntimeError(f"控制台启动失败，请检查端口 {CONSOLE_PORT} 及 {LOG}")
            time.sleep(0.1)
        else:
            raise RuntimeError(f"控制台启动超时，请查看 {LOG}")
    for _ in range(100):
        if TUNNEL.is_socket():
            break
        time.sleep(0.1)
    else:
        print(f"SSH 仍在尝试连接。日志位于 {LOG}")
    print(f"控制台已启动，首次加载仿真可能需要几分钟。\n{URL}", flush=True)
    if open_browser:
        subprocess.run(["/usr/bin/open", URL], check=True)


def stop(local_only):
    if notify(b"stop"):
        for _ in range(100):
            if not CONTROL.exists():
                break
            time.sleep(0.1)
        else:
            raise RuntimeError(f"关闭控制台超时，请查看 {LOG}")
    print("本地控制台已关闭。", flush=True)
    if not local_only:
        remote_service("stop")
        print("服务器已处理仿真停止请求。")


def main():
    os.umask(0o077)
    STATE.mkdir(exist_ok=True, mode=0o700)
    parser = argparse.ArgumentParser(description="启动或关闭 RoboDojo 双臂遥控台")
    parser.add_argument("action", choices=["start", "stop", "_serve"])
    parser.add_argument("--no-open", action="store_true", help="不打开浏览器")
    parser.add_argument("--local-only", action="store_true", help="仅关闭本地控制台和 SSH 隧道")
    args = parser.parse_args()
    if args.action == "_serve":
        return serve()
    with (STATE / "command.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "start":
            start(not args.no_open)
        else:
            stop(args.local_only)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(f"操作未完成，请检查 SSH 连接和服务日志。\n{exc}")
