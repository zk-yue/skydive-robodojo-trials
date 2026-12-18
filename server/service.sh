#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
rt=$root/runtime
umask 077
mkdir -p "$rt"
exec 9>"$rt/service.lock"
flock -x 9

is_running() {
    [[ -s "$rt/pid" ]] || return 1
    read -r pid < "$rt/pid"
    [[ "$pid" =~ ^[0-9]+$ ]] && [[ -r /proc/$pid/cmdline ]] && grep -aFq "$root/server/sim.py" "/proc/$pid/cmdline"
}

start_service() {
    if is_running; then
        echo "Running ($pid)"
        return
    fi
    if [[ ! -s "$rt/key" ]]; then
        openssl rand -hex 32 > "$rt/key"
    fi
    mkdir -p "$rt"/{tmp,run,cache,data,config,state,logs,crash}
    nohup bash "$root/server/run.sh" 9>&- >"$rt/output.log" 2>&1 </dev/null &
    local child_pid=$!
    echo "$child_pid" > "$rt/pid"
    echo "Starting ($child_pid)"
    for _ in {1..40}; do
        is_running && return
        sleep 0.1
    done
    tail -15 "$rt/output.log"
    return 1
}

stop_service() {
    if is_running; then
        kill -TERM "$pid"
        for _ in {1..100}; do
            is_running || break
            sleep .15
        done
        if is_running; then
            kill -KILL "$pid"
        fi
        echo "Stopped"
    fi
}

case "${1-}" in
start) start_service ;;
stop) stop_service ;;
status)
    if is_running; then
        echo "Running ($pid)"
    else
        echo "Stopped"
        exit 1
    fi
    ;;
*)
    echo "Usage: bash server/service.sh {start|stop|status}" >&2
    exit 2
    ;;
esac
