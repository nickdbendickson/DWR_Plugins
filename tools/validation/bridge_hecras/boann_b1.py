"""Boann runs of the B1 bridge channel for the HEC-RAS bridge check (kit boann-bridges-hecras).

B1 (DamSafety_Core/boann/hydro/culvert_cases.b1_channel): flat 200 x 20 m channel, bed 0,
Manning n 0.02, closed sides; q in at the west end, the east end held at the tailwater level;
bridge deck line across x = 100 m: deck top 4 m, low chord 3 m, 3 piers 1 m wide (pier share
0.15), pier Cd 1.2, sluice Cd 0.5, orifice Cd 0.8, deck weir C 1.6 (SI), modular limit 0.5.

Usage:  python boann_b1.py OUT.json [acc,nit,fv1] [dx 2]
Runs this checkout's Boann (DWR_REPO overrides: another DWR_Plugins checkout). CPU, ~4 min.
Writes the water level (= depth, bed 0) along the channel centre at the HEC-RAS cross-section
stations for each flow, open channel and with the bridge."""
import glob, json, os, shutil, sys, tempfile, time
import numpy as np

REPO = os.environ.get("DWR_REPO") or os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "DamSafety_Core"))
from boann.hydro import culvert_cases as cc
from boann.hydro import engine_acc9 as e9, engine_nit as en, engine_fv as ef

PROFILES = [(40.0, 2.0), (80.0, 2.0), (120.0, 2.0), (160.0, 2.5), (200.0, 2.5), (160.0, 3.5),
            (240.0, 3.0), (280.0, 3.5), (320.0, 3.5)]
STATIONS = [float(x) for x in list(range(0, 100, 5)) + [98, 102] + list(range(105, 201, 5))]


def read_asc(path):
    with open(path) as f:
        for _ in range(6):
            next(f)
        a = np.loadtxt(f)
    return a


def run(engine, q, tail, bridge, dx, sim=2400.0):
    d = tempfile.mkdtemp(prefix="b1k_")
    try:
        extra = ["bridge_rules full"] + (["subgrid 2"] if engine == "nit" else [])
        par = cc.b1_channel(d, dx=dx, q=q, tail=tail, sim=sim, bridge=bridge, extra=extra)
        fn = {"acc": e9.run_par, "nit": en.run_par, "fv1": ef.run_par}[engine]
        t0 = time.time()
        s = fn(par, backend="cpu", log=lambda *a, **k: None)
        h = read_asc(sorted(glob.glob(os.path.join(d, "res", "run-*.wd")))[-1])
        prof = h.mean(axis=0)
        xc = (np.arange(h.shape[1]) + 0.5) * dx
        lev = [float(np.interp(x, xc, prof)) for x in STATIONS]
        return {"level": lev, "mass_error_m3": float(s.get("mass_error_m3", float("nan"))),
                "seconds": round(time.time() - t0, 1)}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    out = sys.argv[1]
    engines = (sys.argv[2] if len(sys.argv) > 2 else "acc,nit,fv1").split(",")
    dx = float(sys.argv[3]) if len(sys.argv) > 3 else 2.0
    res = {"case": "B1 bridge channel", "dx_m": dx, "stations_x_m": STATIONS,
           "profiles": [{"q": q, "tail": t} for q, t in PROFILES], "runs": {}}
    if os.path.exists(out):
        res = json.load(open(out))
    for e in engines:
        for bridge in (False, True):
            key = "{}_{}".format(e, "bridge" if bridge else "open")
            rows = res["runs"].setdefault(key, [None] * len(PROFILES))
            for i, (q, t) in enumerate(PROFILES):
                if rows[i] is not None:
                    continue
                rows[i] = run(e, q, t, bridge, dx)
                print(key, q, t, "up(98)={:.3f}".format(rows[i]["level"][STATIONS.index(98.0)]),
                      "{}s".format(rows[i]["seconds"]), flush=True)
                json.dump(res, open(out, "w"), indent=1)
    json.dump(res, open(out, "w"), indent=1)


if __name__ == "__main__":
    main()
