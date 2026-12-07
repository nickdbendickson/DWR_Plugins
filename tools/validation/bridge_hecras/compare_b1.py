"""Compare HEC-RAS 1D steady (B1Bridge.p0N.hdf) with Boann (boann_b1.json) on the B1 bridge
channel. Usage:  python compare_b1.py HECRAS_FOLDER boann_b1.json OUTDIR
Reads the plan HDFs with h5py, or with GDAL's HDF5 driver when h5py is missing (then the
cross-section order is taken as the geometry file's order). Writes OUTDIR/COMPARE.md,
compare_b1.csv, hdf_tree_p02.txt and copies the compute messages."""
import csv, glob, json, os, shutil, sys

WS_PATH = "Results/Steady/Output/Output Blocks/Base Output/Steady Profiles/Cross Sections/Water Surface"
XS_ATTR = "Geometry/Cross Sections/Attributes"
PLANS = [("p01", "Open"), ("p02", "Matched"), ("p03", "HECdef"), ("p04", "HECpw")]
L = 200.0
POINTS = [("x0 inflow cell", 0.0), ("x85 15 m up", 85.0), ("x98 2 m up", 98.0),
          ("x102 2 m down", 102.0), ("x115 15 m down", 115.0)]


def read_plan(path, tree_out=None):
    try:
        import h5py
        with h5py.File(path, "r") as f:
            if tree_out:
                with open(tree_out, "w") as t:
                    def show(n, o):          # returns None: h5py stops at a non-None
                        t.write("{} {}\n".format(n, getattr(o, "shape", "")))
                    f.visititems(show)
            ws = f[WS_PATH][()]
            rs = None
            if XS_ATTR in f:
                a = f[XS_ATTR][()]
                rs = [float(r["RS"].decode().strip().rstrip("*")) for r in a]
            return ws, rs
    except ImportError:
        pass
    from osgeo import gdal
    ds = gdal.Open('HDF5:"{}"://{}'.format(path, WS_PATH))
    if ds is None:
        raise SystemExit("cannot read {} (no h5py, GDAL HDF5 failed)".format(path))
    return ds.ReadAsArray(), None


def main():
    hec, bjson, out = sys.argv[1], sys.argv[2], sys.argv[3]
    os.makedirs(out, exist_ok=True)
    b = json.load(open(bjson))
    stations = b["stations_x_m"]
    profiles = b["profiles"]
    xs_x = sorted(stations)                 # geometry file order (upstream first)
    rows, md = [], ["# B1 bridge: HEC-RAS 1D steady vs Boann", "",
                    "Water level (m, bed 0). Boann at {} m cells, final state after 2400 s."
                    .format(b["dx_m"]), ""]
    hecws = {}
    for p, label in PLANS:
        path = os.path.join(hec, "B1Bridge.{}.hdf".format(p))
        if not os.path.exists(path):
            md.append("- {} ({}): no results file {}".format(p, label, path))
            continue
        ws, rs = read_plan(path, os.path.join(out, "hdf_tree_{}.txt".format(p))
                           if p == "p02" else None)
        xs = [L - r for r in rs] if rs else xs_x
        hecws[label] = {x: ws[:, i] for i, x in enumerate(xs)}
        for m in glob.glob(os.path.join(hec, "B1Bridge.{}.comp*sg*".format(p))):
            shutil.copy(m, out)
    engines = sorted({k.rsplit("_", 1)[0] for k in b["runs"]})
    hdr = ["profile", "q", "tail", "point", "x"] + ["hec_" + l for l in hecws] + \
          ["boann_{}_{}".format(e, s) for e in engines for s in ("open", "bridge")]
    for i, pr in enumerate(profiles):
        for name, x in POINTS:
            r = ["Q{:g}T{:g}".format(pr["q"], 10 * pr["tail"]), pr["q"], pr["tail"], name, x]
            r += [round(float(hecws[l][x][i]), 4) if x in hecws[l] else "" for l in hecws]
            j = stations.index(x)
            for e in engines:
                for s in ("open", "bridge"):
                    run = b["runs"].get("{}_{}".format(e, s), [None] * len(profiles))[i]
                    r.append(round(run["level"][j], 4) if run else "")
            rows.append(r)
    with open(os.path.join(out, "compare_b1.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(hdr)
        w.writerows(rows)
    # headline table: level 2 m upstream of the deck, bridge runs
    md += ["## Level 2 m upstream of the deck (x 98)", "",
           "| Q m3/s | tail | " + " | ".join("HEC " + l for l in hecws) + " | " +
           " | ".join("Boann " + e for e in engines) + " |",
           "|" + "---|" * (2 + len(hecws) + len(engines))]
    for r in rows:
        if r[3] != "x98 2 m up":
            continue
        hv = r[5:5 + len(hecws)]
        bv = [r[5 + len(hecws) + 2 * k + 1] for k in range(len(engines))]
        md.append("| {} | {} | ".format(r[1], r[2]) + " | ".join("{:.3f}".format(v) if v != ""
                  else "-" for v in hv) + " | " + " | ".join("{:.3f}".format(v) if v != ""
                  else "-" for v in bv) + " |")
    md += ["", "Open channel at x 98 (friction check): HEC p01 vs Boann open.", "",
           "| Q | HEC Open | " + " | ".join("Boann " + e for e in engines) + " |",
           "|" + "---|" * (2 + len(engines))]
    for r in rows:
        if r[3] != "x98 2 m up":
            continue
        ho = r[5 + list(hecws).index("Open")] if "Open" in hecws else ""
        bo = [r[5 + len(hecws) + 2 * k] for k in range(len(engines))]
        md.append("| {} | {} | ".format(r[1], "{:.3f}".format(ho) if ho != "" else "-") +
                  " | ".join("{:.3f}".format(v) if v != "" else "-" for v in bo) + " |")
    md += ["", "## Bridge afflux 15 m upstream (x 85): level with the bridge minus the open channel",
           "", "Takes out each model's own open-channel profile (ACC and NIT are local-inertial: "
           "no velocity-head term, so their open-channel surface slope is low at high Froude "
           "numbers; FV1 and HEC carry it).", "",
           "| Q | tail | " + " | ".join("HEC " + l for l in hecws if l != "Open") + " | " +
           " | ".join("Boann " + e for e in engines) + " |",
           "|" + "---|" * (2 + len([l for l in hecws if l != "Open"]) + len(engines))]
    for r in rows:
        if r[3] != "x85 15 m up":
            continue
        ho = r[5 + list(hecws).index("Open")] if "Open" in hecws else ""
        hv = [r[5 + k] for k, l in enumerate(hecws) if l != "Open"]
        ha = ["{:.3f}".format(v - ho) if v != "" and ho != "" else "-" for v in hv]
        ba = []
        for k in range(len(engines)):
            o, w = r[5 + len(hecws) + 2 * k], r[5 + len(hecws) + 2 * k + 1]
            ba.append("{:.3f}".format(w - o) if o != "" and w != "" else "-")
        md.append("| {} | {} | ".format(r[1], r[2]) + " | ".join(ha) + " | " + " | ".join(ba) + " |")
    md += ["", "Full table: compare_b1.csv (levels at x 0, 85, 98, 102, 115 m)."]
    open(os.path.join(out, "COMPARE.md"), "w").write("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main()
