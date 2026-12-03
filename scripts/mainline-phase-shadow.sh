#!/usr/bin/env bash
set -euo pipefail
mode=${1:?freeze, replay or forward required}
shift
root=/home/ark/dehps-next
out="$root/runtime/operations/mainline-phase-shadow-v3"
module=dehps_next.phase_shadow
extra=()
case "$mode" in
    freeze|replay|forward) ;;
    transfer-prepare|transfer-freeze|transfer-compare|transfer-forward|transfer-diagnose|transfer-read-settled)
        module=dehps_next.phase_grounded
        extra=(-v "$out:/prior:ro" -v "$root/runtime/operations/mainline-phase-feedback-v4:/previous:ro")
        out="$root/runtime/operations/mainline-phase-feedback-v6" ;;
    ground-read-forward|ground-read-replay|ground-calibrated-forward|ground-calibrate|ground-freeze|ground-prepare|ground-diagnose|ground-compare|ground-forward)
        module=dehps_next.phase_grounded
        mode="${mode#ground-}"
        extra=(-v "$out:/prior:ro")
        out="$root/runtime/operations/mainline-phase-feedback-v4" ;;
    verify-replay|verify-forward) module=dehps_next.phase_feedback_check; mode="${mode#verify-}" ;;
    *) exit 2 ;;
esac
source_root="$(cd "$(dirname "$0")/.." && pwd)"
umask 077
mkdir -p "$out"
image="$(docker inspect -f '{{.Image}}' dehps-next-p0p1-worker-1)"
exec docker run --rm --init --pull never --network dehps-next-p0p1 \
    --user "$(id -u):$(id -g)" --cpuset-cpus 0-19 --cpus 1 --memory 2g \
    --cgroup-parent dehpsnext-training.slice --cpu-shares 128 --pids-limit 64 \
    --read-only --tmpfs /tmp:size=64m --cap-drop ALL --security-opt no-new-privileges \
    --env-file <(sed -n '/^DEHPS_NEXT_DATABASE_URL=/p' "$root/.env") \
    -e DEHPS_NEXT_RUNTIME=/app/runtime/application -e DEHPS_NEXT_ORIGIN_PROCESSES=12 \
    -e DEHPS_NEXT_RESEARCH_URL=http://next-qwen17-cpu:11434 -e DEHPS_NEXT_INFERENCE_THREADS=4 \
    -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 -e MKL_NUM_THREADS=1 \
    -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUNBUFFERED=1 -e PYTHONPATH=/phase-src \
    -v "$source_root/src:/phase-src:ro" -v "$root/runtime/application:/app/runtime/application:ro" \
    -v "$root/runtime/host:/app/runtime/host:ro" -v "$out:/study:rw" \
    "${extra[@]}" --entrypoint python "$image" -m "$module" "$mode" --out /study "$@"
