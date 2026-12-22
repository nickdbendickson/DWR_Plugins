"""core/hecras_package.prebuild_terrain: the opt-in terrain made at export
(NDBREACH_HECRAS_PREBUILD_TERRAIN=1).

RasProcess.exe is faked, so these run on any OS without HEC-RAS; the two package tests need GDAL.
What must hold: success only when Terrain.hdf is built AND registered, and after any failure the
package is the raw DEM with the manual README steps, with nothing half-made left behind."""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from unittest import mock

from nd_breach_runner.core import hecras_engine as he
from nd_breach_runner.core import hecras_model as hm
from nd_breach_runner.core import hecras_package as hp
from nd_breach_runner.core import hecras_windows as hw
from nd_breach_runner.tests.registry import need_osgeo, test

RASMAP = ('<RASMapper>\r\n  <Version>2.0.0</Version>\r\n  <Terrains />\r\n'
          '  <Units>English Units</Units>\r\n</RASMapper>\r\n')
RAW = "SYN_1 Terrain.tif"
MADE = ("Terrain.hdf", "Terrain.vrt", "Terrain." + RAW)      # what RasProcess 7.0.2 writes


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

    def __init__(self, files=MADE, error=None, data=b"terrain", rc=0):
        self.files, self.error, self.data, self.rc, self.calls = files, error, data, rc, []

    def __call__(self, args, **kw):
        self.calls.append((args, kw))
        out = [a for a in args if a.startswith("out=")][0][len("out="):]
        self.dir_mode = os.stat(os.path.dirname(out)).st_mode
        for fn in self.files:
            with open(os.path.join(os.path.dirname(out), fn), "wb") as f:
                f.write(self.data)
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(args, self.rc)


def _prebuild(folder, fake, **k):
    log = []
    with mock.patch.object(hw, "_popen_run", fake):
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
        # a wrong setting must not fall back to another HEC-RAS version's RasProcess
        with mock.patch.dict(os.environ, {"NDBREACH_RASPROCESS": folder}):
            fake = _Fake()
            ok, log = _prebuild(folder, fake)
            assert ok == "" and not fake.calls and "is not a file" in log, log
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
        ok, log = _prebuild(folder, _Fake(files=("Terrain.hdf",)))
        assert ok == "" and "still holds Terrain/Terrain.hdf" in log, log
        assert "raw DEM only" not in log, log


@test
def test_prebuild_terrain_real_process_with_an_error_code():
    with _pkg() as folder:                 # python has no script 'CreateTerrain': exit code 2
        log = []
        with mock.patch.dict(os.environ, {"NDBREACH_RASPROCESS": sys.executable}):
            assert hp.prebuild_terrain(folder, None, log=log.append) == ""
        assert "exit code 2" in "\n".join(log), log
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
        with mock.patch.object(hp.os.path, "isdir", lambda p: True):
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
    """build_package on test_hecras_p0's synthetic run: (WINDOWS_README, README_HECRAS,
    manifest, zip names)."""
    from nd_breach_runner.tests import test_hecras_p0 as p0
    d = tempfile.mkdtemp()
    try:
        p0._run(d)
        with _rasprocess(d), mock.patch.object(hw, "_popen_run", fake), \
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
    readme, readme2, man, names = _package(_Fake(), "1")
    assert man["terrain_prebuilt"] is True and "Terrain/Terrain.hdf" in names
    assert man["terrain_built_with"] == "HEC-RAS"
    assert "made by HEC-RAS)" in readme and "made by HEC-RAS)" in readme2
    assert "The terrain is already built" in readme
    steps = readme2.split(hm.README_STEPS_HEADING)[1]
    assert steps.index("skip steps 2 and 3") < steps.index("1. Open"), steps[:400]
    assert "2. RAS Mapper: *Project > Create a New RAS Terrain*" in steps
    assert "3. Right-click the geometry > *Manage Geometry Associations*" in steps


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
        assert "4. Make the terrain" in readme and "already built" not in readme + readme2
        assert [n for n in names if n.startswith("Terrain/")] == ["Terrain/" + RAW], names
