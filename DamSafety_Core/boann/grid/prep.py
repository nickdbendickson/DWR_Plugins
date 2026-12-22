"""`boann prep`: get a case's ground and culverts ready before a run (Boann 10.10.0).

    boann prep crest DEM OUT.tif --lines roads.geojson [--lines rail.geojson] --fine LIDAR
          [--keep-open paths.geojson] [--bridges points.geojson] [--max-raise 16.4]
        raise each model cell a road or rail line crosses to the highest fine-DEM ground in it
        (crest.py), so the embankments survive the cell size
    boann prep culverts DEM OUT.geojson --roads roads.geojson [--roads rail.geojson]
          (--channels lines.geojson | --min-area A) [--known culverts.geojson]
          [--fine LIDAR] [--crs EPSG:n]
        guess a culvert at every road / drainage crossing (crossings.py) and write the ONE
        shared culvert file: every row is a "guess:" box 3.9 x 3.0 ft (1.2 x 0.9 m),
        surveyed false, inverts the lowest ground near each end; a crossing within 246 ft
        (75 m) of a known culvert is dropped, and the known culverts are written first
    boann prep deck CULVERTS.geojson OUT.culvert [--origin X0 Y0]
        the shared culvert file as the deck's `culvertfile` (coordinates shifted by the origin)
    boann prep channels DEM OUT.geojson --guide route.geojson --fine LIDAR
          [--fine-origin X0 Y0] [--snap N] [--width-frac 0.5] [--min-width 1] [--max-width M]
        a width-aware channel file (thalweg.py, Boann 14.16.0): the guide line traced as a
        4-connected chain of deck cells (the diagonal steps through the side cell with the
        lower fine-DEM minimum), one vertex per cell centre with invert = the fine-DEM
        minimum and width = the width at half depth; run it with channel_dem thalweg.
        DEM, guide and output in the deck's coordinates (a fine DEM in a shifted frame:
        --fine-origin, the fine x = deck x + X0); elevations in metres
    boann prep check CULVERTS DEM [--origin X0 Y0]
        what the culverts (a .geojson or a .culvert file) would hit on that DEM before a run:
        ends off the grid, no cell under the soffit, overlapping ends, inverts above the ground

All of it is optional and none of it runs inside a flood: a case models exactly the ground and
the culvert file it is given. Vector inputs are GeoJSON in the DEM's coordinates.

Units: US by default (--units us): sizes, inverts, raises and messages in feet, drainage areas
in square miles, and the shared culvert file carries span_ft / rise_ft / invert_up_ft ...;
--units si gives metres and km2 (span_m ...). Either file is read back by deck and check.
Distances on the ground follow the DEM's CRS unit (a US-foot CRS is handled), and a DEM's
elevations are taken in its CRS's linear unit unless --z-unit says otherwise. The deck's
.culvert file and the engine stay in metres.
"""
import argparse
import sys
import warnings

import numpy as np

from . import crest as C
from . import crossings as X


UNIT = {"us": ("ft", X.FT, "mi2", 2589988.110336), "si": ("m", 1.0, "km2", 1e6)}


def _len(v_m, units):
    """A length in metres as text in the chosen units."""
    sfx, f = UNIT[units][:2]
    return "{:.2f} {}".format(v_m / f, sfx)


def _crs_unit_m(wkt):
    """Metres per unit of a projected CRS (1.0 when unknown or geographic)."""
    if not wkt:
        return 1.0
    try:
        from osgeo import osr
        s = osr.SpatialReference()
        s.ImportFromWkt(wkt)
        return 1.0 if s.IsGeographic() else float(s.GetLinearUnits() or 1.0)
    except Exception:                                               # noqa - fall back to metres
        return 1.0


def _z_to_m(flag, wkt):
    """Elevation unit to metres: --z-unit ft|m when given, else the CRS's linear unit (feet
    for a foot CRS, metres otherwise)."""
    if flag == "ft":
        return X.FT
    if flag == "m":
        return 1.0
    h = _crs_unit_m(wkt)
    return h if abs(h - X.FT) < 1e-5 else 1.0


def _raster_wkt(path):
    # never gdal.UseExceptions() (it switches GDAL for the whole process): gdalsafe raises in
    # both modes (Boann 14.1.0)
    from . import gdalsafe as GS
    return GS.open_raster(path).GetProjection()


def _read_dem(path):
    """(z float64 with NaN for no data, x0 top-left x, y0 top-left y, dx, wkt)."""
    from . import gdalsafe as GS
    ds = GS.open_raster(path)
    gt = ds.GetGeoTransform()
    if abs(gt[2]) > 0 or abs(gt[4]) > 0 or abs(abs(gt[1]) - abs(gt[5])) > 1e-9 * abs(gt[1]):
        raise ValueError("{}: the DEM must be north-up with square cells".format(path))
    b = GS.band(ds, path)
    z = GS.call("reading {}".format(path), b.ReadAsArray).astype(np.float64)
    nd = b.GetNoDataValue()
    if nd is not None:
        z[z == nd] = np.nan
    z[z < -1000] = np.nan
    return z, gt[0], gt[3], abs(gt[1]), ds.GetProjection()


def _lines(paths):
    out = []
    for p in paths or []:
        out.extend(C.read_lines(p))
    return out


def _parser():
    p = argparse.ArgumentParser(prog="boann prep", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="what")

    def units(q):
        q.add_argument("--units", choices=("us", "si"), default="us",
                       help="us (default): feet and square miles; si: metres and km2")
    c = sub.add_parser("crest", help="burn road / rail crests into a DEM")
    c.add_argument("dem")
    c.add_argument("out")
    c.add_argument("--lines", action="append", required=True, help="GeoJSON road / rail lines")
    c.add_argument("--fine", required=True, help="a 2 m or finer DEM (any CRS GDAL reads)")
    c.add_argument("--keep-open", action="append", help="GeoJSON lines left unburned (channels "
                   "crossed on a bridge or culvert)")
    c.add_argument("--bridges", action="append", help="GeoJSON points left unburned "
                   "(radius_m property = half the span)")
    c.add_argument("--max-raise", type=float, help="largest raise, in --units (default "
                   "{:.1f} ft / {:g} m)".format(C.MAX_RAISE_M / X.FT, C.MAX_RAISE_M))
    c.add_argument("--z-unit", choices=("ft", "m"), help="the DEM's elevation unit (default: "
                   "its CRS's linear unit)")
    c.add_argument("--fine-z-unit", choices=("ft", "m"), help="the fine DEM's elevation unit "
                   "(default: its CRS's linear unit)")
    units(c)
    g = sub.add_parser("culverts", help="guess culverts at road / drainage crossings")
    g.add_argument("dem")
    g.add_argument("out")
    g.add_argument("--roads", action="append", required=True,
                   help="GeoJSON road (or rail) lines; repeat for more files")
    g.add_argument("--channels", action="append", help="GeoJSON drainage lines")
    g.add_argument("--min-area", type=float, help="without --channels: drainage lines are "
                   "the cells draining this much (square miles; km2 with --units si)")
    g.add_argument("--min-area-km2", type=float, help=argparse.SUPPRESS)
    g.add_argument("--known", help="a culvert GeoJSON of known culverts: crossings within "
                   "{:.0f} ft ({:g} m) of one are dropped, and they are written first".format(
                       X.MATCH_M / X.FT, X.MATCH_M))
    g.add_argument("--fine", help="a finer DEM for the inverts, same CRS (default the DEM)")
    g.add_argument("--z-unit", choices=("ft", "m"), help="the DEM's elevation unit (default: "
                   "its CRS's linear unit)")
    g.add_argument("--fine-z-unit", choices=("ft", "m"))
    g.add_argument("--crs", help="recorded in the file (default: the DEM's EPSG code if any)")
    units(g)
    d = sub.add_parser("deck", help="the shared culvert file as a deck's culvertfile")
    d.add_argument("geojson")
    d.add_argument("out")
    d.add_argument("--origin", nargs=2, type=float, default=(0.0, 0.0), metavar=("X0", "Y0"))
    t = sub.add_parser("channels", help="a thalweg channelfile (channel_dem thalweg) from a "
                       "fine DEM along guide lines")
    t.add_argument("dem", help="the deck's DEM")
    t.add_argument("out", help="the channel file to write (GeoJSON)")
    t.add_argument("--guide", action="append", required=True,
                   help="GeoJSON guide lines in the deck's coordinates; repeat for more files")
    t.add_argument("--fine", required=True, help="the finer DEM (e.g. 1 m lidar), north-up")
    t.add_argument("--fine-origin", nargs=2, type=float, default=(0.0, 0.0),
                   metavar=("X0", "Y0"), help="the fine DEM's coordinates are the deck's plus "
                   "this (default 0 0)")
    t.add_argument("--snap", type=int, default=0, help="re-trace the cheapest 4-connected path "
                   "on the fine minimum within N cells of the guide (default 0: follow it)")
    t.add_argument("--width-frac", type=float, default=0.5, help="the width is measured this "
                   "far from the cell minimum up to its mean (default 0.5: half depth)")
    t.add_argument("--min-width", type=float, default=1.0, help="m (default 1)")
    t.add_argument("--max-width", type=float, help="m (default and at most 0.9 of the cell)")
    t.add_argument("--z-unit", choices=("ft", "m"), help="the deck DEM's elevation unit")
    t.add_argument("--fine-z-unit", choices=("ft", "m"), help="the fine DEM's elevation unit")
    k = sub.add_parser("check", help="what a culvert file would hit on a DEM")
    k.add_argument("culverts", help=".geojson (shared file) or .culvert (deck file)")
    k.add_argument("dem")
    k.add_argument("--origin", nargs=2, type=float, default=(0.0, 0.0), metavar=("X0", "Y0"),
                   help="the deck origin a .culvert file's coordinates are relative to")
    k.add_argument("--z-unit", choices=("ft", "m"), help="the DEM's elevation unit (default: "
                   "its CRS's linear unit)")
    units(k)
    return p


def _epsg(wkt):
    if not wkt:
        return None
    try:
        from osgeo import osr
        s = osr.SpatialReference()
        s.ImportFromWkt(wkt)
        s.AutoIdentifyEPSG()
        code = s.GetAuthorityCode(None)
        return "EPSG:{}".format(code) if code else None
    except Exception:                                               # noqa - a label only
        return None


def cmd_crest(a, say):
    f = UNIT[a.units][1]
    max_raise_m = C.MAX_RAISE_M if a.max_raise is None else a.max_raise * f
    st = C.burn_file(a.dem, a.out, _lines(a.lines), a.fine,
                     paths=_lines(a.keep_open), points=sum(
                         (C.read_points(p) for p in a.bridges or []), []),
                     z_to_m=_z_to_m(a.z_unit, _raster_wkt(a.dem)),
                     fine_z_to_m=_z_to_m(a.fine_z_unit, _raster_wkt(a.fine)),
                     max_raise_m=max_raise_m)
    if st.get("skipped"):
        say("crest burn skipped: cells are {}, finer than {}".format(
            _len(st["cell_m"], a.units), _len(C.MIN_CELL_M, a.units)))
    else:
        say("crest burn: {:,} of {:,} line cells raised (mean {}, max {}); {:,} kept open, "
            "{:,} over the raise limit of {}, {:,} without fine ground".format(
                st["raised"], st["line_cells"], _len(st["mean_raise_m"], a.units),
                _len(st["max_raise_m"], a.units), st["kept_open"], st["skipped_over_max"],
                _len(max_raise_m, a.units), st["fine_missing"]))
    say("wrote " + a.out)
    return 0


def cmd_culverts(a, say):
    z, x0, y0, dx, wkt = _read_dem(a.dem)
    h = _crs_unit_m(wkt)                    # metres per CRS unit: ground distances scale by it
    asfx, af = UNIT[a.units][2:]
    roads = _lines(a.roads)
    area_m2 = (a.min_area * af if a.min_area is not None else
               a.min_area_km2 * 1e6 if a.min_area_km2 is not None else None)
    if a.channels:
        chans = _lines(a.channels)
    elif area_m2:
        chans = X.channels_from_dem(z, x0, y0, dx, area_m2 / (h * h))
        say("{:,} drainage lines from the DEM (>= {:g} {})".format(len(chans), area_m2 / af,
                                                                 asfx))
    else:
        raise ValueError("give --channels or --min-area")
    rows = X.guess_crossings(roads, chans, length_m=X.GUESS_LENGTH_M / h)
    rows, merged = X.merge_close(rows, max(3.0 * dx, X.GUESS_LENGTH_M / h))
    known = X.read_geojson(a.known) if a.known else []
    rows, dropped = X.drop_near(rows, [r["line"] for r in known], X.MATCH_M / h)
    if a.fine:
        fz, fx0, fy0, fdx, fwkt = _read_dem(a.fine)
        fz = fz * _z_to_m(a.fine_z_unit, fwkt)
    else:
        fz, fx0, fy0, fdx = z * _z_to_m(a.z_unit, wkt), x0, y0, dx
    for r in rows:
        r["barrel_line"] = X.burn_line(r, X.BURN_MARGIN_M / h, h)
    for n in X.set_inverts(rows, fz, fx0, fy0, fdx, crs_unit_m=h):
        say("note: " + n)
    out_rows = []
    for r in known:                       # as given; keys already in the shared-file form
        out_rows.append({"name": r.get("name"), "shape": r.get("shape"),
                         "width_m": r.get("span_m"), "height_m": r.get("rise_m"),
                         "barrels": r.get("barrels"), "n": r.get("n"),
                         "invert_up_m": r.get("invert_up_m"),
                         "invert_dn_m": r.get("invert_dn_m"), "barrel_len_m": r.get("length_m"),
                         "source": r.get("source") or "known", "surveyed": r.get("surveyed"),
                         "note": r.get("note"), "barrel_line": r["line"]})
    X.write_geojson(a.out, out_rows + rows, crs=a.crs or _epsg(wkt), units=a.units)
    say("{:,} road / drainage crossings guessed ({:,} merged as the same crossing, {:,} dropped "
        "near a known culvert); {:,} known culverts kept".format(len(rows), len(merged),
                                                                  len(dropped), len(known)))
    size = "{} x {}".format(_len(X.GUESS_SPAN_M, a.units), _len(X.GUESS_RISE_M, a.units))
    say("every guess is a {} box named 'guess: ...' with surveyed false: size them before "
        "relying on them".format(size))
    say("sizes and inverts are in {} in the file".format(
        "feet" if a.units == "us" else "metres"))
    say("wrote " + a.out)
    return 0


def cmd_deck(a, say):
    sp = X.specs(X.read_geojson(a.geojson))
    X.write_culvert_file(a.out, sp, a.origin[0], a.origin[1])
    say("wrote {} ({:,} culverts)".format(a.out, len(sp)))
    return 0


def _fine_window(path, bounds, origin):
    """(array metres-unscaled with NaN no data, x0, ytop, dx) of the fine DEM over bounds
    (xmin, ymin, xmax, ymax in the deck's coordinates), shifted back to the deck's frame."""
    from . import gdalsafe as GS
    ds = GS.open_raster(path)
    gt = ds.GetGeoTransform()
    if abs(gt[2]) > 0 or abs(gt[4]) > 0 or gt[5] >= 0 or abs(abs(gt[1]) - abs(gt[5])) >             1e-9 * abs(gt[1]):
        raise ValueError("{}: the fine DEM must be north-up with square cells".format(path))
    fdx = gt[1]
    ox, oy = origin
    xmin, ymin, xmax, ymax = bounds
    i0 = max(int(np.floor((xmin + ox - gt[0]) / fdx)), 0)
    i1 = min(int(np.ceil((xmax + ox - gt[0]) / fdx)), ds.RasterXSize)
    j0 = max(int(np.floor((gt[3] - (ymax + oy)) / fdx)), 0)
    j1 = min(int(np.ceil((gt[3] - (ymin + oy)) / fdx)), ds.RasterYSize)
    if i1 <= i0 or j1 <= j0:
        raise ValueError("{}: the fine DEM does not cover the guide lines".format(path))
    b = GS.band(ds, path)
    a = GS.call("reading {}".format(path), b.ReadAsArray, i0, j0, i1 - i0, j1 - j0)
    a = a.astype(np.float64)
    nd = b.GetNoDataValue()
    if nd is not None:
        a[a == nd] = np.nan
    a[a < -1000] = np.nan
    return a, gt[0] + i0 * fdx - ox, gt[3] - j0 * fdx - oy, fdx, ds.GetProjection()


def cmd_channels(a, say):
    import json
    from . import thalweg as T
    z, x0, y0, dx, wkt = _read_dem(a.dem)
    z = z * _z_to_m(a.z_unit, wkt)
    grid = T.Grid(z, x0, y0, dx)
    guides, names = [], []
    for p in a.guide:
        with open(p, encoding="utf-8-sig") as f:
            gj = json.load(f)
        feats = gj.get("features") if gj.get("type") == "FeatureCollection" else [gj]
        for i, ft in enumerate(feats or []):
            g = ft.get("geometry") if ft.get("type") == "Feature" else ft
            nm = str(((ft.get("properties") or {}).get("name")) or "thalweg{}".format(
                len(guides) + 1))
            parts = ([g["coordinates"]] if g and g.get("type") == "LineString" else
                     list(g["coordinates"]) if g and g.get("type") == "MultiLineString" else [])
            for j, part in enumerate(parts):
                guides.append([tuple(map(float, q[:2])) for q in part])
                names.append(nm if len(parts) == 1 else "{}_{}".format(nm, j + 1))
    if not guides:
        raise ValueError("no guide lines in " + ", ".join(a.guide))
    allxy = np.array([q for g in guides for q in g])
    m = (a.snap + 2) * dx
    bounds = (allxy[:, 0].min() - m, allxy[:, 1].min() - m, allxy[:, 0].max() + m,
              allxy[:, 1].max() + m)
    fa, fx0, fy0, fdx, fwkt = _fine_window(a.fine, bounds, a.fine_origin)
    fa = fa * _z_to_m(a.fine_z_unit, fwkt)
    if fdx >= dx:
        raise ValueError("the fine DEM ({:g}) must be finer than the deck DEM ({:g})".format(
            fdx, dx))
    fc, summ = T.build(guides, grid, T.Fine(fa, fx0, fy0, fdx), snap=a.snap,
                       width_frac=a.width_frac, min_width=a.min_width, max_width=a.max_width,
                       names=names)
    T.write(a.out, fc)
    for s_ in summ:
        say("{name}: {cells} cells".format(**s_) + ("" if "connectors" not in s_ else
            " ({connectors} corner connectors), width median {width_median_m} m, cut below the "
            "DEM median {cut_median_m} m{nf}".format(nf="" if not s_["no_fine_cells"] else
                                                      ", {} cells without fine data".format(
                                                          s_["no_fine_cells"]), **s_)))
    say("wrote {} ({} line(s)); deck: channelfile <it> and channel_dem thalweg".format(
        a.out, len(fc["features"])))
    return 0


def cmd_check(a, say):
    from ..hydro import bc9
    from ..hydro import culvert as CV
    z, x0, y0, dx, wkt = _read_dem(a.dem)
    z = z * _z_to_m(a.z_unit, wkt)          # checked in metres, as the engine runs
    h = _crs_unit_m(wkt)                    # a foot CRS: the grid and the culverts in metres
    ny, nx = z.shape
    ox, oy = a.origin
    valid = np.isfinite(z)
    grid = bc9.Grid(nx, ny, dx * h, (x0 - ox) * h, (y0 - ny * dx - oy) * h, valid)
    if a.culverts.lower().endswith((".geojson", ".json")):
        cs = []
        for sp in X.specs(X.read_geojson(a.culverts)):
            cs.append(CV.Culvert(sp["name"], (sp["up"][0] - ox) * h, (sp["up"][1] - oy) * h,
                                 (sp["dn"][0] - ox) * h, (sp["dn"][1] - oy) * h, sp["shape"],
                                 sp["span"],
                                 sp["rise"], sp["inv_up"], sp["inv_dn"],
                                 barrels=sp["barrels"], n=sp["n"], length=sp["length"]))
    else:
        cs = CV.read_culverts(a.culverts)
    st = CV.Settings()
    probs = X.check(cs, grid, np.where(valid, z, 1e9), st.coupling, st.depth_for, st.sense_for,
                    units=a.units)
    for name, kind, text in probs:
        say("{}: culvert {}: {}".format(kind.upper(), name, text))
    ne = sum(1 for p in probs if p[1] == "error")
    say("{:,} culverts checked: {} error(s), {} warning(s)".format(len(cs), ne, len(probs) - ne))
    return 1 if ne else 0


_GDAL_WARNED = "hasWarnedAboutUserHasNotSpecifiedIfUsingExceptions"   # osgeo's (GDAL 3.8)


def main(argv, say=print):
    a = _parser().parse_args(argv)
    if not a.what:
        _parser().print_help()
        return 2
    # GDAL 3.7+ warns, once per process, that the exception mode was never chosen. Boann leaves
    # the mode to the process (it is process-wide) and works in both, so here the warning says
    # nothing; it is hidden, and GDAL's once-only flag is put back so the host still gets it.
    try:
        from osgeo import gdal
        warned = hasattr(gdal, _GDAL_WARNED)
    except ImportError:
        gdal, warned = None, True
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", r"Neither (gdal|ogr|osr)\.UseExceptions\(\)",
                                    FutureWarning)
            return {"crest": cmd_crest, "culverts": cmd_culverts, "deck": cmd_deck,
                    "channels": cmd_channels, "check": cmd_check}[a.what](a, say)
    except (ValueError, OSError, RuntimeError) as e:
        print("ERROR: {}".format(e), file=sys.stderr)
        return 1
    finally:
        if not warned and hasattr(gdal, _GDAL_WARNED):
            delattr(gdal, _GDAL_WARNED)


if __name__ == "__main__":                                          # pragma: no cover
    sys.exit(main(sys.argv[1:]))

