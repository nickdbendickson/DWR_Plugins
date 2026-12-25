"""Per-dam simulation driver and parallel batch runner: damsuite-core's screening/runner.py.

Screening 0.80.0 / DamSafety Core 1.27.0: the code lives once, in the damsuite-core copy that
DamSafety Core vendors (DamSafety_Core/damsuite_core, see DamSafety_Core/README.md). This file
makes core.runner that very module (sys.modules, like the three-line shims beside it) and plugs
in the three things the QGIS-free copy leaves to its caller, so the tools behave as before:

  * a suppressed error goes to the QGIS message log (tag "DamSafety", Warning), else to Python
    logging - the message log the plugin's own runner.py wrote to;
  * LISFLOOD-FP and Boann runs hold the display lock (damsuite.keepawake.keep_awake);
  * engine "gpu" finds Boann: the copy's lazy sibling import of metalflood resolves to
    DamSafety_Core.boann.hydro, the package core/metalflood here is.

It also wraps run_gpu to keep the device each Boann run used (take_boann_devices): the copy's
run_gpu returns nothing, and its lisflood.log goes with the run folder. When a later damsuite-core
returns Boann's stats from run_gpu, the device is read from them, and this wrapper can go.

Edit damsuite-core, not this copy (tools/damsuite_core_files.py --check fails on a hand edit).
"""
import contextlib
import functools
import os
import re
import sys
import threading

from DamSafety_Core import alias as _alias
from DamSafety_Core.damsuite_core.screening import runner as _m


def _log_suppressed(message):
    """QGIS message log, else Python logging (the plugin's runner.py before 0.80.0)."""
    try:
        from qgis.core import QgsMessageLog, Qgis
        QgsMessageLog.logMessage(str(message), "DamSafety", getattr(Qgis, 'MessageLevel', Qgis).Warning)
    except Exception:                                            # noqa - no QGIS (tests, CLI)
        import logging
        logging.getLogger(__name__).warning("%s", message)


def _keep_awake(label, log=None):
    try:
        from ..damsuite.keepawake import keep_awake
    except ImportError:                          # tests import core/ on its own (no damsuite)
        return contextlib.nullcontext()
    return keep_awake(label, log=log)


_boann_runs = threading.local()                  # a batch runs its dams in threads: a list per thread
_ON_DEVICE = re.compile(r" on (.+): \d+ x \d+ cells of ")


def _logged_device(log_path):
    """The device of the engine's own run line ("<name> <version> on <device>: 60 x 40 cells of ..."),
    or None. The last one counts: when the GPU cannot take the grid, Boann starts again on the CPU and
    writes the line again. The lines before it ("OpenCL GPU: ...") name a device that may not be used."""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            found = [m.group(1) for m in map(_ON_DEVICE.search, f) if m]
    except OSError:
        return None
    return found[-1] if found else None


_run_gpu = getattr(_m.run_gpu, "__wrapped__", _m.run_gpu)      # the copy's own, also when this file is run again


@functools.wraps(_run_gpu)
def _run_gpu_noting_device(par, cwd, *args, **kwargs):
    out = _run_gpu(par, cwd, *args, **kwargs)
    device = out.get("device") if isinstance(out, dict) else None
    _boann_runs.devices = getattr(_boann_runs, "devices", []) + [
        device or _logged_device(os.path.join(cwd, "lisflood.log"))]
    return out


def take_boann_devices():
    """The devices of the Boann runs this thread finished since the last call (each named once, in the
    order used), then forget them. Call it before and after simulate() to get one dam's."""
    devices, _boann_runs.devices = getattr(_boann_runs, "devices", []), []
    return list(dict.fromkeys(d for d in devices if d))


_alias.register(_m.__name__.rsplit(".", 1)[0] + ".metalflood", "DamSafety_Core.boann.hydro")
_m._log_suppressed.logger = _log_suppressed
_m.keep_awake = _keep_awake
_m.run_gpu = _run_gpu_noting_device
_m.take_boann_devices = take_boann_devices
sys.modules[__name__] = _m
