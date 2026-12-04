#!/bin/bash
# Boann 9 acc9 GPU check on a Mac (Metal). Writes only inside this folder.
set -eu
KIT="$(cd "$(dirname "$0")" && pwd)"
cd "$KIT"
PY=""
for p in "$HOME"/miniforge3/envs/ndqgis/bin/python "$HOME"/miniconda3/envs/ndqgis/bin/python \
         "$HOME"/anaconda3/envs/ndqgis/bin/python "$HOME"/mambaforge/envs/ndqgis/bin/python \
         /opt/homebrew/Caskroom/miniforge/base/envs/ndqgis/bin/python \
         /opt/miniconda3/envs/ndqgis/bin/python; do
  if [ -x "$p" ]; then PY="$p"; break; fi
done
if [ -z "$PY" ]; then PY=python3; fi
"$PY" -c "import numpy" || { echo "Need a Python with numpy (the ndqgis env)."; exit 1; }
if [ ! -d repo ]; then
  git clone --quiet --depth 1 --single-branch --branch claude/boann9-acc-clean \
    https://github.com/nickdbendickson/DWR_Plugins.git repo
else
  git -C repo pull --quiet
fi
export DAMSAFETY_MF_CACHE="$KIT/.cache"
"$PY" kit.py "$KIT/repo" metal
