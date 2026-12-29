#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
# shellcheck source=scripts/resolve-blood.sh
source "$root/scripts/resolve-blood.sh"
pulse_resolve_blood
export PATH="/usr/local/bin:${PATH}"
cd "$root"
if [[ ! -x ./pulse || ! -f ./web/surface.wasm ]]; then
  ./scripts/build.sh
fi
python3 -u "$root/scripts/qa/run.py"
