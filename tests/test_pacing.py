import unittest
from types import SimpleNamespace
from unittest.mock import patch

from server.pacing import Pacer


class TimingTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.sim = SimpleNamespace(current_time=2.8, get_physics_dt=lambda: .004)
        self.pacer = Pacer(self.sim, .04)
        clock = patch("server.pacing.time")
        timer = clock.start()
        self.addCleanup(clock.stop)
        timer.monotonic.side_effect = lambda: self.now
        timer.sleep.side_effect = self.elapse
        self.pacer.resume()

    def elapse(self, seconds):
        self.now += seconds

    def play(self, ticks, cost, render):
        frames = 0
        for _ in range(ticks):
            self.elapse(cost)
            self.sim.current_time += .04
            if self.pacer.completed():
                frames += 1
                self.elapse(render)
        return frames

    def test_camera_can_drop_frames_but_physics_runs_in_real_time(self):
        frames = self.play(250, .009, .051)
        self.assertEqual(self.pacer.metrics()["simTime"], 10.)
        self.assertAlmostEqual(self.now - 100, 10, delta=.08)
        self.assertGreater(frames, 100)
        self.assertLess(frames, 250)
        self.assertAlmostEqual(self.pacer.rtf, 1., delta=.02)

    def test_disconnection_does_not_cause_catchup(self):
        self.play(25, .01, .01)
        self.elapse(30)
        self.pacer.resume()
        self.assertIsNone(self.pacer.rtf)
        self.play(50, .01, .01)
        self.assertAlmostEqual(self.now - 100, 33, delta=.03)
        self.assertEqual(self.pacer.metrics()["simTime"], 3.)

    def test_sustained_contact_with_little_time_for_cameras(self):
        frames = self.play(500, .0355, .031)
        self.assertAlmostEqual(self.now - 100, 20, delta=.08)
        self.assertAlmostEqual(self.pacer.rtf, 1., delta=.02)
        self.assertGreater(frames, 50)

    def test_overload_is_visible(self):
        frames = self.play(200, .05, .055)
        self.assertLess(self.pacer.rtf, .8)
        self.assertGreater(frames, 23)


if __name__ == "__main__":
    unittest.main()
