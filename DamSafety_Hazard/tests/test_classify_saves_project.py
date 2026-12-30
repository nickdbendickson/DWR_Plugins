"""Hazard 2.31.1: Classify saves the window's state as <dam folder>/Hazard_<dam>.qgz without
losing anything: the scenario table, baseline and options are all in it, a project already
there keeps its layers, the open project is not written over, and the picked boundary layer
(a FileGDB, one layer of a GeoPackage, a temporary layer) neither blocks nor changes the save.

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Hazard/tests/test_classify_saves_project.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import (QgsApplication, QgsProject, QgsRasterLayer,  # noqa: E402
                       QgsVectorLayer)
_app = QgsApplication.instance() or QgsApplication([], True)
_app.setPrefixPath(os.environ.get("QGIS_PREFIX_PATH", "/home/box/miniforge3/envs/qgis334"), True)
_app.initQgis()

import numpy as np  # noqa: E402
from osgeo import gdal, ogr, osr  # noqa: E402

from DamSafety_Hazard import dialog as DLG  # noqa: E402
from DamSafety_Hazard import settings as S  # noqa: E402

P = QgsProject.instance()


def _srs():
    s = osr.SpatialReference()
    s.ImportFromEPSG(2265)
    return s


def _tif(path):
    ds = gdal.GetDriverByName("GTiff").Create(path, 4, 3, 1, gdal.GDT_Float32)
    ds.SetGeoTransform((1000.0, 10.0, 0, 2000.0, 0, -10.0))
    ds.SetProjection(_srs().ExportToWkt())
    ds.GetRasterBand(1).WriteArray(np.ones((3, 4), dtype="f4"))
    ds = None
    return path


def _polygons(driver, path, names):
    ds = ogr.GetDriverByName(driver).CreateDataSource(path)
    for n in names:
        lyr = ds.CreateLayer(n, _srs(), ogr.wkbPolygon)
        f = ogr.Feature(lyr.GetLayerDefn())
        f.SetGeometry(ogr.CreateGeometryFromWkt(
            "POLYGON((1000 1970,1040 1970,1040 2000,1000 2000,1000 1970))"))
        lyr.CreateFeature(f)
        f = lyr = None
    ds = None
    return path


def _read(qgz):
    p = QgsProject()
    assert p.read(qgz), qgz
    return p, json.loads(p.readEntry(S.SCOPE, S.KEY, "")[0])


def _names(p):
    return sorted(x.name() for x in p.mapLayers().values())


def _window(folder):
    """A window on a new dam folder, with a second scenario and a no-breach baseline."""
    P.clear()
    os.makedirs(folder)
    dep, vel, arr, base = (_tif(os.path.join(folder, n)) for n in (
        "Depth (Max).tif", "Velocity (Max).tif", "Arrival Time.tif", "nobreach.tif"))
    d = DLG.NDDamHazardDialog()
    d.dam_folder_edit.setText(folder)
    d.depth_edit.setText(dep)
    d.vel_edit.setText(vel)
    d.arr_edit.setText(arr)
    row = {"velocity": "", "arrival": "", "dv": "", "baseline": ""}
    d._set_table_scenarios([dict(row, name="PMF", role="breach", depth=dep),
                            dict(row, name="No breach", role="baseline", depth=base)])
    d.main_baseline_combo.setCurrentIndex(d.main_baseline_combo.findData("No breach"))
    d.near_spin.setValue(d.near_spin.value() + 7)
    d.judgment_check.setChecked(not d.judgment_check.isChecked())
    return d, os.path.join(folder, "Hazard_{}.qgz".format(os.path.basename(folder)))


def _pick_boundary(d, lyr):
    assert lyr.isValid(), lyr.source()
    P.addMapLayer(lyr)
    d._refresh_layer_combos()
    i = d.boundary_combo.findData(lyr.id())
    assert i >= 0
    d.boundary_combo.setCurrentIndex(i)


def test_the_whole_window_state_is_saved(d):
    w, qgz = _window(os.path.join(d, "D1"))
    want = w._current_state()
    assert len(want["scenario_rows"]) == 2 and want["main_baseline"] == "No breach"
    w._save_dam_state_project({})
    st = _read(qgz)[1]
    assert st == want, {k: (want.get(k), st.get(k)) for k in set(want) | set(st)
                        if want.get(k) != st.get(k)}
    # and the window fills itself from it when the project is opened
    w._set_table_scenarios([])
    assert P.read(qgz)
    w._on_project_changed()
    got = w._current_state()
    for k in ("scenario_rows", "main_baseline", "near_spin", "judgment_check", "depth_edit"):
        assert got[k] == want[k], (k, want[k], got[k])


def test_a_project_already_there_keeps_its_layers(d):
    w, qgz = _window(os.path.join(d, "D2"))
    w._save_dam_state_project({})
    p, _st = _read(qgz)
    p.addMapLayer(QgsRasterLayer(os.path.join(d, "D2", "nobreach.tif"), "my raster"))
    assert p.write()
    before = _names(p)
    w.near_spin.setValue(w.near_spin.value() + 1)
    w._save_dam_state_project({})
    p, st = _read(qgz)
    assert _names(p) == before, (before, _names(p))        # kept, and the rasters not doubled
    assert st["near_spin"] == w.near_spin.value()


def test_the_open_project_is_not_written_over(d):
    w, qgz = _window(os.path.join(d, "D3"))
    w._save_dam_state_project({})
    state = w._current_state()
    assert P.read(qgz)
    w._apply_state(state)
    P.addMapLayer(QgsRasterLayer(os.path.join(d, "D3", "nobreach.tif"), "not saved yet"))
    w.near_spin.setValue(w.near_spin.value() + 1)
    raw = open(qgz, "rb").read()
    w._save_dam_state_project({})
    assert open(qgz, "rb").read() == raw
    assert "not saved yet" in _names(P)
    assert "is the open project" in w.log_text.toPlainText()
    assert S.load_state()["near_spin"] == w.near_spin.value()     # Project > Save keeps it


def test_an_unreadable_project_is_left_alone(d):
    w, qgz = _window(os.path.join(d, "D4"))
    with open(qgz, "wb") as f:
        f.write(b"not a project")
    w._save_dam_state_project({})
    assert open(qgz, "rb").read() == b"not a project"
    assert "was not saved" in w.log_text.toPlainText()


def test_boundary_sources(d):
    w, qgz = _window(os.path.join(d, "D5"))
    gpkg = _polygons("GPKG", os.path.join(d, "D5", "two.gpkg"), ("first", "second"))
    _pick_boundary(w, QgsVectorLayer(gpkg + "|layername=second", "second", "ogr"))
    for _again in range(2):                                # a second save adds no second copy
        w._save_dam_state_project({})
        p, st = _read(qgz)
        assert "layername=second" in p.mapLayer(st["boundary_combo"]).source()
        assert _names(p).count("second") == 1

    if ogr.GetDriverByName("OpenFileGDB").TestCapability(ogr.ODrCCreateDataSource):
        w, qgz = _window(os.path.join(d, "D6"))
        gdb = _polygons("OpenFileGDB", os.path.join(d, "D6", "b.gdb"), ("area",))
        _pick_boundary(w, QgsVectorLayer(gdb + "|layername=area", "gdb area", "ogr"))
        w._save_dam_state_project({})
        p, st = _read(qgz)
        assert p.mapLayer(st["boundary_combo"]).isValid()

    w, qgz = _window(os.path.join(d, "D7"))
    _pick_boundary(w, QgsVectorLayer("Polygon?crs=EPSG:2265", "sketch", "memory"))
    w._save_dam_state_project({})
    st = _read(qgz)[1]
    assert "boundary_combo" not in st and len(st["scenario_rows"]) == 2
    assert "sketch) is a temporary layer" in w.log_text.toPlainText()

    # a zipped boundary in the dam folder is the dam's own, though these dams are in temp
    import zipfile
    w, qgz = _window(os.path.join(d, "D9"))
    src = _polygons("GPKG", os.path.join(d, "D9", "z.gpkg"), ("zipped",))
    zp = os.path.join(d, "D9", "z.zip")
    with zipfile.ZipFile(zp, "w") as z:
        z.write(src, "z.gpkg")
    _pick_boundary(w, QgsVectorLayer("/vsizip/" + zp + "/z.gpkg", "zipped", "ogr"))
    w._save_dam_state_project({})
    p, st = _read(qgz)
    assert p.mapLayer(st["boundary_combo"]).name() == "zipped"

    # a file in the temp folder (a Processing output) is gone later too
    w, qgz = _window(os.path.join(d, "D8"))
    tmp = _polygons("GPKG", os.path.join(d, "out.gpkg"), ("buffered",))
    _pick_boundary(w, QgsVectorLayer(tmp, "buffered", "ogr"))
    w._save_dam_state_project({})
    p, st = _read(qgz)
    assert "boundary_combo" not in st and "buffered" not in _names(p)
    assert "buffered) is a temporary layer" in w.log_text.toPlainText()


def test_temporary_file_qgis_does_not_mark(d):
    """isTemporary() False (a Windows path with backslashes) does not hide a temp file."""
    from DamSafety_Hazard import damstate as DS

    class Lyr:
        def __init__(self, path):
            self.path = path

        def providerType(self):
            return "ogr"

        def source(self):
            return self.path

        def isTemporary(self):
            return False
    dam = os.path.join(d, "D10")
    assert DS._is_temporary(Lyr(os.path.join(d, "out.gpkg")), dam)
    assert not DS._is_temporary(Lyr(os.path.join(dam, "own.gpkg")), dam)
    assert not DS._is_temporary(Lyr(os.path.join(ROOT, "x.gpkg")), dam)


def main():
    d = tempfile.mkdtemp(prefix="hz_classify_save_")
    try:
        for name, fn in sorted(globals().items()):
            if name.startswith("test_"):
                fn(d)
                print("ok", name, flush=True)
    finally:
        P.clear()
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
    sys.stdout.flush()
    os._exit(0)
