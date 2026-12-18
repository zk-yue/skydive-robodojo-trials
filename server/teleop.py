"""Authenticated, loopback-only WebSocket bridge. Simulation stays on the Kit thread."""
import asyncio
import hmac
import json
import os
import sys
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from aiohttp import WSMsgType, web

LIMITS = dict(x=10, y=10, z=10, rx=5, ry=5, rz=5, grip=100)
FRAME_MAX_AGE = 0.65
COMMAND_MAX_AGE = 0.24


class Bridge:
    """Pass browser commands and the latest camera frame between threads."""

    def __init__(self, task):
        self.task = task
        self.key = (Path(os.environ["SKY_RUNTIME"]) / "key").read_text().strip()
        self.clients = set()
        self.pending = deque(maxlen=2)
        self.lock = threading.Lock()
        self.seq = 0
        self.metrics = {}
        self.times = {}
        self.latest = None
        self.status("正在启动仿真")
        self.ready = threading.Event()
        threading.Thread(target=self.worker, daemon=True).start()
        if not self.ready.wait(10):
            raise RuntimeError("WebSocket server failed to bind")

    def worker(self):
        async def serve():
            app = web.Application()
            app.router.add_get("/ws", self.socket)
            app.router.add_get("/health", self.health)
            runner = web.AppRunner(app, handle_signals=False, access_log=None)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", 18672).start()
            self.ready.set()
            await asyncio.Future()
        asyncio.run(serve())

    def check(self, request):
        if not hmac.compare_digest(request.headers.get("X-Skydive-Key", ""), self.key):
            raise web.HTTPForbidden()

    async def health(self, request):
        self.check(request)
        with self.lock:
            status = {
                "task": self.task, "seq": self.seq, "clients": len(self.clients),
                "status": self.state, **self.metrics,
            }
        return web.json_response(status)

    async def send_frames(self, ws):
        prev = None
        while not ws.closed:
            msg = self.latest
            if msg is not None and msg is not prev:
                await asyncio.wait_for(ws.send_str(msg), 2)
                prev = msg
            await asyncio.sleep(.008)

    async def socket(self, request):
        self.check(request)
        ws = web.WebSocketResponse(max_msg_size=2048, compress=False, heartbeat=10)
        await ws.prepare(request)
        self.clients.add(ws)
        sender = asyncio.create_task(self.send_frames(ws))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    break
                obj = json.loads(msg.data)
                if obj.get("type") == "ping":
                    await ws.send_json({"type": "pong", "t": obj.get("t")})
                else:
                    self.receive(obj)
                if sender.done():
                    break
        finally:
            self.clients.discard(ws)
            sender.cancel()
            if not self.clients:
                self.receive({"type": "stop"})
        return ws

    def receive(self, obj):
        op = obj.get("type")
        now = time.monotonic()
        with self.lock:
            # The preview is a single frozen frame. Only its exact sequence
            # can start this round, even if it has been open for minutes.
            if self.state == "waiting":
                if op == "start" and type(obj.get("seq")) is int and obj["seq"] == self.seq:
                    self.pending.clear()
                    self.pending.append((now, obj))
                return
            if op in ("release", "stop"):
                self.pending.clear()
                if op == "stop":
                    self.pending.append((now, obj))
                return
            seq = obj.get("seq")
            if type(seq) is not int or self.state != "ready" or now - self.times.get(seq, 0) > FRAME_MAX_AGE:
                return
            if op in ("move", "down") and (type(obj.get("arm")) is not int or obj["arm"] not in (0, 1)):
                return
            if op in ("home", "reset", "down"):
                self.pending.clear()
            elif op == "move":
                axis, delta = obj.get("axis"), obj.get("delta")
                if not isinstance(axis, str) or axis not in LIMITS:
                    return
                if type(delta) not in (float, int) or not 0 < abs(delta) <= LIMITS[axis]:
                    return
            else:
                return
            self.pending.append((now, obj))

    def pop(self):
        with self.lock:
            while self.pending:
                queued_at, cmd = self.pending.popleft()
                if time.monotonic() - queued_at < COMMAND_MAX_AGE or cmd["type"] == "stop":
                    return cmd

    def status(self, message):
        with self.lock:
            self.pending.clear()
            self.times.clear()
            self.state = message
            self.latest = json.dumps(dict(type="status", message=message))

    def publish(self, data, metrics, waiting=False):
        from motion import jpeg

        data["images"] = [jpeg(img) for img in data["images"]]
        # The simulation publishes the preview and drains the single encoder
        # job before publishing synchronously again.
        seq = self.seq + 1
        msg = json.dumps(
            {"type": "frame", "seq": seq, "task": self.task, "started": not waiting, **data, **metrics},
            separators=(",", ":"), allow_nan=False,
        )
        with self.lock:
            self.seq = seq
            self.metrics = metrics
            self.times[seq] = time.monotonic()
            self.times.pop(seq - 32, None)
            self.state = "waiting" if waiting else "ready"
            self.latest = msg


def run(env, app, restart_layout, start_args, task):
    from motion import Controller, STEPS
    from pacing import Pacer

    bridge = Bridge(task)

    def preview():
        controller = Controller(env)
        pacer = Pacer(env.sim.sim, STEPS * env.dt)
        bridge.publish(controller.frame(), pacer.metrics(), waiting=True)
        return controller, pacer

    controller, pacer = preview()
    # Bound encoding to one frame. The controller copies camera buffers first.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="camera") as encoder:
        job = None
        while app.is_running():
            cmd = bridge.pop()
            if bridge.state == "waiting":
                if not cmd or cmd["type"] != "start" or not bridge.clients:
                    time.sleep(.015)
                    continue
                bridge.status("正在开始本局")
                cmd = None
            if cmd and cmd["type"] == "reset":
                if job:
                    job.result()
                    job = None
                bridge.status("正在重置本局")
                try:
                    restart_layout(env)
                except Exception:
                    # Recover the same seed in a fresh Kit context.
                    traceback.print_exc()
                    os.execv(sys.executable, [sys.executable, *start_args])
                controller, pacer = preview()
                continue
            if not bridge.clients:
                if job:
                    job.result()
                    job = None
                if cmd or pacer.active:
                    controller.stop_arms()
                pacer.active = False
                if not bridge.seq or bridge.state != "ready":
                    bridge.publish(controller.frame(), pacer.metrics())
                time.sleep(.02)
                continue
            if not pacer.active:
                pacer.resume()
            controller.step(cmd)
            if pacer.completed() and (job is None or job.done()):
                if job:
                    job.result()
                metrics = pacer.metrics()
                job = encoder.submit(bridge.publish, controller.frame(), metrics)
                if bridge.seq % 250 == 10:
                    print("Simulation", metrics)
        if job:
            job.result()
