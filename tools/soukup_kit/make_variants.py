#!/usr/bin/env python3
"""Copy boann/ into boann_<variant>/ with one FV2 kernel change each (test 3).

  hvel4   MF_HVEL 1e-6 -> 1e-4 m  (depth below which a cell or face carries no velocity)
  hvel3   MF_HVEL 1e-6 -> 1e-3 m
  vanleer van Leer limiter in place of minmod (all FV2 slopes: eta, velocity)
  mc      monotonised-central limiter in place of minmod
  first   every slope 0: FV2's RK2 time stepping with first-order space (should land on FV1)
Only kernels_fv2.metal changes; the CPU build includes it, so each copy compiles its own library.
usage:  python3 make_variants.py boann hvel4 hvel3 vanleer mc first
"""
import os
import shutil
import sys

MINMOD = """inline float mf_minmod(float a, float b) {
    if (a > 0.0f && b > 0.0f) {
        return fmin(a, b);
    }
    if (a < 0.0f && b < 0.0f) {
        return fmax(a, b);
    }
    return 0.0f;
}"""
BODY = {
    "vanleer": "inline float mf_minmod(float a, float b) {\n    return (a * b > 0.0f) ? 2.0f * a * b / (a + b) : 0.0f;\n}",
    "mc": ("inline float mf_minmod(float a, float b) {\n    if (a * b <= 0.0f) {\n        return 0.0f;\n    }\n"
           "    float m = fmin(fmin(2.0f * fabs(a), 2.0f * fabs(b)), 0.5f * fabs(a + b));\n"
           "    return (a > 0.0f) ? m : -m;\n}"),
    "first": "inline float mf_minmod(float a, float b) {\n    return 0.0f * (a + b);\n}",
}
HVEL = {"hvel4": "1.0e-4f", "hvel3": "1.0e-3f"}


def main():
    base = sys.argv[1]
    for v in sys.argv[2:]:
        out = "%s_%s" % (base, v)
        if os.path.isdir(out):
            continue
        shutil.copytree(base, out, ignore=shutil.ignore_patterns("__pycache__"))
        p = os.path.join(out, "hydro", "kernels_fv2.metal")
        s = open(p).read()
        if v in HVEL:
            old = "#define MF_HVEL 1.0e-6f"
            assert s.count(old) == 1, old
            s = s.replace(old, "#define MF_HVEL " + HVEL[v])
        else:
            assert s.count(MINMOD) == 1, "minmod not found"
            s = s.replace(MINMOD, BODY[v])
        open(p, "w").write(s)
        print("made", out)


if __name__ == "__main__":
    main()
