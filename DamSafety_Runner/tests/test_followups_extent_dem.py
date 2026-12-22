"""Max extent defaults are 20 mi everywhere (run tools, RunSettings, CLI template), and the
wizard finds the DEM 'Download DEM' writes for the selected dam (<DAM_ID>_10m_5070.tif), whichever
of the two Download DEM tools wrote it."""
import ast
import importlib.util
import os
import shutil
import tempfile

from nd_breach_runner import wizard_logic as wl
from nd_breach_runner.core import workflow
from nd_breach_runner.tests.registry import test as register  # "test" would be collected by pytest

PLUGIN = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@register
def test_runsettings_and_cli_default_max_extent_is_20_mi():
    assert workflow.RunSettings().max_extent_mi == 20.0
    src = open(os.path.join(PLUGIN, "scripts", "ndbreach_cli.py")).read()
    assert '"max_extent_mi": 20.0' in src and '"max_extent_mi": 60.0' not in src


@register
def test_cli_template_max_extent_is_20_mi():
    try:
        from nd_breach_runner.scripts import ndbreach_cli as cli
    except Exception:          # the CLI needs optional modules; the source check above covers it
        return
    tpl = getattr(cli, "TEMPLATE", None)
    if isinstance(tpl, dict):
        flat = str(tpl)
        assert "'max_extent_mi': 20.0" in flat


def _screening_stem(dam_id, point=""):
    path = os.path.join(os.path.dirname(PLUGIN), "DamSafety_Screening", "core", "dem_names.py")
    if not os.path.isfile(path):
        return wl.dem_stem(dam_id) or "dam"
    spec = importlib.util.spec_from_file_location("dem_names", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.dam_scope_stem(dam_id, point)


@register
def test_wizard_picks_up_a_fresh_download_for_the_selected_dam_only():
    d = tempfile.mkdtemp()
    try:
        terrain = os.path.join(d, "terrain")
        os.makedirs(terrain)
        for dam_id in ("DWR-2801", "DWR-3161", "ND 00123"):
            assert wl.dem_stem(dam_id) == _screening_stem(dam_id)
        mine = os.path.join(terrain, _screening_stem("DWR-2801", "1,2") + "_10m_5070.tif")
        other = os.path.join(terrain, _screening_stem("DWR-3161", "3,4") + "_10m_5070.tif")
        open(mine, "w").close()
        open(other, "w").close()
        assert wl.dam_dem_candidates(d, "DWR-2801") == [mine]
        assert wl.dam_dem_candidates(d, "DWR-3161") == [other]
        # an older point-named download of this dam's point is accepted, others are not
        old = os.path.join(terrain, "dam_350000.0_5230000.0_1m_5070.tif")
        open(old, "w").close()
        stem = wl.point_dem_stem((350000.0, 5230000.0, "EPSG:26914"))
        assert old in wl.dam_dem_candidates(d, "DWR-9999", point_stem=stem)
        assert wl.dam_dem_candidates(d, "DWR-9999") == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


@register
def test_dem_download_buffer_is_half_the_run_tools_max_extent():
    from nd_breach_runner.damsuite import suite_config as sc
    from nd_breach_runner.tests import fake_qgis
    fake_qgis.install()
    import importlib
    import nd_breach_runner.algorithms as algs
    importlib.reload(algs)
    assert sc.DEFAULT_MAX_EXTENT_MI == algs.DEFAULT_MAX_EXTENT_MI == workflow.RunSettings().max_extent_mi
    assert sc.dem_buffer_mi(algs.DEFAULT_MAX_EXTENT_MI) == 10.0
    src = open(os.path.join(PLUGIN, "wizard.py")).read()
    assert '"BUFFER_MI": dem_buffer_mi(' in src and '"BUFFER_MI": 15.0' not in src


def _dem_names():
    """DamSafety Screening's core/dem_names.py, or None in a Runner-only checkout."""
    path = os.path.join(os.path.dirname(PLUGIN), "DamSafety_Screening", "core", "dem_names.py")
    if not os.path.isfile(path):
        return None
    spec = importlib.util.spec_from_file_location("dem_names_fallback", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fallback_stem(dam_id, point_text):
    """The stem the Runner's own Download DEM names its file with: the `dam_id = ...` expression
    of algorithms_dem.DownloadDemAlgorithm.processAlgorithm, read out of the source and run with
    the wizard's helpers. The tool itself cannot be built here (it needs QGIS), and reading the
    expression keeps this tied to the line that names the file instead of restating it.

    The expression is run against the names that method really imports from wizard_logic and
    nothing else, so dropping one of them from the import line fails here with a NameError
    rather than at the user's first click."""
    path = os.path.join(PLUGIN, "algorithms_dem.py")
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    expr, imported = None, {}
    for cls in ast.walk(tree):
        if not (isinstance(cls, ast.ClassDef) and cls.name == "DownloadDemAlgorithm"):
            continue
        for fn in cls.body:
            if not (isinstance(fn, ast.FunctionDef) and fn.name == "processAlgorithm"):
                continue
            for node in ast.walk(fn):
                if isinstance(node, ast.Assign) and any(
                        isinstance(t, ast.Name) and t.id == "dam_id" for t in node.targets):
                    expr = node.value
                if isinstance(node, ast.ImportFrom) and (node.module or "") == "wizard_logic":
                    for alias in node.names:
                        imported[alias.asname or alias.name] = getattr(wl, alias.name)
    assert expr is not None, "no 'dam_id = ' in DownloadDemAlgorithm.processAlgorithm"
    assert imported, "processAlgorithm imports nothing from wizard_logic"
    params = {"DAM_ID": dam_id, "DAM_POINT": point_text}
    alg = type("Alg", (), {"parameterAsString": lambda self, p, name, c: params.get(name, "")})()
    return eval(compile(ast.Expression(expr), path, "eval"), imported,
                {"self": alg, "parameters": params, "context": None,
                 "raw": (point_text or "").strip()})


@register
def test_download_dem_fallback_names_its_file_as_screening_does():
    """ndbreach:downloaddem, the tool the wizard uses when DamSafety Screening is not installed,
    names its output by the same rule as Screening's twin: core/dem_names.dam_scope_stem, the dam
    ID when there is one and dam_<lon>_<lat> otherwise. Named only dam_<cell>m_5070.tif, a
    download made without a dam ID could never be found again by the point_dem_stem lookup the
    wizard runs after it (wizard.download_dem)."""
    names = _dem_names()
    for dam_id, point in (("DWR-2801", "-100.5,46.8"), ("ND 00123", "-100.5, 46.8"),
                          ("", "-100.5,46.8"), ("", "-100.5, 46.8"), ("", "-100.5 , 46.8"),
                          ("", "")):
        stem = _fallback_stem(dam_id, point)
        if names is not None:                     # absent in a Runner-only checkout
            assert stem == names.dam_scope_stem(dam_id, point), (dam_id, point, stem)
    assert _fallback_stem("DWR-2801", "-100.5,46.8") == "DWR-2801"
    assert _fallback_stem("ND 00123", "-100.5,46.8") == "ND_00123"
    assert _fallback_stem("", "-100.5, 46.8") == "dam_-100.5_46.8"
    assert _fallback_stem("", "") == "dam"
    # the wizard looks a point-named download up again under exactly this stem
    assert wl.point_dem_stem((-100.5, 46.8)) == _fallback_stem("", "-100.5,46.8")
