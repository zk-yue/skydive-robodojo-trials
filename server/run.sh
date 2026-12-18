#!/usr/bin/env bash
set -euo pipefail
ulimit -c 0
cd "$(dirname "$0")/.."
root=$PWD
rt=$root/runtime
if [[ -f "$rt/server.env" ]]; then
    source "$rt/server.env"
fi
python_bin=${SKYDIVE_PYTHON:-python3}
pool=${SKYDIVE_ISAAC_POOL:-}
if [[ "$root" =~ [[:space:]] || "$pool" =~ [[:space:]] ]]; then
    echo "Isaac Lab requires the server checkout and optional cache pool paths to contain no whitespace." >&2
    exit 1
fi

if ! command -v -- "$python_bin" >/dev/null; then
    echo "Set SKYDIVE_PYTHON in runtime/server.env to the RoboDojo Python executable." >&2
    exit 1
fi
required_dirs=(
    Assets/Eval_Layout
    XPolicyLab/client_server
    third_party/IsaacLab/source
    third_party/curobo
)
for required in "${required_dirs[@]}"; do
    if [[ ! -d "$root/RoboDojo/$required" ]]; then
        echo "Missing RoboDojo/$required. See README.md for server setup." >&2
        exit 1
    fi
done
export SKY_RUNTIME=$rt
export TMPDIR=$rt/tmp XDG_RUNTIME_DIR=$rt/run XDG_DATA_HOME=$rt/data XDG_CONFIG_HOME=$rt/config XDG_STATE_HOME=$rt/state
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1 OMNI_KIT_ACCEPT_EULA=YES
export CUDA_VISIBLE_DEVICES=${CUDA_VISIBLE_DEVICES:-0} OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=2
export XDG_CACHE_HOME=$rt/cache
compiled=$rt/cache/compiled
if [[ -n "$pool" ]]; then
    compiled=$pool/collection/shared/cache
fi
export CUDA_CACHE_PATH=$compiled/cuda OPTIX_CACHE_PATH=$compiled/optix __GL_SHADER_DISK_CACHE_PATH=$compiled/gl
export TORCH_HOME=$compiled/torch TORCH_EXTENSIONS_DIR=$compiled/extensions WARP_CACHE_PATH=$compiled/warp TRITON_CACHE_DIR=$compiled/triton NUMBA_CACHE_DIR=$compiled/numba
export MPLCONFIGDIR=$rt/config/matplotlib ROBODOJO_PHYSX_MIRROR_DIR=$rt/tmp
export ROBODOJO_RUN_ID=teleop_$(date -u +%Y%m%d_%H%M%S)
cd "$root/RoboDojo"
export PYTHONPATH="$root/server:$PWD:$PWD/XPolicyLab:$PWD/third_party/curobo"
for pkg in "$PWD"/third_party/IsaacLab/source/*; do
    if [[ -d "$pkg" ]]; then
        PYTHONPATH="$PYTHONPATH:$pkg"
    fi
done
# The standard USD already has a PhysX surface velocity. Enabling the optional
# conveyor graph in this headless loop overrides that speed on first render.
kit_args=(
    --/persistent/physics/numThreads=2
    --/plugins/carb.tasking.plugin/threadCount=12
    --enable isaacsim.replicator.behavior
    --enable isaacsim.sensors.camera
    "--/log/file=$rt/logs/kit.log"
    --/app/settings/persistent=false
    --/app/settings/loadUserConfig=false
    --/app/settings/saveUserConfig=false
    "--/app/userConfigPath=$rt/config/user.config.json"
    "--/crashreporter/dumpDir=$rt/crash"
    "--/app/tokens/cache=$rt/cache/ov"
    "--/app/tokens/data=$rt/data/ov"
    "--/app/tokens/logs=$rt/logs"
    "--/app/tokens/omni_cache=$rt/cache/kit"
    "--/app/tokens/omni_logs=$rt/logs"
    "--/app/tokens/omni_global_logs=$rt/logs"
    "--/app/tokens/omni_global_config=$rt/config/omniverse"
    --/UJITSO/datastore/allowGRPCDataStore=false
    --/UJITSO/datastore/allowLocalDataStore=false
    --/UJITSO/datastore/allowHubDataStore=false
)
if [[ -n "$pool" ]]; then
    export PYTHONPATH="$PYTHONPATH:$pool/shared/python/native-site-packages"
    kit_args+=(--ext-folder "$pool/shared/extensions/isaacsim-5.1" --/app/extensions/registryEnabled=false)
fi
kit_args+=(--/renderer/multiGpu/enabled=false --/renderer/activeGpu=0 --/physics/cudaDevice=0)
# Isaac Lab accepts Kit options as a single space-delimited string.
exec "$python_bin" -B -u "$root/server/sim.py" --headless --enable_cameras --kit_args "${kit_args[*]}"
