"""`boann prep`: get a case's ground and culverts ready before a run (Boann 10.10.0).

    boann prep crest DEM OUT.tif --lines roads.geojson [--lines rail.geojson] --fine LIDAR
          [--keep-open paths.geojson] [--bridges points.geojson] [--max-raise 5]
        raise each model cell a road or rail line crosses to the highest fine-DEM ground in it
        (crest.py), so the embankments survive the cell size
    boann prep culverts DEM OUT.geojson --roads roads.geojson [--roads rail.geojson]
          (--channels lines.geojson | --min-area-km2 A) [--known culverts.geojson]
          [--fine LIDAR] [--crs EPSG:n]
        guess a culvert at every road / drainage crossing (crossings.py) and write the ONE
        shared culvert file: every row is a "guess:" box 1.2 x 0.9 m, surveyed false, inverts
        the lowest ground near each end; a crossing within 75 m of a known culvert is dropped,
        and the known culverts are written first
    boann prep deck CULVERTS.geojson OUT.culvert [--origin X0 Y0]
        the shared culvert file as the deck's `culvertfile` (coordinates shifted by the origin)
    boann prep check CULVERTS DEM [--origin X0 Y0]
        what the culverts (a .geojson or a .culvert file) would hit on that DEM before a run:
        ends off the grid, no cell under the soffit, overlapping ends, inverts above the ground

All of it is optional and none of it runs inside a flood: a case models exactly the ground and
the culvert file it is given. Vector inputs are GeoJSON in the DEM's coordinates.
"""
import argparse
import sys

import numpy as np

from . import crest as C
from . import crossings as X


def _read_dem(path):
    """(z float64 with NaN for no data, x0 top-left x, y0 top-left y, dx, wkt)."""
    from osgeo import gdal
    gdal.UseExceptions()
    ds = gdal.Open(path)
    gt = ds.GetGeoTransform()
    if abs(gt[2]) > 0 or abs(gt[4]) > 0 or abs(abs(gt[1]) - abs(gt[5])) > 1e-9 * abs(gt[1]):
        raise ValueError("{}: the DEM must be north-up with square cells".format(path))
    b = ds.GetRasterBand(1)
    z = b.ReadAsArray().astype(np.float64)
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
    c = sub.add_parser("crest", help="burn road / rail crests into a DEM")
    c.add_argument("dem")
    c.add_argument("out")
    c.add_argument("--lines", action="append", required=True, help="GeoJSON road / rail lines")
    c.add_argument("--fine", required=True, help="a 2 m or finer DEM (any CRS GDAL reads)")
    c.add_argument("--keep-open", action="append", help="GeoJSON lines left unburned (channels "
                   "crossed on a bridge or culvert)")
    c.add_argument("--bridges", action="append", help="GeoJSON points left unburned "
                   "(radius_m property = half the span)")
    c.add_argument("--max-raise", type=float, default=C.MAX_RAISE_M)
    c.add_argument("--z-to-m", type=float, default=1.0, help="DEM elevation unit in metres")
    c.add_argument("--fine-z-to-m", type=float, default=1.0)
    g = sub.add_parser("culverts", help="guess culverts at road / drainage crossings")
    g.add_argument("dem")
    g.add_argument("out")
    g.add_argument("--roads", action="append", required=True,
                   help="GeoJSON road (or rail) lines; repeat for more files")
    g.add_argument("--channels", action="append", help="GeoJSON drainage lines")
    g.add_argument("--min-area-km2", type=float,
                   help="without --channels: drainage lines are the cells draining this much")
    g.add_argument("--known", help="a culvert GeoJSON of known culverts: crossings within "
                   "{:g} m of one are dropped, and they are written first".format(X.MATCH_M))
    g.add_argument("--fine", help="a finer DEM for the inverts (default the DEM itself)")
    g.add_argument("--crs", help="recorded in the file (default: the DEM's EPSG code if any)")
    d = sub.add_parser("deck", help="the shared culvert file as a deck's culvertfile")
    d.add_argument("geojson")
    d.add_argument("out")
    d.add_argument("--origin", nargs=2, type=float, default=(0.0, 0.0), metavar=("X0", "Y0"))
    k = sub.add_parser("check", help="what a culvert file would hit on a DEM")
    k.add_argument("culverts", help=".geojson (shared file) or .culvert (deck file)")
    k.add_argument("dem")
    k.add_argument("--origin", nargs=2, type=float, default=(0.0, 0.0), metavar=("X0", "Y0"),
                   help="the deck origin a .culvert file's coordinates are relative to")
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
    st = C.burn_file(a.dem, a.out, _lines(a.lines), a.fine,
                     paths=_lines(a.keep_open), points=sum(
                         (C.read_points(p) for p in a.bridges or []), []),
                     z_to_m=a.z_to_m, fine_z_to_m=a.fine_z_to_m, max_raise_m=a.max_raise)
    if st.get("skipped"):
        say("crest burn skipped: " + st["skipped"])
    else:
        say("crest burn: {raised:,} of {line_cells:,} line cells raised (mean {mean_raise_m:.2f} "
            "m, max {max_raise_m:.2f} m); {kept_open:,} kept open, {skipped_over_max:,} over the "
            "raise limit, {fine_missing:,} without fine ground".format(**st))
    say("wrote " + a.out)
    return 0


def cmd_culverts(a, say):
    z, x0, y0, dx, wkt = _read_dem(a.dem)
    roads = _lines(a.roads)
    if a.channels:
        chans = _lines(a.channels)
    elif a.min_area_km2:
        chans = X.channels_from_dem(z, x0, y0, dx, a.min_area_km2 * 1e6)
        say("{:,} drainage lines from the DEM (>= {:g} km2)".format(len(chans), a.min_area_km2))
    else:
        raise ValueError("give --channels or --min-area-km2")
    rows = X.guess_crossings(roads, chans)
    rows, merged = X.merge_close(rows, max(3.0 * dx, X.GUESS_LENGTH_M))
    known = X.read_geojson(a.known) if a.known else []
    rows, dropped = X.drop_near(rows, [r["line"] for r in known])
    if a.fine:
        fz, fx0, fy0, fdx, _w = _read_dem(a.fine)
    else:
        fz, fx0, fy0, fdx = z, x0, y0, dx
    for n in X.set_inverts(rows, fz, fx0, fy0, fdx):
        say("note: " + n)
    for r in rows:
        r["barrel_line"] = X.burn_line(r)
    out_rows = []
    for r in known:                       # as given; keys already in the shared-file form
        out_rows.append({"name": r.get("name"), "shape": r.get("shape"),
                         "width_m": r.get("span_m"), "height_m": r.get("rise_m"),
                         "barrels": r.get("barrels"), "n": r.get("n"),
                         "invert_up_m": r.get("invert_up_m"),
                         "invert_dn_m": r.get("invert_dn_m"), "barrel_len_m": r.get("length_m"),
                         "source": r.get("source") or "known", "surveyed": r.get("surveyed"),
                         "note": r.get("note"), "barrel_line": r["line"]})
    X.write_geojson(a.out, out_rows + rows, crs=a.crs or _epsg(wkt))
    say("{:,} road / drainage crossings guessed ({:,} merged as the same crossing, {:,} dropped "
        "near a known culvert); {:,} known culverts kept".format(len(rows), len(merged),
                                                                  len(dropped), len(known)))
    say("every guess is a 1.2 x 0.9 m box named 'guess: ...' with surveyed false: size them "
        "before relying on them")
    say("wrote " + a.out)
    return 0


def cmd_deck(a, say):
    sp = X.specs(X.read_geojson(a.geojson))
    X.write_culvert_file(a.out, sp, a.origin[0], a.origin[1])
    say("wrote {} ({:,} culverts)".format(a.out, len(sp)))
    return 0


def cmd_check(a, say):
    from ..hydro import bc9
    from ..hydro import culvert as CV
    z, x0, y0, dx, _w = _read_dem(a.dem)
    ny, nx = z.shape
    ox, oy = a.origin
    valid = np.isfinite(z)
    grid = bc9.Grid(nx, ny, dx, x0 - ox, y0 - ny * dx - oy, valid)
    if a.culverts.lower().endswith((".geojson", ".json")):
        cs = []
        for sp in X.specs(X.read_geojson(a.culverts)):
            cs.append(CV.Culvert(sp["name"], sp["up"][0] - ox, sp["up"][1] - oy,
                                 sp["dn"][0] - ox, sp["dn"][1] - oy, sp["shape"], sp["span"],
                                 sp["rise"], sp["inv_up"], sp["inv_dn"],
                                 barrels=sp["barrels"], n=sp["n"], length=sp["length"]))
    else:
        cs = CV.read_culverts(a.culverts)
    st = CV.Settings()
    probs = X.check(cs, grid, np.where(valid, z, 1e9), st.coupling, st.depth_for, st.sense_for)
    for name, kind, text in probs:
        say("{}: culvert {}: {}".format(kind.upper(), name, text))
    ne = sum(1 for p in probs if p[1] == "error")
    say("{:,} culverts checked: {} error(s), {} warning(s)".format(len(cs), ne, len(probs) - ne))
    return 1 if ne else 0


def main(argv, say=print):
    a = _parser().parse_args(argv)
    if not a.what:
        _parser().print_help()
        return 2
    try:
        return {"crest": cmd_crest, "culverts": cmd_culverts, "deck": cmd_deck,
                "check": cmd_check}[a.what](a, say)
    except (ValueError, OSError, RuntimeError) as e:
        print("ERROR: {}".format(e), file=sys.stderr)
        return 1


if __name__ == "__main__":                                          # pragma: no cover
    sys.exit(main(sys.argv[1:]))

