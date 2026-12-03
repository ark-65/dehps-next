#!/usr/bin/env bash
# Run a self-contained Node report module with dependencies outside owned artifacts.
# Relative data and output paths are resolved in the caller's working directory.
set -euo pipefail
entry="$(realpath -e -- "${1:?expected a standalone .mjs report}")"
modules="$(realpath -e -- "${2:?expected the Node dependencies directory}")"
[[ -f "$entry" && "$entry" == *.mjs && -d "$modules" ]]
root=/home/ark/dehps-next
scratch="$(mktemp -d -- "$root/runtime/staging/node-report.XXXXXXXX")"
trap 'rm -f -- "$scratch/report.mjs" "$scratch/node_modules"; rmdir -- "$scratch"' EXIT
cp -- "$entry" "$scratch/report.mjs"
ln -s -- "$modules" "$scratch/node_modules"
node "$scratch/report.mjs"
