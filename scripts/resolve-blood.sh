# Resolve a Blood binary >= 0.0.25 before any blood command runs.
# Order: $BLOOD_BIN, then PATH blood if current, then the newest
# ~/.blood/toolchains/v*/bin/blood (and v*/blood) that is current.
# ~/.blood/bin is never prepended: it can be an older symlink.

pulse_blood_version() {
  local bin="$1"
  "$bin" --version 2>/dev/null | awk '{print $2}'
}

pulse_blood_version_ok() {
  local ver="$1"
  [[ "$ver" =~ ^[0-9]+\.[0-9]+\.[0-9]+ ]] || return 1
  local IFS=.
  local -a have need
  read -r -a have <<< "$ver"
  read -r -a need <<< "0.0.25"
  local i
  for i in 0 1 2; do
    if (( have[i] > need[i] )); then return 0; fi
    if (( have[i] < need[i] )); then return 1; fi
  done
  return 0
}

pulse_blood_usable() {
  local bin="$1"
  [[ -n "$bin" && -x "$bin" ]] || return 1
  pulse_blood_version_ok "$(pulse_blood_version "$bin")"
}

pulse_fail_blood() {
  local detail="$1"
  echo "error: Pulse requires Blood 0.0.25 or newer before any blood command." >&2
  echo "$detail" >&2
  echo "Set BLOOD_BIN to a 0.0.25+ binary, put blood 0.0.25+ on PATH, or install ~/.blood/toolchains/v0.0.25." >&2
  exit 1
}

pulse_newest_toolchain_blood() {
  local root="${HOME}/.blood/toolchains"
  local dir=""
  local ver=""
  local bin=""
  local -a rows=()
  [[ -d "$root" ]] || return 1
  shopt -s nullglob
  for dir in "$root"/v*; do
    [[ -d "$dir" ]] || continue
    ver="${dir##*/}"
    ver="${ver#v}"
    for bin in "$dir/bin/blood" "$dir/blood"; do
      if [[ -x "$bin" ]]; then
        rows+=("$ver"$'\t'"$bin")
      fi
    done
  done
  shopt -u nullglob
  [[ ${#rows[@]} -gt 0 ]] || return 1
  while IFS=$'\t' read -r ver bin; do
    if pulse_blood_usable "$bin"; then
      printf '%s\n' "$bin"
      return 0
    fi
  done < <(printf '%s\n' "${rows[@]}" | sort -t $'\t' -k1,1Vr)
  return 1
}

pulse_resolve_blood() {
  local chosen=""
  local path_blood=""
  local path_ver=""
  if [[ -n "${BLOOD_BIN:-}" ]]; then
    if [[ ! -x "$BLOOD_BIN" ]]; then
      pulse_fail_blood "BLOOD_BIN is set but is not an executable file: $BLOOD_BIN"
    fi
    if ! pulse_blood_usable "$BLOOD_BIN"; then
      pulse_fail_blood "BLOOD_BIN is older than 0.0.25: $BLOOD_BIN reports $(pulse_blood_version "$BLOOD_BIN")"
    fi
    chosen="$BLOOD_BIN"
  else
    if path_blood="$(command -v blood 2>/dev/null)"; then
      path_ver="$(pulse_blood_version "$path_blood")"
      if pulse_blood_usable "$path_blood"; then
        chosen="$path_blood"
      fi
    fi
    if [[ -z "$chosen" ]]; then
      chosen="$(pulse_newest_toolchain_blood || true)"
    fi
  fi
  if [[ -z "$chosen" ]]; then
    local seen="no usable Blood binary found"
    if [[ -n "$path_blood" ]]; then
      seen="PATH blood is $path_blood (${path_ver:-unknown version})"
    fi
    pulse_fail_blood "$seen. Looked at BLOOD_BIN, PATH, and \$HOME/.blood/toolchains."
  fi
  export BLOOD_BIN="$chosen"
  export PATH="$(cd "$(dirname "$chosen")" && pwd):${PATH}"
}
