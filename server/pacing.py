"""Pace a fixed-dt simulation against a monotonic clock, independent of camera FPS."""
from collections import deque
import time


class Pacer:
    def __init__(self, sim, block):
        self.sim = sim
        self.block = block
        self.zero = sim.current_time
        self.active = False
        self.samples = deque()
        self.rtf = None

    def resume(self):
        wall = time.monotonic()
        simulated = self.sim.current_time
        self.origin = wall - simulated
        self.samples.clear()
        self.samples.append((wall, simulated))
        self.rtf = None
        self.last_capture = float("-inf")
        self.active = True

    def completed(self):
        """Never skip physics. If a render blocked Kit, run physics until caught up."""
        simulated = self.sim.current_time
        deadline = self.origin + simulated
        now = time.monotonic()
        if now < deadline:
            time.sleep(deadline - now)
            now = time.monotonic()
        lag = now - deadline
        # Bound the catch-up burst after long OS/driver stalls. Actual elapsed time
        # remains in the measurement even if the scheduler must rebase.
        if lag > .30:
            self.origin += lag - .30
        self.samples.append((now, simulated))
        while len(self.samples) > 2 and self.samples[1][0] <= now - 3:
            self.samples.popleft()
        start, before = self.samples[0]
        if now - start >= 1:
            self.rtf = round((simulated - before) / (now - start), 3)
        # Reserve extra physics time for contact solves, but keep fresh frames
        # available inside the 650 ms control freshness window.
        if lag > self.block * .2 and now - self.last_capture < .36:
            return False
        self.last_capture = now
        return True

    def metrics(self):
        return dict(simTime=round(self.sim.current_time - self.zero, 4),
                    rtf=self.rtf, physicsDt=self.sim.get_physics_dt())
