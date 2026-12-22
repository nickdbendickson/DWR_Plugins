"""Screening chain orchestration. No flood science and no QGIS.

The step functions are passed in. This module decides the order, whether a
finished step may be skipped, and whether the DEM opened. It does not compute
a depth. steps.default_steps() gives the built-in function of each of the
eight STEPS (screening/steps/, ports of the Screening tools at DWR_Plugins
7e7a1cc); each is fn(dam, work, reach).
"""

import hashlib
import json
import os

from damsuite_core import __version__ as CORE_VERSION

STEPS = (
    "prepare",
    "terrain",
    "storage",
    "breach_direction",
    "hydrograph",
    "triage",
    "flood",
    "classify",
)

MANIFEST = "chain-manifest.json"
# The manifest key that records which damsuite-core wrote it. Not a step name.
VERSION_KEY = "core_version"
# The manifest key under which each step's output files are listed (relative
# to the work folder) when the step ran. Not a step name.
OUTPUTS_KEY = "outputs"
# Each step's number in science/layout.STEP_OUTPUTS (the work-folder layout).
LAYOUT_STEP = {
    "prepare": "1",
    "terrain": "2",
    "storage": "3",
    "breach_direction": "4",
    "hydrograph": "5",
    "triage": "6",
    "flood": "7",
    "classify": "8",
}
# Keys of a step's result dict that name an output path (file or folder).
_RESULT_PATH_KEYS = ("out", "outp", "outl", "outdir", "curves", "imp")

# Fresh rg on DWR_Plugins 7e7a1cc0d270059fed43919092762d06028b4fb9
# (2026-12-15). DamSafety_Screening/core still has 52 Python files. `rg -i qgis`
# names 36 of them. The same four import the qgis package as on 105f509
# (2026-12-14):
#   more_layers.py   vector-layer open          ported here (OGR or a reader)
#   offline.py       project and layer open     ported here
#   runner.py        message log                ported here (Python logging;
#                                               the flood step calls it)
#   dem_download.py  settings and message log   ported here. QgsSettings is
#                    an injectable getter (default unset). Log lines go to
#                    Python logging. No QGIS import.
# workflow.py matches the word only (qgis_process, "this QGIS"). It does not
# import the package. The 2026-12-05 note that workflow had joined the four
# does not match this commit. The plugin copies of the ported files still
# import the package until the wrapper pull request.
QGIS_COUPLED = ()


class ChainError(Exception):
    """The chain did not start, or a step refused. No partial class is published."""


def _dem_stamp(path):
    """Size and mtime of the DEM file, so a DEM replaced at the same path reruns."""
    if not path:
        return None
    try:
        st = os.stat(path)
    except (OSError, TypeError, ValueError):
        return None
    return [st.st_size, st.st_mtime_ns]


def _digest(dam, max_extent_mi, step):
    # The whole dam record is hashed: height, storage, breach method, Manning n
    # or z-unit can each move a result, so a change to any key reruns.
    # The core version is hashed too: a newer core reruns every step rather
    # than reuse outputs an older core wrote.
    payload = {
        "core_version": CORE_VERSION,
        "dam": dam,
        "dem_stamp": _dem_stamp(dam.get("dem")),
        "max_extent_mi": max_extent_mi,
        "step": step,
    }
    raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _output_files(work, name, result):
    """The files a step left behind, relative to the work folder.

    Its layout outputs (STEP_OUTPUTS) and any path named by its result dict;
    a folder output lists the files directly inside it. Empty when nothing
    is found, e.g. for an injected step that writes elsewhere.
    """
    from damsuite_core.screening.science.layout import STEP_OUTPUTS

    paths = [os.path.join(work, rel) for rel in STEP_OUTPUTS.get(LAYOUT_STEP.get(name, ""), {}).values()]
    if isinstance(result, dict):
        for key in _RESULT_PATH_KEYS:
            value = result.get(key)
            if isinstance(value, str) and value:
                paths.append(value)
    files = []
    for path in paths:
        if os.path.isfile(path):
            files.append(path)
        elif os.path.isdir(path):
            for entry in sorted(os.listdir(path)):
                full = os.path.join(path, entry)
                if os.path.isfile(full):
                    files.append(full)
    out = []
    for full in files:
        try:
            rel = os.path.relpath(full, work)
        except ValueError:                  # another drive (Windows): keep it absolute
            rel = full
        if rel not in out:
            out.append(rel)
    return out


def _missing_outputs(work, recorded):
    """Recorded output files that no longer exist (none when nothing was recorded)."""
    if not isinstance(recorded, list):
        return []
    return [rel for rel in recorded if isinstance(rel, str) and not os.path.exists(os.path.join(work, rel))]


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def require_dem(path, opener):
    """Fail before any step when the DEM will not open.

    opener(path) -> True when the raster opens. There is no default: a file
    that exists is not an open DEM.
    """
    if opener is None:
        raise ChainError("no DEM opener was given")
    if not path or not opener(path):
        raise ChainError("DEM did not open: {}".format(path))


def retry_3dep(fetch, attempts=3):
    """Call fetch up to `attempts` times. Only OSError is retried.

    A bad request (ValueError) is not retried. The last OSError is raised.
    """
    if attempts < 1:
        raise ValueError("attempts must be at least 1")
    last = None
    for _ in range(attempts):
        try:
            return fetch()
        except OSError as exc:
            last = exc
    raise last


def run_chain(dam, work, max_extent_mi, steps, resume=True, dem_ok=None):
    """Run STEPS in order.

    max_extent_mi is required and must be > 0. It is passed to every step.
    resume skips a step only when its input digest still matches and the
    output files recorded for it are all still there. A changed reach, any
    changed key of the dam record, a DEM file replaced at the same path, or a
    deleted output (the "delete it to have it made again" case) reruns from
    that step on. Missing step functions are an error, not a skip.

    The manifest records the core version under VERSION_KEY, and a step
    result that is a dict gets the same "core_version" key, so a run shows
    which damsuite-core produced it.
    """
    try:
        reach = float(max_extent_mi)
    except (TypeError, ValueError):
        raise ChainError("max_extent_mi is required")
    if not reach > 0:
        raise ChainError("max_extent_mi must be greater than 0")
    if not isinstance(steps, dict):
        raise ChainError("steps must be a dict of functions")
    missing = [name for name in STEPS if name not in steps]
    if missing:
        raise ChainError("missing steps: {}".format(", ".join(missing)))
    if dem_ok is not None:
        require_dem(dam.get("dem"), dem_ok)
    os.makedirs(work, exist_ok=True)
    path = os.path.join(work, MANIFEST)
    done = _load(path) if resume else {}
    outputs = done.get(OUTPUTS_KEY)
    if not isinstance(outputs, dict):
        outputs = {}
    results = {}
    rerun = False
    for name in STEPS:
        digest = _digest(dam, reach, name)
        if not rerun and done.get(name) == digest and not _missing_outputs(work, outputs.get(name)):
            results[name] = {"skipped": True}
            continue
        rerun = True
        result = steps[name](dam, work, reach)
        if isinstance(result, dict):
            result.setdefault("core_version", CORE_VERSION)
        results[name] = result
        done[name] = digest
        outputs[name] = _output_files(work, name, result)
        done[OUTPUTS_KEY] = outputs
        done[VERSION_KEY] = CORE_VERSION
        _write(path, done)
    return results


def _write(path, done):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(done, fh, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
