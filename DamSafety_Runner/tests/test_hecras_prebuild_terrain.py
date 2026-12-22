"""core/hecras_package.prebuild_terrain: the opt-in terrain made at export
(NDBREACH_HECRAS_PREBUILD_TERRAIN=1).

RasProcess.exe is faked, so these run on any OS without HEC-RAS; the two package tests need GDAL.
What must hold: success only when Terrain.hdf is built AND registered, and after any failure the
package is the raw DEM with the manual README steps, with nothing half-made left behind."""
import base64
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib
from unittest import mock

from nd_breach_runner.core import hecras_engine as he
from nd_breach_runner.core import hecras_model as hm
from nd_breach_runner.core import hecras_package as hp
from nd_breach_runner.core import hecras_windows as hw
from nd_breach_runner.tests.registry import Skip, need_osgeo, test

RASMAP = ('<RASMapper>\r\n  <Version>2.0.0</Version>\r\n  <Terrains />\r\n'
          '  <Units>English Units</Units>\r\n</RASMapper>\r\n')
RAW = "SYN_1 Terrain.tif"
MADE = ("Terrain.hdf", "Terrain.vrt", "Terrain." + RAW)      # what RasProcess 7.0.2 writes

# three small HDF5 files (h5py, libver='earliest'), zlib + base64
# (not secrets: the pragma is for the secret scan in .github/workflows/security.yml)
HDF_STUB = (                                                   # an empty /Terrain, 1,832 bytes
    "eNrr9HBx4+WS4mIAAQ4OBhYGAQZk8B8KNNhR+TD5BCjNCKU7oPQKJpg4I1hOAiouCDUfXV1IkKsrSPV/NACz5wEr"  # pragma: allowlist secret
    "hOZgGAUjEXi4OgaA6AgoH5ZKTzChqgtJLSpKzMyDp0cPCu3FlX49mCH8DFbk9MuAM/2OgtH0i5x+YeVYByt6eoOA"  # pragma: allowlist secret
    "ACrZG+zn7wJKwTD7FJhR7UFPx6MAOwAAb31C4Q==")  # pragma: allowlist secret
HDF_GROUPS = (                                                 # groups in it, but no dataset
    "eNrr9HBx4+WS4mIAAQ4OBhYGAQZk8B8KLPhR+TD5BCjNCKU7oPQKJpg4I1hOAiouCDUfXV1IkKsrSPV/NACz5wEr"  # pragma: allowlist secret
    "hOZgGAUjEXi4OgaA6AgoH5ZKTzChqgtJLSpKzMyDp0cPCu3FlX49mCH8DFbi0u8LztH0O5p+EekXlp46WFHVBUf6"  # pragma: allowlist secret
    "xRsqwFIxolx1INPeYD9/F1AKhqU7BWbU8ho9HY8C0sqBAHYIv4CTuHLgA+9oOTBaDmDWYxM4UdUZoLWrKK3H0MsB"  # pragma: allowlist secret
    "DXZU89HT8SggrRyI4IbwK3iRywEGnOXAKBgtB5DLAVi+nMGLnt6g+ZNK9qKXAwbcqPagp+NRgB0AAFVNd5Q=")  # pragma: allowlist secret
HDF_DATA = (                                                   # /Terrain/SYN_1 Terrain/0/Min Max
    "eNrr9HBx4+WS4mIAAQ4OBhYGAQZk8B8KJkii8mHyCVCaEUp3QOkVTDBxRrCcBFRcEGo+urqQIFdXkOr/aABmzwNW"  # pragma: allowlist secret
    "CM3BMApGIvBwdQwA0RFQPiyVnmBCVReSWlSUmJkHT48eFNqLK/16MEP4GazEpd8XnKPpdzT9ItIvLD11sKKqC470"  # pragma: allowlist secret
    "izdUgKViRLnqQKa9wX7+LqAUDEt3Csyo5TV6Oh4FpJUDAewQfgEnceXAB97RcmC0HMCsxyZwoqozQGtXUVqPoZcD"  # pragma: allowlist secret
    "Guyo5qOn41FAWjkQwQ3hV/ASVw54SIyWA6PlAGY5MIMXVZ1vZp6Cb2IFzcoBA27UcgA9HY8CXOUAKyTMGGF8DQjN"  # pragma: allowlist secret
    "xIgSnkxo5TiMzwwsQUBiggrywD43uGXGIM7BIF4PlWcFxhBInokJYiAHtMRhZvQQwF5yVAxwiDTYU9BMHQWjYBSM"  # pragma: allowlist secret
    "glEwCkbBEATo7UoL/tEwIQcAAIvrf94=")  # pragma: allowlist secret


def _hdf(blob):
    return zlib.decompress(base64.b64decode(blob))


def _datasets(path):
    """Stands in for hp._terrain_datasets, so the other tests need neither h5py nor GDAL."""
    with open(path, "rb") as f:
        return 1 if f.read() == b"terrain" else 0


@contextlib.contextmanager
def _pkg(rasmap=RASMAP):
    """A package folder with what the pre-build reads, and NDBREACH_RASPROCESS set to a file."""
    d = tempfile.mkdtemp()
    try:
        folder = os.path.join(d, "pkg")
        for sub in ("Terrain", "GIS"):
            os.makedirs(os.path.join(folder, sub))
        for rel in (os.path.join("Terrain", RAW), os.path.join("GIS", "Projection.prj")):
            with open(os.path.join(folder, rel), "wb") as f:
                f.write(b"x")
        if rasmap is not None:
            with open(os.path.join(folder, "SYN_1.rasmap"), "wb") as f:
                f.write(rasmap.encode("utf-8"))
        with _rasprocess(d):
            yield folder
    finally:
        shutil.rmtree(d, ignore_errors=True)


@contextlib.contextmanager
def _rasprocess(d):
    exe = os.path.join(d, "RasProcess.exe")
    with open(exe, "wb") as f:
        f.write(b"x")
    with mock.patch.dict(os.environ, {"NDBREACH_RASPROCESS": exe}):
        os.environ.pop(hp.VC2010_DIR_ENV, None)
        yield


class _Fake:
    """hecras_windows._popen_run: writes `files` beside out=, then raises `error` or returns
    exit code `rc`."""

    def __init__(self, files=MADE, error=None, data=b"terrain", rc=0, out=None, err=None):
        self.files, self.error, self.data, self.rc, self.calls = files, error, data, rc, []
        self.out, self.err = out, err

    def __call__(self, args, **kw):
        self.calls.append((args, kw))
        out = [a for a in args if a.startswith("out=")][0][len("out="):]
        self.dir_mode = os.stat(os.path.dirname(out)).st_mode
        for fn in self.files:
            with open(os.path.join(os.path.dirname(out), fn), "wb") as f:
                f.write(self.data.get(fn, b"x") if isinstance(self.data, dict) else self.data)
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(args, self.rc, self.out, self.err)


def _prebuild(folder, fake, datasets=_datasets, **k):
    log = []
    with mock.patch.object(hw, "_popen_run", fake), \
            mock.patch.object(hp, "_terrain_datasets", datasets):
        return hp.prebuild_terrain(folder, None, log=log.append, **k), "\n".join(log)


def _terrain(folder):
    return sorted(os.listdir(os.path.join(folder, "Terrain")))


def _beside(folder):
    """What is next to the package: the fake RasProcess.exe and the package, no temporary."""
    return sorted(os.listdir(os.path.dirname(folder)))


def _rasmap(folder):
    with open(os.path.join(folder, "SYN_1.rasmap"), "rb") as f:
        return f.read().decode("utf-8")


@test
def test_prebuild_terrain_builds_and_registers():
    with _pkg() as folder:
        fake = _Fake()
        ok, log = _prebuild(folder, fake)
        assert ok, log
        (args, kw), = fake.calls
        assert args[0] == os.environ["NDBREACH_RASPROCESS"]
        assert args[1:4] == ["CreateTerrain", "units=Feet", "stitch=true"], args
        assert args[4] == "prj=" + os.path.join(folder, "GIS", "Projection.prj")
        out = args[5][len("out="):]                           # not inside the package
        assert args[5].startswith("out=") and os.path.basename(out) == "Terrain.hdf"
        assert os.path.dirname(os.path.dirname(out)) == os.path.dirname(folder), out
        assert args[6:] == [os.path.join(folder, "Terrain", RAW)]
        assert kw["env"]["GDAL_PAM_ENABLED"] == "NO"
        assert kw["timeout"] == hp.PREBUILD_TIMEOUT_S == 1800.0
        # an ordinary folder, not a private one: on Windows moved files keep its permissions
        os.mkdir(os.path.join(folder, "ordinary"))
        assert fake.dir_mode == os.stat(os.path.join(folder, "ordinary")).st_mode
        assert 'Filename=".\\Terrain\\Terrain.hdf"' in _rasmap(folder)
        assert _terrain(folder) == sorted(MADE + (RAW,))
        assert _beside(folder) == ["RasProcess.exe", "pkg"]
        assert os.environ["NDBREACH_RASPROCESS"] in log       # which HEC-RAS made it


@test
def test_prebuild_terrain_names_the_hecras_version():
    for parts, want in ((("HEC-RAS", "7.0.2"), "HEC-RAS 7.0.2"), (("HEC-RAS", "6.6"), "HEC-RAS 6.6"),
                        (("tools",), "HEC-RAS")):
        assert hp._hecras_label(os.path.join(*parts + ("RasProcess.exe",))) == want


@test
def test_prebuild_terrain_child_gets_the_environment():
    r = hw._popen_run([sys.executable, "-c", "import os; print(os.environ.get('NDB_T'))"],
                      timeout=60, env=dict(os.environ, NDB_T="x"))
    assert r.returncode == 0 and r.stdout.strip() == "x", r


@test
def test_prebuild_terrain_metric_units():
    with _pkg() as folder:
        fake = _Fake()
        assert _prebuild(folder, fake, units_ft=False)[0]
        assert "units=Meters" in fake.calls[0][0]


@test
def test_prebuild_terrain_failure_leaves_only_the_raw_dem():
    cases = {"no output, exit code 0 as HEC's gives": _Fake(files=()),
             "crash with a partial hdf": _Fake(rc=0xC0000005),
             "empty hdf": _Fake(data=b""),
             "partial files, no hdf": _Fake(files=MADE[1:]),
             "an hdf without its tif": _Fake(files=MADE[:2]),
             "an empty tif": _Fake(data={"Terrain.hdf": b"terrain", MADE[2]: b""}),
             "an hdf with no terrain in it": _Fake(data=b"stub"),
             "timeout with a partial hdf": _Fake(error=subprocess.TimeoutExpired("RasProcess", 1)),
             "cannot start": _Fake(files=(), error=OSError("not a valid Win32 application"))}
    for name, fake in cases.items():
        with _pkg() as folder:
            ok, log = _prebuild(folder, fake)
            assert ok == "", name
            assert _terrain(folder) == [RAW], (name, _terrain(folder))
            assert _rasmap(folder) == RASMAP, name
            assert _beside(folder) == ["RasProcess.exe", "pkg"], (name, _beside(folder))
            assert "terrain pre-build failed" in log and "raw DEM only" in log, (name, log)


@test
def test_prebuild_terrain_hdf_with_no_terrain_is_a_failure():
    # what RasProcess leaves when it fails late: exit code 0, the .tif, and a small valid HDF5
    # file with an empty /Terrain. It used to be registered and reported as ready.
    readers = []
    try:
        import h5py  # noqa: F401
        readers.append(("h5py", {}))
    except ImportError:
        pass
    try:
        from osgeo import gdal
        if gdal.GetDriverByName("HDF5") is not None:
            readers.append(("GDAL", {"h5py": None}))             # None: 'import h5py' fails
    except ImportError:
        pass
    for name, modules in readers:
        for blob, want, why in ((HDF_STUB, "", "no terrain in it"),
                                (HDF_GROUPS, "", "no terrain in it"),
                                (None, "", "could not be checked"),
                                (HDF_DATA, "HEC-RAS", "registered in the .rasmap")):
            data = _hdf(blob) if blob else b"not an HDF5 file"
            with _pkg() as folder, mock.patch.dict(sys.modules, modules):
                ok, log = _prebuild(folder, _Fake(data=data), datasets=hp._terrain_datasets)
                assert ok == want and why in log, (name, why, ok, log)
                assert _terrain(folder) == (sorted(MADE + (RAW,)) if want else [RAW]), (name, why)
                assert want or _rasmap(folder) == RASMAP, (name, why)
    with _pkg() as folder, mock.patch.dict(sys.modules, {"h5py": None, "osgeo": None}):
        ok, log = _prebuild(folder, _Fake(data=_hdf(HDF_DATA)), datasets=hp._terrain_datasets)
        assert ok == "" and "neither h5py nor GDAL" in log, log    # not checked is not success
        assert _terrain(folder) == [RAW]
    if not readers:
        raise Skip("neither h5py nor GDAL's HDF5 driver here")


@test
def test_prebuild_terrain_log_has_what_rasprocess_said():
    long = b"x" * 5000 + b" the end"
    for fake, want in ((_Fake(rc=3, err=b"why it\r\nfailed \xff"), "exit code 3: why it failed"),
                       (_Fake(files=(), out=b"no such file"), "made no Terrain.hdf: no such file"),
                       (_Fake(data=b"stub", out=b"gdaladdo failed"), "bytes): gdaladdo failed"),
                       (_Fake(files=MADE[:2], out=b"no tif today"), "Terrain.hdf: no tif today"),
                       (_Fake(rc=3, out=long), "x the end")):
        with _pkg() as folder:
            ok, log = _prebuild(folder, fake)
            assert ok == "" and want in log and len(log) < 700, log
    with _pkg() as folder:
        ok, log = _prebuild(folder, _Fake(out=b"said this"), datasets=mock.Mock(
            side_effect=OSError("bad file")))
        assert ok == "" and "could not be checked (bad file): said this" in log, log


@test
def test_prebuild_terrain_broken_h5py_and_closed_files():
    try:
        from osgeo import gdal
    except ImportError:
        gdal = None
    if gdal is None or gdal.GetDriverByName("HDF5") is None:
        raise Skip("no GDAL HDF5 driver here")
    gdal_raises = gdal.GetUseExceptions()
    d = tempfile.mkdtemp()
    try:
        # an h5py built for another numpy fails with ValueError: GDAL reads the file instead
        with open(os.path.join(d, "h5py.py"), "w") as f:
            f.write("raise ValueError('numpy.dtype size changed')")
        p = os.path.join(d, "t.hdf")
        with open(p, "wb") as f:
            f.write(_hdf(HDF_DATA))
        with mock.patch.object(sys, "path", [d] + sys.path), mock.patch.dict(sys.modules):
            sys.modules.pop("h5py", None)
            assert hp._terrain_datasets(p) == 1
        # no /Terrain: the file must be closed although the error is still held
        p = os.path.join(d, "Terrain.hdf")
        for fn, data in (("Terrain.hdf", _hdf(HDF_DATA).replace(b"Terrain\0", b"Xerrain\0", 1)),
                         ("Terrain.x.tif", b"x")):
            with open(os.path.join(d, fn), "wb") as f:
                f.write(data)
        for use in (gdal.UseExceptions, gdal.DontUseExceptions):     # GDAL raises, or returns None
            use()
            with mock.patch.dict(sys.modules, {"h5py": None}):
                try:
                    hp._check_built_terrain(p)
                    raise AssertionError("expected an error")
                except RuntimeError as e:
                    assert "could not be checked" in str(e), e
                    if os.path.isdir("/proc/self/fd"):
                        names = [os.path.realpath(os.path.join("/proc/self/fd", n))
                                 for n in os.listdir("/proc/self/fd")]
                        assert os.path.realpath(p) not in names, (use.__name__, e)
    finally:
        if gdal_raises:
            gdal.UseExceptions()
        else:
            gdal.DontUseExceptions()
        shutil.rmtree(d, ignore_errors=True)


@test
def test_prebuild_terrain_child_does_not_get_the_gis_settings_of_qgis():
    qgis = {k: "/qgis" for k in ("GDAL_DATA", "GDAL_DRIVER_PATH", "GDAL_SKIP", "PROJ_DATA",
                                 "PROJ_LIB", "PROJ_NETWORK", "PYTHONPATH", "PYTHONHOME")}
    with _pkg() as folder, mock.patch.dict(os.environ, qgis):
        fake = _Fake()
        assert _prebuild(folder, fake)[0]
        assert not set(qgis) & set(fake.calls[0][1]["env"])
        assert all(os.environ[k] == "/qgis" for k in qgis)        # QGIS keeps its own
    with _pkg() as folder, mock.patch.dict(os.environ, qgis):
        data = os.path.join(os.path.dirname(folder), "GDAL", "common", "data")   # HEC-RAS's own
        os.makedirs(data)
        ras = os.path.dirname(folder)
        os.makedirs(os.path.join(ras, "GDAL", "bin64"))
        fake = _Fake()
        assert _prebuild(folder, fake)[0]
        env = fake.calls[0][1]["env"]
        assert env["GDAL_DATA"] == env["PROJ_DATA"] == env["PROJ_LIB"] == data
        assert "GDAL_DRIVER_PATH" not in env
        assert env["PATH"] == os.pathsep.join([ras, os.path.join(ras, "GDAL", "bin64"),
                                               os.environ.get("PATH", "")])


@test
def test_prebuild_terrain_registration_failure_is_a_failure():
    # it used to return True here, so the README told the user to skip a step they needed
    other = RASMAP.replace("<Terrains />", '<Terrains><Layer Name="Old" Type="TerrainLayer" '
                                           'Filename=".\\Old.hdf" /></Terrains>')
    for name, rasmap in (("no <Terrains />", RASMAP.replace("  <Terrains />\r\n", "")),
                         ("another terrain", other)):
        with _pkg(rasmap) as folder:
            ok, log = _prebuild(folder, _Fake())
            assert ok == "", name
            assert _terrain(folder) == [RAW], name
            assert _rasmap(folder) == rasmap, name
            assert "could not be registered" in log, (name, log)


@test
def test_prebuild_terrain_restores_a_half_written_rasmap():
    def torn(path, *a, **k):
        with open(path, "w", encoding="utf-8") as f:
            f.write("<RASM")
        raise OSError("disk full")
    with _pkg() as folder, mock.patch.object(he, "write_rasmap_terrain", torn):
        ok, log = _prebuild(folder, _Fake())
        assert ok == "" and "disk full" in log, log
        assert _rasmap(folder) == RASMAP and _terrain(folder) == [RAW]


@test
def test_prebuild_terrain_skips_without_a_rasmap_or_rasprocess():
    with _pkg(rasmap=None) as folder:
        fake = _Fake()
        ok, log = _prebuild(folder, fake)
        assert ok == "" and not fake.calls and "no .rasmap" in log, log
    with _pkg() as folder:
        # a wrong setting must not fall back to another HEC-RAS version's RasProcess, here on a
        # PC that has 7.0.2 and 6.6 installed; without the setting the newest one is used
        real = os.path.isfile

        def installed(p):
            return "Program Files (x86)" in str(p) and ("7.0.2" in str(p) or "6.6" in str(p)) \
                or real(p)
        with mock.patch.object(hp.os.path, "isfile", installed):
            with mock.patch.dict(os.environ, {"NDBREACH_RASPROCESS": folder}):
                fake = _Fake()
                ok, log = _prebuild(folder, fake)
                assert ok == "" and not fake.calls and "is not a file" in log, log
            with mock.patch.dict(os.environ, {"NDBREACH_RASPROCESS": ""}):
                exe = hp._rasprocess_exe(log)
                assert exe and "7.0.2" in exe, exe
        with mock.patch.dict(os.environ, {"NDBREACH_RASPROCESS": ""}), \
                mock.patch.object(hp.os.path, "isfile", lambda p: False):
            ok, log = _prebuild(folder, fake)
        assert ok == "" and not fake.calls and "RasProcess.exe not found" in log, log


@test
def test_prebuild_terrain_says_what_it_could_not_delete():
    def locked(path, *a, **k):
        raise PermissionError(path)
    with _pkg() as folder, mock.patch.object(hp.os, "remove", locked), \
            mock.patch.object(he, "write_rasmap_terrain", side_effect=OSError("read-only")):
        ok, log = _prebuild(folder, _Fake(files=("Terrain.hdf", "Terrain.x.tif")))
        assert ok == "" and "still holds Terrain/Terrain.hdf, Terrain/Terrain.x.tif" in log, log
        assert "raw DEM only" not in log, log


@test
def test_prebuild_terrain_real_process_with_an_error_code():
    with _pkg() as folder:                 # python has no script 'CreateTerrain': exit code 2
        log = []
        with mock.patch.dict(os.environ, {"NDBREACH_RASPROCESS": sys.executable}):
            assert hp.prebuild_terrain(folder, None, log=log.append) == ""
        assert "ended with exit code" in "\n".join(log), log
        assert _terrain(folder) == [RAW] and _rasmap(folder) == RASMAP


@test
def test_prebuild_terrain_timeout_stops_the_child_processes_too():
    # RasProcess does its work in gdal_translate / gdaladdo children; one left running would go
    # on writing after the export has moved on
    d = tempfile.mkdtemp()
    try:
        beat = os.path.join(d, "beat")
        child = ("import sys,time\nwhile True:\n    open(sys.argv[1], 'a').write('x')\n"
                 "    time.sleep(0.05)")
        parent = ("import subprocess,sys\n"
                  "subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]]).wait()")
        try:
            hw._popen_run([sys.executable, "-c", parent, child, beat], cwd=d, timeout=5,
                          text=False, env=dict(os.environ))
            raise AssertionError("expected a timeout")
        except subprocess.TimeoutExpired:
            pass
        time.sleep(0.5)
        assert os.path.getsize(beat) > 0, "the child never ran"
        size = os.path.getsize(beat)
        time.sleep(1.0)
        assert os.path.getsize(beat) == size, "the child is still writing"
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def test_prebuild_terrain_vc2010_folder_is_a_setting():
    with _pkg() as folder:
        # unset: PATH is left alone, also on a PC where some built-in folder would exist
        fake = _Fake()
        ras = os.path.join(os.path.dirname(folder), "GDAL")          # tested on its own above
        with mock.patch.object(hp.os.path, "isdir", lambda p: not str(p).startswith(ras)):
            assert _prebuild(folder, fake)[0]
        assert fake.calls[0][1]["env"].get("PATH") == os.environ.get("PATH")
    with _pkg() as folder:
        vc, path = os.path.dirname(folder), os.environ.get("PATH", "")
        fake = _Fake()
        with mock.patch.dict(os.environ, {hp.VC2010_DIR_ENV: vc}):
            assert _prebuild(folder, fake)[0]
            assert os.environ.get("PATH", "") == path         # only the child's PATH changes
        assert fake.calls[0][1]["env"]["PATH"] == vc + os.pathsep + path
    with _pkg() as folder:
        fake = _Fake()
        with mock.patch.dict(os.environ, {hp.VC2010_DIR_ENV: os.path.join(folder, "nope")}):
            ok, log = _prebuild(folder, fake)
        assert ok and "is not a folder" in log, log
        assert fake.calls[0][1]["env"].get("PATH") == os.environ.get("PATH")


def _package(fake, flag):
    """build_package on test_hecras_p0's synthetic run, with the RasProcess.exe of a 7.0.2:
    (WINDOWS_README, README_HECRAS, manifest, zip names)."""
    from nd_breach_runner.tests import test_hecras_p0 as p0
    d = tempfile.mkdtemp()
    try:
        p0._run(d)
        ras = os.path.join(d, "HEC-RAS", "7.0.2")
        os.makedirs(ras)
        with _rasprocess(ras), mock.patch.object(hw, "_popen_run", fake), \
                mock.patch.object(hp, "_terrain_datasets", _datasets), \
                mock.patch.dict(os.environ, {hp.PREBUILD_TERRAIN_ENV: flag}):
            p = hp.build_package(d)
        with open(os.path.join(p["folder"], hp.README), encoding="utf-8") as f:
            readme = f.read()
        with open(os.path.join(p["folder"], "README_HECRAS.md"), encoding="utf-8") as f:
            readme2 = f.read()
        with open(os.path.join(p["folder"], hp.MANIFEST), encoding="utf-8") as f:
            man = json.load(f)
        with zipfile.ZipFile(p["zip"]) as z:
            return readme, readme2, man, [n.split("/", 1)[1] for n in z.namelist()]
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def test_prebuild_terrain_package_when_it_works():
    need_osgeo()
    with mock.patch.object(hp, "windows_readme", wraps=hp.windows_readme) as wr:
        readme, readme2, man, names = _package(_Fake(), "1")
    assert man["terrain_prebuilt"] is True and "Terrain/Terrain.hdf" in names
    assert man["terrain_built_with"] == "HEC-RAS 7.0.2"
    assert "made by HEC-RAS 7.0.2)" in readme and "made by HEC-RAS 7.0.2)" in readme2
    assert "The terrain is already built" in readme
    steps = readme2.split(hm.README_STEPS_HEADING)[1]
    assert steps.index("skip steps 2 and 3") < steps.index("1. Open"), steps[:400]
    assert "2. RAS Mapper: *Project > Create a New RAS Terrain*" in steps
    assert "3. Right-click the geometry > *Manage Geometry Associations*" in steps
    # which version to open it in: it used to say 'made by HEC-RAS 7.0.2' and 'Start HEC-RAS 6.6'
    assert "Open the project in the version that made it." in readme2
    assert "STEPS IN HEC-RAS 6.6" not in readme
    assert "2. Start HEC-RAS 7.0.2. File >" in readme and "Start HEC-RAS 6.6" not in readme
    for made_by, start in (("HEC-RAS 7.0.2", "HEC-RAS 7.0.2"), ("HEC-RAS 6.6", "HEC-RAS 6.6"),
                           ("HEC-RAS", "the HEC-RAS version that made the terrain")):
        txt = hp.windows_readme(*wr.call_args.args, terrain_prebuilt=made_by)
        assert "2. Start {}. File >".format(start) in txt, (made_by, txt)
        assert ("BUT the terrain in this package was made by" in txt) == (made_by != "HEC-RAS 6.6")


@test
def test_prebuild_terrain_package_when_off_or_failed():
    need_osgeo()
    off, failed = _Fake(), _Fake()
    a = _package(off, "")
    assert not off.calls, "the pre-build must not run unless asked for"
    with mock.patch.object(he, "write_rasmap_terrain", side_effect=OSError("read-only")):
        b = _package(failed, "1")
    assert failed.calls
    for readme, readme2, man, names in (a, b):
        assert man["terrain_prebuilt"] is False and "terrain_built_with" not in man
        assert "2. Start HEC-RAS 6.6. File >" in readme and "BUT the terrain" not in readme
        assert "4. Make the terrain" in readme and "already built" not in readme + readme2
        assert [n for n in names if n.startswith("Terrain/")] == ["Terrain/" + RAW], names
