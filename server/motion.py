"""World-space differential IK for the two simulated ARX X5 arms."""
import base64
import time
import warnings

import cv2
import numpy as np
import torch
from scipy.spatial.transform import Rotation

CAMERAS = ("cam_head", "cam_left_wrist", "cam_right_wrist")
# X5A.urdf: link6 to the centre of the fingers' gripping surfaces, along +X.
TCP_OFFSET = .1501
STEPS = 10


def jpeg(rgb):
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 83])
    if not ok:
        raise RuntimeError("Camera encoding failed")
    return base64.b64encode(buf).decode("ascii")


class Arm:
    """Hold the target pose and compute joint targets for one arm."""

    def __init__(self, rm, idx):
        self.rm = rm
        self.robot = rm.robot_list[idx]
        self.body = rm.robot_key[idx]
        self.ids = self.robot.arm_joint_indices
        self.fingers = self.robot.gripper_joint_indices
        self.jac_id = self.body.body_names.index("link6") - 1
        self.limit = self.body.data.joint_pos_limits[0, self.ids].cpu().numpy()
        self.home_q = self.q()
        self.last = self.home_q.copy()
        self.home_xyz, self.home_rot = self.pose()
        self.grip = 1.
        self.target = None
        self.homing = False
        self.down = False
        self.stalled = 0

    def q(self):
        return self.rm.get_joint(self.robot)[0].astype(float)

    def pose(self):
        p = self.rm.get_real_endpose(self.robot)[0].astype(float)
        rot = Rotation.from_quat(p[[4, 5, 6, 3]])
        return p[:3] + TCP_OFFSET * rot.as_matrix()[:, 0], rot

    def actual_grip(self):
        gap = self.rm.get_end_effector_real_val(self.robot)[0].mean()
        return float(np.clip(gap / self.robot.gripper_scale[1], 0, 1))

    def state(self):
        xyz, rot = self.pose()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            angles = (rot * self.home_rot.inv()).as_euler("xyz", degrees=True)
        return dict(xyz=(1000 * xyz).round(2).tolist(), rpy=angles.round(2).tolist(),
                    grip=round(self.actual_grip() * 100, 1))

    def stop(self):
        self.homing = self.down = False
        self.target = None
        self.last = self.q()

    def go_home(self):
        self.stop()
        self.homing = True
        self.remaining = 110

    def point_down(self):
        self.stop()
        self.down = True
        self.target = (self.pose()[0], Rotation.from_quat([-.5, .5, .5, .5]))
        self.remaining = 70

    def move(self, axis, delta):
        self.homing = False
        if axis == "grip":
            self.grip = float(np.clip(self.grip + delta / 100, 0, 1))
            return
        p, rot = self.target or self.pose()
        direction = np.eye(3)["xyz".index(axis[-1])]
        if axis.startswith("r"):
            rot = Rotation.from_rotvec(direction * np.deg2rad(delta)) * rot
        else:
            p = p + direction * delta / 1000
        self.target = (p, rot)
        self.remaining = 9

    def solve(self):
        q = self.q()
        if self.homing:
            self.remaining -= 1
            if self.remaining < 0:
                self.stop()
                return "归位受阻，请先抬高夹爪"
            dq = self.home_q - q
            if np.max(abs(dq)) < .003:
                self.homing = False
                self.last = self.home_q.copy()
                return
            self.last = q + dq / max(1., np.max(abs(dq)) / .085)
            return
        if self.target is None:
            return
        p, rot = self.pose()
        pt, rt = self.target
        dp = pt - p
        dr = (rt * rot.inv()).as_rotvec()
        if np.linalg.norm(dp) < .00009 and np.linalg.norm(dr) < .0006:
            self.target = None
            self.down = False
            return
        self.remaining -= 1
        if self.down:
            dr /= max(1., np.linalg.norm(dr) / .087)
        self.stalled = self.stalled + 1 if np.linalg.norm(self.last - q) > .012 else 0
        if self.stalled > 4 and np.linalg.norm(dp) > .003 and not self.down:
            self.stop()
            return "检测到阻力，请调整方向或先让夹爪朝下"
        if self.remaining < 0 or np.linalg.norm(dp) > .028 or np.linalg.norm(dr) > .24:
            self.stop()
            return "目标受限，请反向移动或调整姿态"
        # Fixed base: PhysX omits the root row. Shift link6's world Jacobian to the TCP.
        jac = self.body.root_physx_view.get_jacobians()[0, self.jac_id].cpu().numpy()
        jac = jac[:, self.ids].astype(float)
        jac[:3] += np.cross(jac[3:].T, TCP_OFFSET * rot.as_matrix()[:, 0]).T
        jac[3:] *= .22
        err = np.r_[dp, dr * .22]
        dq = jac.T @ np.linalg.solve(jac @ jac.T + .003**2 * np.eye(6), err)
        dq /= max(1., np.max(abs(dq)) / .105)
        self.last = np.clip(q + dq, self.limit[:, 0], self.limit[:, 1])

    def interpolate(self):
        # Ramp the target for the first 80% of each 40 ms physics interval.
        q0 = self.body.data.joint_pos[0].clone()
        q1 = q0.clone()
        q1[self.ids] = torch.as_tensor(self.last, dtype=q1.dtype, device=q1.device)
        lo, hi = self.robot.gripper_scale
        # The two prismatic joints travel 0..44 mm. Use preload only at full close.
        q1[self.fingers] = hi * self.grip if self.grip > 1e-6 else lo
        return torch.stack([q0.lerp(q1, min(1., (n + 1) / 8)) for n in range(STEPS)])


class Controller:
    """Apply teleop commands, step physics and capture synchronized views."""

    def __init__(self, env):
        self.env = env
        self.sim = env.sim.sim
        if abs(self.sim.get_physics_dt() - .004) > 1e-8:
            raise RuntimeError("ARX X5 teleop requires RoboDojo's 4 ms physics step")
        # Pace using the PhysX clock instead of Kit's render-loop limiter.
        self.sim.set_setting("/app/runLoops/main/rateLimitEnabled", False)
        self.arms = [Arm(env.robot_manager, i) for i in range(2)]
        self.notice = ""
        self.until = 0
        self.success = False
        print("TCP at reset:", [arm.state() for arm in self.arms])

    def stop_arms(self):
        for arm in self.arms:
            arm.stop()

    def step(self, cmd):
        if cmd:
            op = cmd["type"]
            self.until = 0
            if op == "stop":
                self.stop_arms()
            elif op == "home":
                for arm in self.arms:
                    arm.go_home()
            elif op == "down":
                self.arms[cmd["arm"]].point_down()
            elif op == "move":
                for arm in self.arms:
                    if arm.homing or arm.down:
                        arm.stop()
                self.arms[cmd["arm"]].move(cmd["axis"], cmd["delta"])
        for arm in self.arms:
            note = arm.solve()
            if note:
                self.notice, self.until = note, time.monotonic() + 1.8
        plans = [arm.interpolate() for arm in self.arms]
        # Fixed-base X5 has only implicit position drives. Send the same targets
        # directly to PhysX, and refresh IsaacLab's observations once per action.
        for index in range(STEPS):
            for arm, plan in zip(self.arms, plans):
                arm.body.root_physx_view.set_dof_position_targets(plan[index:index + 1], arm.body._ALL_INDICES)
            self.sim.step(render=False)
        self.env.sim.scene.update(dt=STEPS * self.env.dt)
        if not self.success:
            self.env.reward_manager.step([0])
            self.success = bool(self.env.reward_manager.get_reward(final_check=False)[0] > .999)

    def frame(self):
        obs = self.env.obs_manager
        obs.render_for_capture()
        # Keep camera buffers packed (RGBA). The encoder drops alpha off the
        # simulation thread. No dataset/robot observations are needed here.
        capture = obs.capture_manager.step(env_ids=[0])
        views = {name: capture[i]["rgb"][0]["data"]
                 for i, name in enumerate(obs.camera_manager.camera_names[0])}
        notice = self.notice if self.until > time.monotonic() else ""
        if any(a.homing for a in self.arms):
            notice = "双臂归位中"
        elif any(a.down for a in self.arms):
            notice = "正在将夹爪转向桌面"
        return dict(images=[views[k].copy() for k in CAMERAS],
                    arms=[a.state() for a in self.arms], success=self.success, notice=notice)
