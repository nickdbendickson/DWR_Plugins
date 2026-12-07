"""HEC-RAS 1D steady model of the B1 bridge channel, for checking Boann's bridges (kit
boann-bridges-hecras). Python standard library only. Usage:  python build_hecras_b1.py OUTDIR

B1 = DamSafety_Core/boann/hydro/culvert_cases.b1_channel: a flat 200 m x 20 m rectangular
channel (bed 0, Manning n 0.02), the bridge across it at x = 100 m: deck top 4 m, low chord 3 m,
3 piers 1 m wide (at 5, 10, 15 m), tailwater held at the downstream end. SI units.

HEC-RAS sides: Boann's channel sides are frictionless walls (its friction acts on the bed only,
R = depth). The HEC cross sections are rectangles with near-vertical walls given n 0.001, so
HEC's composite n over the wetted perimeter gives the same conveyance as Boann (within 0.3 %).

Plans (all on flow file f01, 9 steady profiles 40..320 m3/s, tailwater 2-3.5 m above critical depth):
  p01 Open     g01 no bridge                                   (checks friction is the same)
  p02 Matched  g02 bridge, Boann's coefficients: low flow MOMENTUM (pier Cd 1.2),
                   high flow PRESSURE/WEIR (sluice Cd 0.5, orifice Cd 0.8, deck weir C 1.6 SI)
  p03 HECdef   g03 bridge, HEC-RAS defaults: low flow ENERGY, high flow ENERGY
  p04 HECpw    g04 bridge, low flow ENERGY, high flow PRESSURE/WEIR with HEC's own sluice Cd
                   curve (Cd left blank) and HEC's default deck weir C 2.6 US = 1.44 SI

Cross sections every 5 m, plus 2 m either side of the deck (x 98 and 102); the deck is 1 m wide
(x 99.5-100.5). River stations are metres from the downstream end (RS = 200 - x).
The bridge text follows the layout of HEC's own example 'Example 2 - Beaver Creek' (BR Coef
fields: 1-3 energy/momentum/Yarnell on, 4 Yarnell K, 7 sluice (submerged inlet) Cd,
8 orifice (inlet+outlet) Cd, 9 high flow 0 = pressure/weir, -1 = energy, 10 momentum Cd).
OPEN THE BRIDGE EDITOR ONCE ON THE PC AND CHECK the plan's coefficients read as listed above."""
import os, sys

CR = "\r\n"
W, L, X_BR = 20.0, 200.0, 100.0
N_BED, N_WALL = 0.02, 0.001
DECK_TOP, LOW_CHORD, DECK_W = 4.0, 3.0, 1.0
PIERS = (5.0, 10.0, 15.0)
PIER_W = 1.0
PROFILES = [(40.0, 2.0), (80.0, 2.0), (120.0, 2.0), (160.0, 2.5), (200.0, 2.5), (160.0, 3.5),
            (240.0, 3.0), (280.0, 3.5), (320.0, 3.5)]
XS_X = [float(x) for x in list(range(0, 100, 5)) + [98, 102] + list(range(105, 201, 5))]
RIVER, REACH = "B1 Channel", "Main"
STAMP = "Dec/07/2026 12:00:00"


def f8(v):
    if v is None:
        return " " * 8
    v = float(v)
    for d in (4, 3, 2, 1, 0):
        s = ("{:.%df}" % d).format(v)
        if "." in s:
            s = s.rstrip("0").rstrip(".")
        if len(s) <= 7:
            return s.rjust(8)
    raise ValueError(v)


def f16(v):
    return ("{:.4f}".format(float(v))).rjust(16)


def lines8(vals, per=10):
    vals = list(vals)
    return ["".join(f8(x) for x in vals[i:i + per]) for i in range(0, len(vals), per)]


def rs(x):
    s = "{:g}".format(L - x)
    return s


def rs8(x):
    return rs(x).ljust(8)


def xs_block(x, length):
    sta = [(0.0, 10.0), (0.01, 0.0), (W - 0.01, 0.0), (W, 10.0)]
    mann = [(0.0, N_WALL), (0.01, N_BED), (W - 0.01, N_WALL)]
    t = ["Type RM Length L Ch R = 1 ,{},{},{},{}".format(rs8(x), length, length, length),
         "BEGIN DESCRIPTION:", "x = {:g} m".format(x), "END DESCRIPTION:",
         "XS GIS Cut Line=2", f16(x) + f16(W) + f16(x) + f16(0.0),
         "Node Last Edited Time=" + STAMP,
         "#Sta/Elev= {} ".format(len(sta))]
    t += lines8([v for p in sta for v in p])
    t.append("#Mann= {} , 0 , 0 ".format(len(mann)))
    t += lines8([v for s, n in mann for v in (s, n, 0.0)], per=9)
    t += ["Bank Sta=0,{:g}".format(W), "XS Rating Curve= 0 ,0", "Exp/Cntr=0.3,0.1", ""]
    return t


def bridge_block(kind):
    # kind: matched | hecdef | hecpw
    weir_c = {"matched": 1.6, "hecdef": 1.44, "hecpw": 1.44}[kind]
    if kind == "matched":
        coef = "BR Coef= 0 ,-1 , 0 ,, 0 ,,0.5,0.8,0,1.2,0,"
    elif kind == "hecdef":
        coef = "BR Coef=-1 , 0 , 0 ,, 0 ,,,0.8,-1,,0,"
    else:
        coef = "BR Coef=-1 , 0 , 0 ,, 0 ,,,0.8,0,,0,"
    sta, hi, lo = [0.0, W], [DECK_TOP, DECK_TOP], [LOW_CHORD, LOW_CHORD]
    t = ["Type RM Length L Ch R = 3 ,{},,,".format(rs8(X_BR)),
         "BEGIN DESCRIPTION:", "B1 bridge ({})".format(kind), "END DESCRIPTION:",
         "Node Name=B1 bridge", "Node Last Edited Time=" + STAMP,
         "Bridge Culvert--1,-1,-1,-1, 0 ",
         "Deck Dist Width WeirC Skew NumUp NumDn MinLoCord MaxHiCord MaxSubmerge Is_Ogee",
         "{:g},{:g},{:g},0, 2, 2, , , 0.95, 0, 2,2,,".format(
             (X_BR - DECK_W / 2) - 98.0, DECK_W, weir_c)]
    for _ in range(2):
        t += lines8(sta) + lines8(hi) + lines8(lo)
    for p in PIERS:
        t.append("Pier Skew, UpSta & Num, DnSta & Num=  ,{:g}, 2 ,{:g}, 2 , 0 , 0 , 0 ,,"
                 .format(p, p))
        for _ in range(2):
            t += lines8([PIER_W, PIER_W]) + lines8([-1.0, DECK_TOP])
    t += [coef, "WSPro=,,,, 1 ,,,, 0 ,,,, 0 ,,,,-1 ,-1 ,-1 , 0 , 0 , 0 , 0 , 0 ",
          "BC Design=,, 0 ,, 0 ,,,,,,", "BC HTab HWMax=12", "BC Use User HTab Curves=0",
          "BC User HTab FreeFlow(D)= 0 ", ""]
    return t


def geometry(title, kind):
    t = ["Geom Title=" + title, "Program Version=6.10",
         "Viewing Rectangle= -10 , 210 , 30 , -10 ", "",
         "River Reach={},{}".format(RIVER.ljust(16), REACH.ljust(16)),
         "Reach XY= 2 ", f16(0.0) + f16(W / 2) + f16(L) + f16(W / 2),
         "Rch Text X Y=50,10", "Reverse River Text= 0 ", ""]
    xs = sorted(XS_X)                       # west (upstream) to east
    for i, x in enumerate(xs):
        nxt = xs[i + 1] if i + 1 < len(xs) else None
        if kind and x == 98.0:
            t += xs_block(x, 4)              # 98 -> 102, the bridge sits between
            t += bridge_block(kind)
            continue
        t += xs_block(x, 0 if nxt is None else int(round(nxt - x)) if (nxt - x) % 1 == 0
                      else nxt - x)
    t += ["Chan Stop Cuts=-1", "", "", "", "Use User Specified Reach Order=0",
          "GIS Ratio Cuts To Invert=-1", "GIS Limit At Bridges=0", "Composite Channel Slope=5"]
    return CR.join(t) + CR


def flow():
    t = ["Flow Title=B1 flows 40-320", "Program Version=6.10",
         "Number of Profiles= {} ".format(len(PROFILES)),
         "Profile Names=" + ",".join("Q{:g}T{:g}".format(q, 10 * t) for q, t in PROFILES),
         "River Rch & RM={},{},{}".format(RIVER, REACH.ljust(16), rs8(0.0))]
    t += lines8([q for q, _ in PROFILES])
    for i, (q, tail) in enumerate(PROFILES):
        t += ["Boundary for River Rch & Prof#={},{}, {} ".format(RIVER, REACH.ljust(16), i + 1),
              "Up Type= 0 ", "Dn Type= 1 ", "Dn Known WS={:g}".format(tail)]
    t += ["DSS Import StartDate=", "DSS Import StartTime=", "DSS Import EndDate=",
          "DSS Import EndTime=", "DSS Import GetInterval= 0 ", "DSS Import Interval=",
          "DSS Import GetPeak= 0 ", "DSS Import FillOption= 0"]
    return CR.join(t) + CR


def plan(title, short, geom):
    t = ["Plan Title=" + title, "Program Version=6.10", "Short Identifier=" + short.ljust(64),
         "Simulation Date=,,,", "Geom File=" + geom, "Flow File=f01", "Subcritical Flow",
         "K Sum by GR= 0 ", "Std Step Tol= 0.001 ", "Critical Tol= 0.001 ",
         "Num of Std Step Trials= 40 ", "Max Error Tol= 0.1 ", "Flow Tol Ratio= 0.001 ",
         "Split Flow NTrial= 30 ", "Split Flow Tol= 0.02 ", "Split Flow Ratio= 0.02 ",
         "Log Output Level= 0 ", "Friction Slope Method= 1 ",
         "Unsteady Friction Slope Method= 2 ", "Unsteady Bridges Friction Slope Method= 1 ",
         "Calc Critical at every XS", "Parabolic Critical Depth", "Global Vel Dist= 0 , 0 , 0 ",
         "Global Log Level= 0 ", "CheckData=True", "Encroach Param=-1 ,0,0, 0 ",
         "Computation Interval=1HOUR", "Output Interval=1HOUR", "Instantaneous Interval=1HOUR",
         "Mapping Interval=1HOUR", "Run HTab= 0 ", "Run UNet= 0 ", "Run Sediment= 0 ",
         "Run PostProcess= 0 ", "Run WQNet= 0 ", "Run RASMapper= 0 "]
    return CR.join(t) + CR


PLANS = [("p01", "B1 open channel", "Open", "g01", None, "B1 open channel"),
         ("p02", "B1 bridge matched to Boann", "Matched", "g02", "matched",
          "B1 bridge - momentum + P/W Cd .5/.8, C 1.6"),
         ("p03", "B1 bridge HEC defaults", "HECdef", "g03", "hecdef",
          "B1 bridge - energy + energy (HEC defaults)"),
         ("p04", "B1 bridge HEC P/W", "HECpw", "g04", "hecpw",
          "B1 bridge - energy + P/W, HEC Cd curve, C 1.44")]


def project():
    t = ["Proj Title=B1 bridge check", "Current Plan=p02", "Default Exp/Contr=0.3,0.1",
         "SI Units"]
    t += ["Geom File=" + p[3] for p in PLANS] + ["Flow File=f01"] + ["Plan File=" + p[0] for p in PLANS]
    t += ["Y Axis Title=Elevation", "X Axis Title(PF)=Main Channel Distance",
          "X Axis Title(XS)=Station", "BEGIN DESCRIPTION:",
          "Boann bridge check: B1 channel (culvert_cases.b1_channel) as HEC-RAS 1D steady.",
          "END DESCRIPTION:", "DSS Start Date=", "DSS Start Time=", "DSS End Date=",
          "DSS End Time=", "DSS File=dss", "DSS Export Filename=",
          "DSS Export Rating Curves= 0 ", "DSS Export Rating Curve Sorted= 0 ",
          "DSS Export Volume Flow Curves= 0 ", "DXF Filename=", "DXF OffsetX= 0 ",
          "DXF OffsetY= 0 ", "DXF ScaleX= 1 ", "DXF ScaleY= 10 ", "GIS Export Profiles= 0 "]
    return CR.join(t) + CR


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    name = "B1Bridge"
    files = {name + ".prj": project(), name + ".f01": flow()}
    for p, ptitle, short, g, kind, gtitle in PLANS:
        files[name + "." + g] = geometry(gtitle, kind)
        files[name + "." + p] = plan(ptitle, short, g)
    for fn, text in files.items():
        with open(os.path.join(out, fn), "w", newline="") as f:
            f.write(text)
    print("wrote", len(files), "files to", out)


if __name__ == "__main__":
    main()
