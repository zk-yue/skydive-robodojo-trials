"""Single standard RoboDojo evaluation layout, driven by the Mac rather than a policy."""
import argparse
import os
import sys
import traceback
from pathlib import Path

ROBODOJO_ROOT = Path(__file__).resolve().parents[1] / "RoboDojo"
TASK = "match_and_pick_from_conveyor"
SEED = 0
LAYOUT = 0


class ManualClient:
    """Provide the reset hook expected by RoboDojo without a policy server."""

    def __init__(self, **kwargs):
        pass

    def call(self, func_name):
        assert func_name == "reset"


def setup():
    from isaaclab.app import AppLauncher
    from env.camera_manager.capture.render_sync import add_zero_delay_kit_args

    parser = argparse.ArgumentParser()
    AppLauncher.add_app_launcher_args(parser)
    args = parser.parse_args()
    add_zero_delay_kit_args(args)
    launcher = AppLauncher(args)

    from omegaconf import OmegaConf
    from src.eval_client import eval_env
    from utils.pipeline_utils import process_config, process_randomization
    from utils.load_file import load_yaml

    eval_config = load_yaml("env_cfg/arx_x5.yml")
    eval_config.update(
        task_name=TASK, num_envs=1, device_id=0, eval_batch=False, seed=SEED,
        policy_name="Skydive", additional_info="teleop", physx_monitor_enabled=False,
    )
    sections = {
        section: load_yaml(f"env_cfg/{section}/{name}.yml")
        for section, name in eval_config["config"].items()
    }
    cfg = OmegaConf.create({
        **sections,
        "eval_cfg": eval_config,
        "deploy_cfg": {"port": 18672},
        "task_env": load_yaml(f"task/RoboDojo/config/{TASK}.yml"),
    })
    cfg.sim.scene.num_envs = 1
    cfg, _ = process_config(process_randomization(cfg), task_name=TASK)
    cfg.camera.default_frequency = eval_config["observation"]["collect_freq"]
    cfg.sim.seed = [SEED]
    cfg.sim.use_fabric = True  # sync rendered transforms on capture, not via USD on every substep
    for arm in cfg.robot.robots:
        arm.need_planner = False  # local pose IK, no cuRobo planner or model server
    eval_env.WsModelClient = ManualClient
    env = eval_env.create_eval_env(cfg, launcher.app)
    for name in ("isaaclab", "env.robot_manager.robot_manager", "src.eval_client.eval_env",
                 "curobo", "client_server.ws.model_client", f"task.RoboDojo.tasks.{TASK}"):
        module = Path(sys.modules[name].__file__).resolve()
        print(name, module)
        if not module.is_relative_to(ROBODOJO_ROOT):
            raise RuntimeError(f"Expected {name} from the RoboDojo checkout, got {module}")
    return launcher, env


def restart_layout(env):
    """Reset this fixed layout in-place, even while an object is being held."""
    rm = env.robot_manager
    for key in rm.robot_key:
        key.write_joint_state_to_sim(key.data.default_joint_pos.clone(), key.data.default_joint_vel.clone())
    rm.reset()
    env.success = [True]
    env.end_flag = [False]
    env.reward_manager.reset()
    env.obs_manager.reset()
    # Use the original spawn transforms and clear the rigid bodies' velocities.
    for group in (env.scene_manager._geometry_objects[0], env.scene_manager._rigid_and_dynamic_objects[0]):
        for obj in group.values():
            obj.apply_saved_pose()
    # Match setup_scene's placement, stability and settling steps. The belt
    # travels during all three phases, even before the first control action.
    for _ in range(20 + 300 + 200):
        env.sim_step(render=False)
    rm.set_origin_endpose()
    rm.set_robot_init_state()
    env.reward_manager.init_state()
    env.run_reward()
    for _ in range(3):
        env.obs_manager.render_for_capture()


def load_initial_layout(env):
    env.reset(seed=[LAYOUT])
    env.run_reward()
    env.obs_manager.render_for_capture()
    data = env.obs_manager.get_obs([0])[0]
    print("Ready", TASK, LAYOUT, {k: v["color"].shape for k, v in data["vision"].items()}, data["state"])


def main():
    start_args = sys.orig_argv[1:]
    launcher, env = setup()
    load_initial_layout(env)
    from teleop import run

    run(env, launcher.app, restart_layout, start_args, TASK)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)
