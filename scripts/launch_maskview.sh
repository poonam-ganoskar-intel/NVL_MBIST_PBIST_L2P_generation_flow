#!/bin/bash
set -eu
umask 077

if [ "${1:-}" = "--help" ] || [ "$#" -ne 2 ]; then
    echo "Usage: bash launch_maskview.sh <layout-path> <new-session-directory>"
    if [ "${1:-}" = "--help" ]; then exit 0; fi
    exit 2
fi
if [ ! -d "$1" ]; then
    echo "Layout directory not found: $1" >&2
    exit 1
fi
export AVALON_SOURCE="${AVALON_SOURCE:-/p/hdk/cad/Synopsys_CadNav/latest_Avalon/Avalon.cshrc}"
if [ ! -r "$AVALON_SOURCE" ]; then
    echo "Avalon setup file is not readable: $AVALON_SOURCE" >&2
    exit 1
fi
case "$1" in
    /*) export MASKVIEW_LAYOUT="$1" ;;
    *) export MASKVIEW_LAYOUT="$(cd "$1" && pwd -L)" ;;
esac
mkdir -m 700 -- "$2"
run_dir="$(cd "$2" && pwd -P)"
display_number=$((1000 + RANDOM % 30000))
auth_file="$run_dir/.Xauthority"
ready_pipe="$run_dir/display_ready.pipe"
mask_pid=""
xvfb_pid=""

cleanup() {
    if [ -n "$mask_pid" ]; then kill "$mask_pid" 2>/dev/null || true; fi
    if [ -n "$xvfb_pid" ]; then kill "$xvfb_pid" 2>/dev/null || true; fi
    rm -f "$ready_pipe" "$auth_file"
}
trap cleanup EXIT
trap 'exit 143' TERM
trap 'exit 130' INT

rm -f "$run_dir/maskview.pid"
touch "$auth_file"
xauth -f "$auth_file" add ":$display_number" . "$(mcookie)"
mkfifo "$ready_pipe"
Xvfb ":$display_number" -screen 0 1280x1024x24 -nolisten tcp -auth "$auth_file" -displayfd 3 \
    3>"$ready_pipe" >"$run_dir/xvfb.log" 2>&1 &
xvfb_pid=$!
read -r active_display < "$ready_pipe"
export DISPLAY=":$active_display"
export XAUTHORITY="$auth_file"
export LM_PROJECT="${LM_PROJECT:-PQE_SID}"
hostname > "$run_dir/host.txt"
printf '%s\n' "$xvfb_pid" > "$run_dir/xvfb.pid"
/bin/csh -f -c 'source "$AVALON_SOURCE"; exec MaskView "$MASKVIEW_LAYOUT"' \
    >"$run_dir/maskview.log" 2>&1 &
launcher_pid=$!
wait "$launcher_pid" || true
mask_pid="$(awk '/MaskView_PID:/ {pid = $2} END {print pid}' "$run_dir/maskview.log")"
case "$mask_pid" in ''|*[!0-9]*) echo 'MaskView did not report a PID' >&2; exit 1 ;; esac
kill -0 "$mask_pid"
printf '%s\n' "$mask_pid" > "$run_dir/maskview.pid"
tail --pid="$mask_pid" -f /dev/null