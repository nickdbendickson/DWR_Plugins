"""Download DEM (tool 2b) helpers: damsuite-core's screening/dem_download.py.

Screening 0.80.0 / DamSafety Core 1.26.0: the code lives once, in the damsuite-core copy that
DamSafety Core vendors (DamSafety_Core/damsuite_core, see DamSafety_Core/README.md). This file
makes core.dem_download that very module (sys.modules, like the three-line shims beside it) and
gives it what the QGIS-free copy leaves to its caller, so the tool behaves as before:

  * its sibling modules (dem_zunit, nd_counties, proj_offline, terrain, warp_opts, solve_gate) are
    the vendored science modules, the very objects core.<name> is (they are shims too);
  * the FTP opt-in reads QgsSettings (DamSafety_Screening/allow_ftp_fallback), as before;
  * the tile reader uses DamSafety Core's damsuite.zipsafe, the one module object (as before);
  * warnings go to the QGIS message log (tag "ND LiDAR"), else to Python logging, as before.

Edit damsuite-core, not this copy (tools/damsuite_core_files.py --check fails on a hand edit).
"""
import logging
import sys

from DamSafety_Core.damsuite_core.screening import dem_download as _m


def _qgis_setting(key, default):
    from qgis.core import QgsSettings
    return QgsSettings().value(key, default)


def _log_warning(message):
    try:
        from qgis.core import QgsMessageLog, Qgis
        QgsMessageLog.logMessage(str(message), "ND LiDAR", getattr(Qgis, 'MessageLevel', Qgis).Warning)
    except Exception:                                            # noqa - no QGIS (tests, CLI)
        logging.getLogger(__name__).warning("%s", message)


def _zipsafe():
    """DamSafety Core's damsuite.zipsafe (the one copy QGIS loads), else the vendored twin."""
    try:
        from ..damsuite import zipsafe
        return zipsafe
    except Exception:                            # tests import core/ on its own (no damsuite)
        return _core_zipsafe()


_core_zipsafe = _m._zipsafe
_m._zipsafe = _zipsafe
_m.set_settings_getter(_qgis_setting)
_m._log_warning = _log_warning
sys.modules[__name__] = _m
