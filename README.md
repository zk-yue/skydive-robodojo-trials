# Skydive RoboDojo Trials

This project tests **whether Skydive can complete RoboDojo simulation tasks**. Skydive uses a browser to view three camera feeds and control a pair of simulated ARX X5 arms. RoboDojo determines whether each task succeeds. This repository contains the browser console, simulation configuration, and recordings of the trials.

The console runs on macOS and connects to Isaac Sim on Linux over SSH. The launcher opens the standard **Match And Pick From Conveyor** task with a fixed initial layout so trials can be repeated.

## Demo

### Match And Pick From Conveyor

Skydive attempted to pick up the matching object from the conveyor. This trial did not meet RoboDojo's success criterion.

![Three camera views show a robot arm attempting to grasp a matching object on the conveyor](docs/demos/match-and-pick-from-conveyor.gif)

[Download the full conveyor trial (3:10, MP4)](https://github.com/zk-yue/skydive-robodojo-trials/releases/download/demo/match-and-pick-from-conveyor.mp4)

### Arrange Largest Number

Skydive placed the digits on the circular pads, and RoboDojo marked the task successful.

![The robot finishes arranging the digits and the console reports success](docs/demos/arrange-largest-number.gif)

[Download the full digit arrangement trial (3:52, MP4)](https://github.com/zk-yue/skydive-robodojo-trials/releases/download/demo/arrange-largest-number.mp4)

## Requirements

| Environment | Requirements |
| --- | --- |
| Linux simulation server | NVIDIA GPU, Isaac Sim 5.1, RoboDojo environment with Python 3.11, Git LFS, OpenSSH server, `flock`, and `openssl` |
| macOS console | Python 3.9 or later, OpenSSH, a browser, and an SSH key accepted by the server |
| Local testing | Python 3.9 or later and Node.js 22 or later. The timing tests run without a GPU. |

## Setup

### 1. Set up the Linux server

Clone the repository from your SSH login directory. Isaac Lab requires a checkout path without spaces.

```bash
git clone --recurse-submodules https://github.com/zk-yue/skydive-robodojo-trials.git
cd skydive-robodojo-trials
bash RoboDojo/scripts/install.sh --install
bash RoboDojo/scripts/init_assets.sh
```

The installer targets Ubuntu and Debian. If you already have a compatible RoboDojo environment, skip `install.sh` and keep the submodule and asset setup steps. The asset script downloads files from the [RoboDojo dataset](https://huggingface.co/datasets/RoboDojo-Benchmark/RoboDojo).

Activate the RoboDojo environment, install the console server's dependencies, and record the Python executable for SSH launches.

```bash
conda activate RoboDojo
python -m pip install -r server/requirements.txt
mkdir -p runtime
printf 'SKYDIVE_PYTHON=%q\n' "$(command -v python)" > runtime/server.env
```

The server stores `runtime/server.env` locally. On a multi-GPU server, set `CUDA_VISIBLE_DEVICES` in that file to select a GPU.

### 2. Set up the macOS console

```bash
git clone https://github.com/zk-yue/skydive-robodojo-trials.git
cd skydive-robodojo-trials
cp skydive.example.json skydive.local.json
```

Set these fields in `skydive.local.json`.

- `ssh_host` is an SSH alias that supports key-based login. Set the hostname, username, and port in your local OpenSSH configuration.
- `remote_dir` is the checkout path on the Linux server. Use an absolute path or one relative to the SSH login directory.

Connect once using the alias to verify the server's host key and confirm that key-based login works. Each machine keeps its connection settings and runtime state locally.

## Run a trial

1. From the repository root on your Mac, run `python3 mac.py start`.
2. Open the [local console](http://127.0.0.1:18671/) and wait for the status indicator to turn green and all three camera feeds to appear. A cold start of Isaac Sim can take a few minutes.
3. Click the blue **Start Round** button to start the conveyor. Note the first object, then wait for a matching object and pick it up. The standard task requires lifting the second matching object more than 10 cm above its initial position.
4. Click a movement control for one step, or hold it for repeated steps. Press `Esc` or click the red **Stop** button to cancel both arms' motion targets while holding the current gripper commands. Use **Reset Round** to return to the initial layout.

Run `python3 mac.py stop` to close the console, stop the remote simulation, and free the GPU. Add `--local-only` to close the Mac console without stopping the simulation. Browser tabs share the same round. Closing all tabs pauses the simulation while keeping the scene loaded on the GPU.

For camera views, coordinate conventions, timing, and troubleshooting, see the [operator guide in Chinese](docs/teleoperation.md).

## Repository layout

| Path | Purpose |
| --- | --- |
| [`mac.py`](mac.py) | Local web server, SSH tunnel, and HTTP and WebSocket relay |
| [`server/`](server/) | Simulation startup, control messages, inverse kinematics, and real-time stepping |
| [`web/`](web/) | Camera feeds, arm controls, and clock comparison |
| [`tests/`](tests/) | Python simulation pacing and browser clock tests |
| [`RoboDojo/`](RoboDojo/) | Simulation tasks, configuration, and third-party submodules |

## Development and contributions

Run the tests from the repository root.

```bash
python3 -m unittest discover -s tests
node --test tests/timing.test.mjs
```

Report bugs and suggest improvements in [Issues](https://github.com/zk-yue/skydive-robodojo-trials/issues). Include the task, environment, and steps to reproduce a bug. For pull requests, list the tests you ran.

## License and acknowledgments

The upstream code in `RoboDojo/` comes from [RoboDojo commit `09bd5f5`](https://github.com/RoboDojo-Benchmark/RoboDojo/tree/09bd5f5e762b949f5858ece31347ce62057b3a5e) and is covered by the [RoboDojo MIT license](RoboDojo/LICENSE). Isaac Lab, CuRobo, and XPolicyLab are pinned to the public revisions used in the original deployment. See each submodule for its license terms.
