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

Edit damsuite-core, not this copy (tools/damsuite_core_files.py --check fails on a hand edit).
"""
import contextlib
import sys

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


_alias.register(_m.__name__.rsplit(".", 1)[0] + ".metalflood", "DamSafety_Core.boann.hydro")
_m._log_suppressed.logger = _log_suppressed
_m.keep_awake = _keep_awake
sys.modules[__name__] = _m
