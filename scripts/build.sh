#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/resolve-blood.sh
source "$root/scripts/resolve-blood.sh"
pulse_resolve_blood
export PATH="/usr/local/bin:${PATH}"
cd "$root"
blood pkg lock
blood check
PULSE_PORTAINER_PASSWORD_FILE=/tmp/pulse-test-portainer-admin-password blood test --all-reaching
blood build pulse.main -o ./pulse
(
  cd ui
  blood pkg lock
  blood check
  blood build pulse.ui --emit cdylib --target wasm32-unknown-unknown -o pulse-ui.wasm
)
cp ui/pulse-ui.wasm web/surface.wasm
echo "built ./pulse and web/surface.wasm"
