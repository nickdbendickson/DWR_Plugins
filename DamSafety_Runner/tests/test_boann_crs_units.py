"""Boann 12.5.0 (2026-12-07 CRS and units review): a case in feet or degrees stops before the run.

Boann reads a case's cell size and heights as metres. A grid whose coordinate system is in feet
or in degrees used to run and give a wrong flood whose GeoTIFFs said metres.

- boann_crs_unit_from_epsg_and_wkt: the unit of a coordinate system from its EPSG code (the
  registry's lists in crs_units.py) and from WKT 1 / WKT 2 text, the vertical part of a compound
  system not read; Crs.geographic follows the registry (EPSG:6318 yes, EPSG:4487 no).
- boann_run_stops_on_feet_or_degrees: `boann run` stops with a message that names the system and
  the remedy, before any result file is written, for a crs key and for a .prj beside the DEM;
  a metre system and a case with no crs run as before."""
import os
import shutil
import tempfile

from nd_breach_runner.core.metalflood import cli
from nd_breach_runner.core.metalflood import crs_units as cu
from nd_breach_runner.core.metalflood import outputs as o
from nd_breach_runner.core.metalflood.cases import valley_deck
from nd_breach_runner.tests.registry import Skip, test

GEOG = ('GEOGCS["NAD83",DATUM["North_American_Datum_1983",SPHEROID["GRS 1980",6378137,'
        '298.257222101]],PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]')
ND_FT = ('PROJCS["NAD83 / North Dakota North (ft)",' + GEOG + ',PROJECTION['
         '"Lambert_Conformal_Conic_2SP"],PARAMETER["false_easting",1968503.937],'
         'UNIT["foot",0.3048],AXIS["Easting",EAST],AXIS["Northing",NORTH]]')
UTM_M = ('PROJCS["NAD83 / UTM zone 14N",' + GEOG + ',PROJECTION["Transverse_Mercator"],'
         'PARAMETER["false_easting",500000],UNIT["metre",1],AXIS["Easting",EAST]]')
# metres across, US survey feet up: the horizontal unit is what the grid is laid out in
COMPOUND = ('COMPD_CS["UTM 14N + NAVD88 height (ftUS)",' + UTM_M + ',VERT_CS["NAVD88 height '
            '(ftUS)",VERT_DATUM["North American Vertical Datum 1988",2005],'
            'UNIT["US survey foot",0.3048006096012192],AXIS["Up",UP]]]')
WKT2_FT = ('PROJCRS["x",BASEGEOGCRS["NAD83",DATUM["d",ELLIPSOID["GRS 1980",6378137,298.257,'
           'LENGTHUNIT["metre",1]]],PRIMEM["Greenwich",0,ANGLEUNIT["degree",0.0174532925199433]]],'
           'CONVERSION["c",METHOD["Transverse Mercator"],PARAMETER["False easting",1640416.667,'
           'LENGTHUNIT["US survey foot",0.304800609601219]]],CS[Cartesian,2],AXIS["easting (X)",'
           'east],AXIS["northing (Y)",north],LENGTHUNIT["US survey foot",0.304800609601219]]')


@test
def boann_crs_unit_from_epsg_and_wkt():
    for code in (26914, 26913, 32614, 5070, 3857, 6344, 4487, 2759):
        assert cu.unit_problem(o.Crs(epsg=code)) == "", code
    for code in (2265, 2266, 2264, 3359, 6515, 32020, 2277):
        assert "not measure in metres" in cu.unit_problem(o.Crs(epsg=code)), code
    for code in (4326, 4269, 6318, 4979):
        c = o.Crs(epsg=code)
        assert c.geographic and "degrees" in cu.unit_problem(c), code
    assert not o.Crs(epsg=4487).geographic and not o.Crs(epsg=26914).geographic
    assert cu.unit_problem(o.Crs()) == "" and cu.unit_problem(None) == ""
    assert cu.wkt_linear_unit(ND_FT) == ("foot", 0.3048)
    assert cu.wkt_linear_unit(UTM_M) == ("metre", 1.0)
    assert cu.wkt_linear_unit(COMPOUND) == ("metre", 1.0)
    assert cu.wkt_linear_unit(WKT2_FT)[0] == "US survey foot"
    assert cu.wkt_linear_unit(GEOG) is None
    assert "foot (0.3048 m)" in cu.unit_problem(o.Crs(wkt=ND_FT))
    assert "US survey foot" in cu.unit_problem(o.Crs(wkt=WKT2_FT))
    assert cu.unit_problem(o.Crs(wkt=UTM_M)) == "" and cu.unit_problem(o.Crs(wkt=COMPOUND)) == ""
    assert "degrees" in cu.unit_problem(o.Crs(wkt=GEOG))
    # the WKT is read before the code: a .prj in feet that names a metre code still stops
    assert cu.unit_problem(o.Crs(epsg=26914, wkt=ND_FT))
    for code in (26914, 32614, 4326, 4269):
        assert cu.unit_problem(o.Crs(epsg=code, wkt=o.builtin_wkt(code))) == \
            cu.unit_problem(o.Crs(epsg=code))


def _need_cpu_build():
    from nd_breach_runner.core.metalflood import backends as mfb
    if mfb.prebuilt_available():
        return
    if os.name == "nt":
        raise Skip("the engine's CPU build is not made on Windows (a release ships it prebuilt)")
    if not mfb.find_compiler():
        raise Skip("no C++ compiler for the engine's CPU build")


def _stops(par, *words):
    try:
        cli.run(par, solver="fv", backend="cpu", quiet=True)
    except cli.CliError as e:
        msg = str(e)
        for w in words + ("Boann computes in metres", "Reproject"):
            assert w in msg, (w, msg)
        rdir = os.path.join(os.path.dirname(par), "results")
        assert not os.path.isdir(rdir) or not os.listdir(rdir), "stopped before any result"
        return
    raise AssertionError("ran: {}".format(par))


@test
def boann_run_stops_on_feet_or_degrees():
    tmp = tempfile.mkdtemp(prefix="boann_crs_units_")
    try:
        _stops(valley_deck(os.path.join(tmp, "ft"), sim_s=600.0, extra=["crs EPSG:2265"]),
               "EPSG:2265")
        _stops(valley_deck(os.path.join(tmp, "deg"), sim_s=600.0, extra=["crs 4326"]),
               "EPSG:4326", "degrees")
        p = valley_deck(os.path.join(tmp, "prj"), sim_s=600.0)
        with open(os.path.join(tmp, "prj", "run.dem.prj"), "w") as f:
            f.write(ND_FT)
        _stops(p, "foot (0.3048 m)", "run.dem.prj")
        # the stop comes before the solver's build, so the rest needs the CPU build
        _need_cpu_build()
        ok = valley_deck(os.path.join(tmp, "m"), sim_s=600.0, extra=["crs EPSG:26914"])
        cli.run(ok, solver="fv", backend="cpu", quiet=True)
        assert os.path.isfile(os.path.join(tmp, "m", "results", "run_peak_depth.tif"))
        none = valley_deck(os.path.join(tmp, "none"), sim_s=600.0)
        cli.run(none, solver="fv", backend="cpu", quiet=True)
        assert os.path.isfile(os.path.join(tmp, "none", "results", "run.max"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
