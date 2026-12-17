"""0.80.0: the Screening uses damsuite-core's one vendored copy (DamSafety_Core/damsuite_core).

Each core/ file damsuite-core pins byte for byte is the very module object of the vendored copy
(DamSafety_Core.damsuite_core.screening.science.<name>), the ported runner / dem_download are the
vendored modules with the plugin's QGIS hooks plugged in, the vendored copy matches its FILES.json
(tools/damsuite_core_files.py) and run manifests record its version.
"""
import importlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import ci_checks  # noqa: E402
import damsuite_core_files  # noqa: E402

VENDORED = os.path.join(ROOT, "DamSafety_Core", "damsuite_core")
SCIENCE = "DamSafety_Core.damsuite_core.screening.science."

# ---- the manifest is current and names a commit; the shims are the shim text
assert damsuite_core_files.check() == [], damsuite_core_files.check()
assert ci_checks.damsuite_core_shim_problems() == [], ci_checks.damsuite_core_shim_problems()
rec = json.load(open(os.path.join(VENDORED, "FILES.json"), encoding="utf-8"))
assert rec["repo"] == "nickdbendickson/damsuite-core" and len(rec["commit"]) == 40, rec["commit"]

# ---- every shim is the vendored module object (not a second copy)
names = [n[:-3] for n in ci_checks.DSC_SHIMS["DamSafety_Screening/core"]]
assert len(names) == 22, names
for n in names:
    plug = importlib.import_module("DamSafety_Screening.core." + n)
    core = sys.modules[SCIENCE + n]
    assert plug is core, n
    assert os.path.dirname(os.path.abspath(plug.__file__)) == os.path.join(VENDORED, "screening", "science"), n

# ---- the top-level name damsuite_core is the vendored copy, and its version is FILES.json's
import damsuite_core  # noqa: E402
import DamSafety_Core.damsuite_core as dc  # noqa: E402
assert damsuite_core is dc and dc.__version__ == rec["version"], (damsuite_core, dc.__version__)
import damsuite_core.screening.science.storage as st2  # noqa: E402
from DamSafety_Screening.core import storage as st  # noqa: E402
assert st2 is st

# ---- the data files are the vendored ones, read beside the vendored nd_counties
from DamSafety_Screening.core import nd_counties  # noqa: E402
assert nd_counties.DATA.startswith(VENDORED) and os.path.isfile(nd_counties.DATA)
assert nd_counties.OUTLINE.startswith(VENDORED) and os.path.isfile(nd_counties.OUTLINE)
assert not os.path.exists(os.path.join(ROOT, "DamSafety_Screening", "core", "nd_counties.geojson"))

# ---- runner: the vendored module, with the QGIS hooks plugged in
from DamSafety_Screening.core import runner, triage, metalflood  # noqa: E402
assert runner is sys.modules["DamSafety_Core.damsuite_core.screening.runner"]
assert runner.tg is triage
assert runner._log_suppressed.logger is not None and runner._log_suppressed.logger.__name__ == "_log_suppressed"
assert runner.keep_awake.__name__ == "_keep_awake"
mf = importlib.import_module("DamSafety_Core.damsuite_core.screening.metalflood")
assert mf is metalflood, (mf, metalflood)               # engine "gpu" finds Boann

# ---- dem_download: the vendored module; QgsSettings drives the FTP opt-in; siblings are the shims
from DamSafety_Screening.core import dem_download as dd, dem_zunit, terrain  # noqa: E402
assert dd is sys.modules["DamSafety_Core.damsuite_core.screening.dem_download"]
assert dd.ZU is dem_zunit and dd.terrain is terrain
assert dd._settings_getter is not None and dd._log_warning.__module__ != dd.__name__
os.environ.pop("ND_LIDAR_ALLOW_FTP", None)
assert dd.ftp_allowed() in (True, False)

# ---- more_layers: damsuite-core's helpers; open_uris keeps its QGIS signature
from DamSafety_Screening.core import more_layers as ml  # noqa: E402
import damsuite_core.screening.more_layers as cml  # noqa: E402
assert ml.uris is cml.uris and ml.pick is cml.pick and ml.layer_name is cml.layer_name
assert ml.open_uris("") == ([], [])

# ---- run manifests record the damsuite_core version
from DamSafety_Screening.core import manifest as mn  # noqa: E402
assert mn.core_version() == rec["version"]
m = mn.build("nddam:test", {}, {})
assert m["damsuite_core"] == rec["version"], m

print("ok damsuite_core shims ({} modules), runner / dem_download / more_layers, FILES.json at {}"
      .format(len(names), rec["commit"][:7]))
