#!/usr/bin/env bash
# Download the USGS 3DEP 1 m LiDAR tiles a data list needs (instead of copying them
# from the box). Each file is checked against the size recorded on the box.
#
#   bash get_lidar_tiles.sh                                   # tiles for Absaraka (DWR-2801)
#   bash get_lidar_tiles.sh data_files_nickreview.tsv         # tiles for all NickReview dams
#   bash get_lidar_tiles.sh --dry-run                         # list what would be downloaded
#                                                             # (each tile's size and the total)
#
# Files go to $DATA/DEM/lidar_1m_native/ (DATA defaults to ~/damit-dam-suite/NickReview_data).
# Safe to re-run: complete files are skipped and partial ones resume. The list is the
# 3-column data list (bytes, copy_to, source) that --list-data writes (README_MAC.md, 3);
# a list with no LiDAR tile rows is an error.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DRY=0; TSV="$HERE/absaraka/data_files_DWR-2801.tsv"
# the suite folder: ~/damit-dam-suite (before 2026-12-14 ~/dwr-dam-suite, still used while it is a
# real folder and the new one holds no damsafety_env.sh, i.e. the installer has not renamed it yet)
SUITE_HOME="$HOME/damit-dam-suite"
if [[ ! -f "$SUITE_HOME/damsafety_env.sh" && -d "$HOME/dwr-dam-suite" && ! -L "$HOME/dwr-dam-suite" ]]; then SUITE_HOME="$HOME/dwr-dam-suite"; fi
DATA="${DATA:-$SUITE_HOME/NickReview_data}"
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,13p' "$0"; exit 0 ;;
    *) TSV="$a" ;;
  esac
done
[[ -f "$TSV" ]] || { echo "ERROR: no data list $TSV" >&2; exit 1; }
HEAD="$(head -n 1 "$TSV")"
[[ "$HEAD" == bytes$'\t'copy_to* ]] || {
  echo "ERROR: $TSV is not a data list (header 'bytes<TAB>copy_to...<TAB>source'; got: $HEAD)" >&2; exit 1; }
BASE=https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects
gb() { awk -v b="$1" 'BEGIN { printf "%.2f GB", b / 1e9 }'; }   # decimal GB, as the data lists
n=0; bad=0; total=0; nget=0; getb=0
while IFS=$'\t' read -r bytes rel _; do
  [[ "$rel" == DEM/lidar_1m_native/USGS_1M_*.tif ]] || continue
  name="${rel##*/}"
  proj="${name#USGS_1M_*_x*y*_}"; proj="${proj%.tif}"   # e.g. ND_3DEPProcessing_D22
  dst="$DATA/$rel"; n=$((n + 1))
  if ! [[ "$bytes" =~ ^[0-9]+$ ]]; then
    echo "ERROR: $name has no size in $TSV (got '$bytes')" >&2; bad=$((bad + 1)); continue
  fi
  total=$((total + bytes))
  have=0; [[ -f "$dst" ]] && have=$(wc -c < "$dst" | tr -d ' ')
  if [[ "$have" == "$bytes" ]]; then echo "ok    $name"; continue; fi
  nget=$((nget + 1)); getb=$((getb + bytes))
  url="$BASE/$proj/TIFF/$name"
  if [[ $DRY -eq 1 ]]; then echo "get   $name  ($((bytes / 1000000)) MB)  $url"; continue; fi
  mkdir -p "$(dirname "$dst")"
  echo "get   $name  ($((bytes / 1000000)) MB)"
  curl -fL --retry 5 --retry-delay 10 -C - -o "$dst" "$url" || true
  have=$(wc -c < "$dst" 2>/dev/null | tr -d ' ' || echo 0)
  if [[ "$have" != "$bytes" ]]; then echo "ERROR: $name is $have bytes, expected $bytes" >&2; bad=$((bad + 1)); fi
done < <(tail -n +2 "$TSV")
if [[ $DRY -eq 1 ]]; then
  echo "$n LiDAR tiles ($(gb "$total")) in $TSV; $nget to download ($(gb "$getb")); $bad failed; dry run: nothing downloaded."
else
  echo "$n LiDAR tiles ($(gb "$total")) in $TSV; $bad failed."
fi
if [[ $n -eq 0 ]]; then
  echo "ERROR: no LiDAR tile rows (DEM/lidar_1m_native/USGS_1M_*.tif in column 2) in $TSV" >&2
  exit 1
fi
[[ $bad -eq 0 ]]
