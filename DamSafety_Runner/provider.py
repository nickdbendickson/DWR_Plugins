"""Processing provider "ND Dam Breach Runner" (id ndbreach)."""
import os

from qgis.core import QgsProcessingProvider
from qgis.PyQt.QtGui import QIcon

from .algorithms import (ALGORITHMS as ORIGINAL_ALGORITHMS, PROVIDER_ID, SET_ALLOW_UNPATCHED,
                         SET_ANUGA, SET_BUILTIN, SET_LISFLOOD, SET_THREADS, SET_CREST_DEM,
                         SET_SOLVER)
from .core import nd_data
from . import popup_logic as pl
from . import suite_settings_tools as ST


def _tool_name(cls):
    try:
        return cls().name()
    except Exception:                                            # noqa
        return ""


# 3.16.12 (usability plan change 3): tools nobody runs by hand from the toolbox - the self-test,
# the analytic verification suite and the hand-off to DamSafety Hazard (the window's Results
# button opens it) - carry FlagHideFromToolbox. Still runnable from scripts, models,
# qgis_process and the window; only the toolbox list shrinks.
HIDDEN_FROM_TOOLBOX = frozenset(("selftest", "verification", "classify"))

# 3.5: every tool takes its parameter defaults from the suite settings file (suite_settings_tools)
ALGORITHMS = tuple(ST.settings_aware(c, pl.PLUGIN_KEY, pl.settings_group,
                                     hidden=_tool_name(c) in HIDDEN_FROM_TOOLBOX)
                   for c in ORIGINAL_ALGORITHMS)

ICON = os.path.join(os.path.dirname(__file__), "icon.svg")


class Provider(QgsProcessingProvider):
    def id(self):
        return PROVIDER_ID

    def name(self):
        return "DamSafety Runner"

    def longName(self):
        return "DamSafety Runner (LISFLOOD-FP / ANUGA)"

    def icon(self):
        return QIcon(ICON) if os.path.exists(ICON) else QgsProcessingProvider.icon(self)

    def load(self):
        try:
            from processing.core.ProcessingConfig import ProcessingConfig, Setting
            ProcessingConfig.settingIcons[self.name()] = self.icon()
            # first-run defaults from the usual install places (no subprocesses at startup)
            lf = (nd_data.lisflood_candidates() or [""])[0]
            an = (nd_data.anuga_python_candidates() or [""])[0]
            ProcessingConfig.addSetting(Setting(
                self.name(), SET_LISFLOOD, "LISFLOOD-FP executable (built with the "
                "arrival-depth patch)", lf, valuetype=Setting.FILE))
            ProcessingConfig.addSetting(Setting(
                self.name(), SET_ANUGA, "Python interpreter of the ANUGA conda environment "
                "(e.g. ~/miniforge3/envs/anuga/bin/python)", an, valuetype=Setting.FILE))
            ProcessingConfig.addSetting(Setting(
                self.name(), SET_THREADS, "Threads for the models (0 = automatic: LISFLOOD-FP "
                "uses all cores; ANUGA uses NDBREACH_ANUGA_THREADS, else Apple performance cores, else CPUs - 2, at most 4)", 0,
                valuetype=Setting.INT))
            ProcessingConfig.addSetting(Setting(
                self.name(), SET_BUILTIN, "Use the built-in screening engine when no "
                "LISFLOOD-FP is set (a numpy local-inertial approximation, NOT LISFLOOD-FP; "
                "off by default so a run errors rather than silently using the approximation)",
                False, valuetype=Setting.BOOL))
            ProcessingConfig.addSetting(Setting(
                self.name(), SET_ALLOW_UNPATCHED, "Accept a LISFLOOD-FP build without the "
                "arrival-depth patch (arrival times then mark the first wetting, ~1 mm, NOT the "
                "arrival depth, so warning times are unreliable; off by default)",
                False, valuetype=Setting.BOOL))
            # 3.16.0: the default LISFLOOD-FP solver (ACC, FV2 or MWDG2; empty = ACC)
            ProcessingConfig.addSetting(Setting(
                self.name(), SET_SOLVER, "Default LISFLOOD-FP solver: ACC, FV2 or MWDG2 "
                "(empty = ACC; the NDBREACH_LISFLOOD_SOLVER environment variable wins)", ""))
            # 3.15.0
            ProcessingConfig.addSetting(Setting(
                self.name(), SET_CREST_DEM, "Crest burn: 1 m DEM or VRT (e.g. the statewide ND "
                "1 m VRT; empty = the run's DEM if 2 m or finer, else the suite data folder's "
                "DEM (USGS 3DEP 1 m for the road cells it does not cover), else USGS 3DEP 1 m)",
                "", valuetype=Setting.FILE))
            ProcessingConfig.readSettings()
        except Exception:   # settings are optional; parameters can carry the paths
            pass
        self.refreshAlgorithms()
        return True

    def unload(self):
        try:
            from processing.core.ProcessingConfig import ProcessingConfig
            for k in (SET_LISFLOOD, SET_ANUGA, SET_THREADS, SET_BUILTIN, SET_ALLOW_UNPATCHED,
                      SET_CREST_DEM, SET_SOLVER):
                ProcessingConfig.removeSetting(k)
        except Exception:
            pass

    def loadAlgorithms(self):
        from .damsuite.help_link import add_guided
        for cls in ALGORITHMS:
            add_guided(self, cls)
