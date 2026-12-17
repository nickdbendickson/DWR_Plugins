#!/usr/bin/env bash
# Install the DamSafety plugins from a checkout into the Linux QGIS profile.
#
#   bash tools/linux/install_dwr_suite.sh            # link plugins and enable them
#   bash tools/linux/install_dwr_suite.sh --check    # report what is installed
#
# The links point at this checkout, so a later git pull is what QGIS loads.
# QGIS reads new plugins only after a restart. Developers can instead set
# QGIS_PLUGINPATH to the repository root (this script prints that line).
#
# fonts-open-sans is installed when apt can do it. QGIS shows a yellow
# "Open Sans font installation failed" bar without that package.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
MODE="${1:-install}"
PROFILE="${QGIS_PROFILE_DIR:-$HOME/.local/share/QGIS/QGIS3/profiles/default}"
DEST="$PROFILE/python/plugins"
INI="$PROFILE/QGIS/QGIS3.ini"
PLUGINS=(
  DamSafety_Core
  DamSafety_Setup
  DamSafety_Data
  DamSafety_Runner
  DamSafety_Hazard
  DamSafety_Screening
)

say() { printf '%s\n' "$*"; }

plugin_version() {
  sed -n 's/^version=//p' "$1/metadata.txt" 2>/dev/null | tr -d '\r' || true
}

if [ "$MODE" = "--check" ]; then
  say "repository: $ROOT"
  if command -v qgis >/dev/null 2>&1; then
    say "qgis: $(qgis --version 2>/dev/null | head -1)"
  else
    say "qgis: MISSING (install QGIS 3.28 or later)"
  fi
  if command -v g++ >/dev/null 2>&1; then
    say "g++: $(g++ --version | head -1)  (Boann compiles its CPU library with this)"
  else
    say "g++: MISSING (sudo apt install g++)"
  fi
  # grep -i, not -qi: -q leaves at the first match, fc-list then writes to a closed pipe,
  # and pipefail makes that SIGPIPE the pipeline's status - an installed font read as missing.
  if fc-list 2>/dev/null | grep -i "open sans" >/dev/null; then
    say "Open Sans: installed"
  else
    say "Open Sans: MISSING (sudo apt install fonts-open-sans)"
  fi
  say "profile: $PROFILE"
  for p in "${PLUGINS[@]}"; do
    if [ -e "$DEST/$p/metadata.txt" ]; then
      say "  $p: linked $(plugin_version "$DEST/$p")"
    else
      say "  $p: missing"
    fi
  done
  if pgrep -x qgis.bin >/dev/null 2>&1 || pgrep -x qgis >/dev/null 2>&1; then
    say "QGIS is running. Restart it after installing plugins."
  fi
  say "QGIS_PLUGINPATH=$ROOT"
  exit 0
fi

if [ "$MODE" != "install" ] && [ "$MODE" != "--install" ]; then
  say "usage: $0 [--check]"
  exit 2
fi

mkdir -p "$DEST" "$(dirname "$INI")"
for p in "${PLUGINS[@]}"; do
  if [ ! -f "$ROOT/$p/metadata.txt" ]; then
    say "missing plugin folder: $ROOT/$p"
    exit 1
  fi
  target="$DEST/$p"
  # ln -sfn follows an existing directory and puts the link inside it.
  # A zip install is a real directory; move it aside, then link the checkout.
  # An old link (even a broken one) or a stray file is removed; ln -s would
  # otherwise stop the whole script with "File exists".
  if [ -L "$target" ] || { [ -e "$target" ] && [ ! -d "$target" ]; }; then
    rm -f "$target"
  elif [ -d "$target" ]; then
    bk="$PROFILE/python/plugins_replaced/$(date +%Y%m%d_%H%M%S)"
    mkdir -p "$bk"
    mv "$target" "$bk/$p"
    say "  moved the installed $p to $bk/$p"
  fi
  ln -s "$ROOT/$p" "$target"
  say "  $p -> $ROOT/$p"
done

python3 - "$INI" "${PLUGINS[@]}" <<'PY'
import os, sys
ini, plugins = sys.argv[1], sys.argv[2:]
text = open(ini, encoding="utf-8").read() if os.path.isfile(ini) else ""
if "[PythonPlugins]\n" not in text and "[PythonPlugins]\r\n" not in text:
    text = text.rstrip() + "\n\n[PythonPlugins]\n"
lines = text.splitlines(keepends=True)
out, in_sec, seen = [], False, set()
for line in lines:
    if line.startswith("[") and in_sec:
        for name in plugins:
            if name not in seen:
                out.append(name + "=true\n")
        in_sec = False
    if line.strip() == "[PythonPlugins]":
        in_sec = True
    if in_sec and "=" in line and not line.startswith("["):
        name = line.split("=", 1)[0].strip()
        if name in plugins:
            out.append(name + "=true\n")
            seen.add(name)
            continue
    out.append(line if line.endswith("\n") else line + "\n")
if in_sec:
    for name in plugins:
        if name not in seen:
            out.append(name + "=true\n")
open(ini, "w", encoding="utf-8").writelines(out)
print("enabled in", ini)
PY

# grep -i, not -qi: see the check mode above - -q makes fc-list die of SIGPIPE under pipefail.
if ! fc-list 2>/dev/null | grep -i "open sans" >/dev/null; then
  if command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    sudo apt-get update -qq || say "could not update the apt lists"
    sudo apt-get install -y --no-install-recommends fonts-open-sans || say "could not install fonts-open-sans"
  else
    say "Open Sans is not installed. Run: sudo apt install fonts-open-sans"
  fi
fi

say "Restart QGIS if it is open. The new plugins load on the next start."
say "For a checkout without copying plugins: export QGIS_PLUGINPATH=$ROOT"
say "Dam list only: python3 -m DamSafety_Data.pack_build --out ~/DamSafety/pack --only DWR_dams,DWR_dam_lines"
