"""Read-only HEC-RAS QA of a finished plan HDF (Runner 3.212.0).

The Runner's pre-run mesh and structure checks (boannmesh.quality, hecras_structures.cells_check)
use the computation points and the terrain the Runner sampled. On a real 2D SWE-ELM model
(Raleigh DWR-2710, HEC-RAS 6.6, 94,716 cells) those disagreed with the cells HEC-RAS actually
connected, and HEC-RAS's own invert / weir / iteration warnings were only excerpted when they
said ERROR. This module reads HEC-RAS's tables and compute messages from the finished plan HDF.

    assess(hdf) -> report dict. Never writes the input. Never raises on a readable file:
                   what cannot be read is listed in notes.
    write_reports(report, out_dir) -> hecras_qa.json, hecras_qa.md, hecras_qa.geojson
    propose_invert_copy(g01, report, dest, accept=) -> a COPY of the .g01 with accepted
                   invert reseats only (surveyed inverts are never applied).

CLI:  python -m nd_breach_runner.core.hecras_qa PLAN.p##.hdf [--out DIR]
      ndbreach_cli.py hecras-qa PLAN.p##.hdf [--out DIR] [--propose-fixes] [--accept LOG.csv]

Needs numpy. Reading an HDF needs h5py (the same optional package core/hecras.py uses).
"""
import csv
import datetime
import hashlib
import json
import os
import re
import shutil

import numpy as np

from . import hecras
from . import hecras_engine as he
from . import hecras_structures as hs
from .boannmesh import RATIO_WARN

# --- thresholds (Raleigh DWR-2710 and the run-health card) -------------------------------
FIT_MARGIN_FT = hs.FIT_MARGIN_FT          # 0.05 ft: invert / weir vs the connected cell
SIZE_JUMP_RATIO = RATIO_WARN              # 4x neighbour area, same as boannmesh.quality
SIZE_JUMP_NEAR_CELLS = 2.0                # hops of typical cell size to a BC or breakline
WEIR_RAISE_FT = 0.1                       # compute-message "weir was raised" amount
WS_ERROR_WARN_FT = 0.1                    # run_health: warn above this
WS_ERROR_FAIL_FT = 1.0                    # run_health: fail above this
STORAGE_WARN_FRAC = 0.20                  # (Volume Ending - Starting) / inflow
STEEP_NEAR_FT = 100.0                     # only channel cells this close to a channel breakline
CHANNEL_NAME_RE = re.compile(r"channel|thalweg|\bstream\b|\bcreek\b|\briver\b|\bditch\b",
                             re.I)
BREACH_NAME_RE = re.compile(r"\bbreach\b", re.I)
GUESS_NAME_RE = re.compile(r"^\s*guess|\bguess[_ ]", re.I)
WORST_N = 10
QA_JSON = "hecras_qa.json"
QA_MD = "hecras_qa.md"
QA_GEOJSON = "hecras_qa.geojson"
QA_CHANGES_CSV = "hecras_qa_changes.csv"
QA_CHANGES_JSON = "hecras_qa_changes.json"
ACCEPT_WORDS = ("yes", "y", "x", "1", "true", "accept", "accepted", "ok")
ST_FLAGGED = "flagged"
ST_ACCEPTED = "applied_accepted"
ST_NOT_ACCEPTED = "not_applied"
ST_SURVEYED = "surveyed_flag_only"
ST_STALE = "accept_stale"
ST_ACCEPT_SKIPPED = "accepted_not_rewritten"
LOG_COLUMNS = ("item_id", "accept", "status", "connection", "end", "origin",
               "hdf_cells", "invert_ft", "lowest_cell_min_ft", "highest_cell_min_ft",
               "proposed_ft", "change_ft", "reason")


def plugin_version():
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "metadata.txt")
    try:
        with open(p, encoding="utf-8") as f:
            for ln in f:
                if ln.startswith("version="):
                    return ln.split("=", 1)[1].strip()
    except OSError:
        pass
    return "?"


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _jsonable(obj):
    if obj is None or isinstance(obj, (str, bool, int)):
        return obj
    if isinstance(obj, float):
        return None if not np.isfinite(obj) else obj
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return None if not np.isfinite(v) else v
    if isinstance(obj, (list, tuple)):
        return [_jsonable(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, np.ndarray):
        return _jsonable(obj.tolist())
    return str(obj)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _round(v, nd=3):
    v = _num(v)
    return None if v is None else round(v, nd)


def is_guessed_name(name):
    """True when the connection name marks a guessed / terrain-derived culvert."""
    return bool(name) and bool(GUESS_NAME_RE.search(str(name)))


def is_channel_name(name):
    s = str(name or "")
    return bool(CHANNEL_NAME_RE.search(s)) and not BREACH_NAME_RE.search(s)


# --- compute messages --------------------------------------------------------------------
_INVERT_RE = re.compile(
    r"(?P<name>.+?)\s+Culvert\s+#?(?P<culv>\S+)\s+Elev\s+"
    r"(?P<end>US|DS|Up|Dn|Upstream|Downstream)\s*:\s*(?P<inv>[-+]?\d+(?:\.\d+)?)\s+"
    r"Cell\s+(?P<cell>\d+)\s+cell\s*elev\s*:\s*(?P<elev>[-+]?\d+(?:\.\d+)?)",
    re.I)
# RAS 6.6 writes the connection on the line above, then "  Culvert #1    Elev DS:  ..."
_INVERT_CULV_RE = re.compile(
    r"Culvert\s+#?(?P<culv>\S+)\s+Elev\s+"
    r"(?P<end>US|DS|Up|Dn|Upstream|Downstream)\s*:\s*(?P<inv>[-+]?\d+(?:\.\d+)?)\s+"
    r"Cell\s+(?P<cell>\d+)\s+cell\s*elev\s*:\s*(?P<elev>[-+]?\d+(?:\.\d+)?)",
    re.I)
_CONN_AT_RE = re.compile(
    r"SA\s*2D\s*Connection\s+at\s+(?P<name>.+?)(?:\s+(?:Downstream|Upstream)\s*)?$",
    re.I)
_WEIR_RE = re.compile(
    r"weir was raised a maximum of:?\s+(?P<ft>[-+]?\d+(?:\.\d+)?)\s*"
    r"(?:ft|feet)?\s+at station:?\s+(?P<sta>[-+]?\d+(?:\.\d+)?)",
    re.I)
_ITER_CELL_RE = re.compile(r"\bcells?\s+#?\s*(\d+)\b", re.I)
_ITER_TABLE_CELL_RE = re.compile(r"Cell\s*#\s*(\d+)", re.I)
_ITER_HEADER_RE = re.compile(r"maximum iteration location", re.I)
_ITER_LINE_RE = re.compile(
    r"maximum iteration|max(?:imum)? iterations|iteration(?:s)? (?:limit|cap)|"
    r"2d iteration", re.I)
_LOWER_LINE_RE = re.compile(r"lower than the cell|invert elevation is lower", re.I)


def _plain_compute_text(text):
    """HDF `Compute Messages (rtf)` stores RTF. Turn \\par / \\tab into text so the
    invert / weir / iteration regexes still run if the (text) dataset is missing."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if "\\par" not in text and "{\\rtf" not in text[:80].lower():
        return text
    t = text.replace("\\par", "\n").replace("\\tab", "\t")
    t = re.sub(r"\\'[0-9a-fA-F]{2}", " ", t)
    t = re.sub(r"\\[a-zA-Z]+\d* ?", "", t)
    t = t.replace("{", "").replace("}", "")
    return t


def _invert_end(end):
    end = (end or "").lower()
    if end in ("up", "upstream"):
        return "us"
    if end in ("dn", "downstream"):
        return "ds"
    return end


def parse_compute_messages(text):
    """Invert-below-cell, weir-raised and iteration-cap records from HEC-RAS compute text.

    RAS 6.6 prints the 0-based mesh index (Raleigh: Cell 92513 / Cell # 46815 are
    cell_min[92513] / [46815]). Same-line `name Culvert #1 Elev DS:` still parses; the
    RAS 6.6 layout (connection on the previous line, colons after `of` / `station`,
    iteration table `Cell #`) is accepted too. Does not require an HDF."""
    text = _plain_compute_text(text)
    inverts, weirs, caps = [], [], []
    cap_by_cell = {}
    last_conn = ""
    in_iter_table = False

    def add_cap(c, ln):
        caps.append({"cell_1": c, "line": ln})
        if c is not None:
            cap_by_cell[c] = cap_by_cell.get(c, 0) + 1

    def add_invert(name, culv, end, inv, cell, elev, ln):
        inverts.append({
            "connection": (name or "").strip(" :-"),
            "culvert": culv,
            "end": _invert_end(end),
            "invert_ft": _round(inv, 3),
            "cell_1": int(cell),
            "cell_elev_ft": _round(elev, 3),
            "line": ln,
        })

    for raw in text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        cm = _CONN_AT_RE.search(ln)
        if cm:
            last_conn = cm.group("name").strip()
        if _ITER_HEADER_RE.search(ln):
            in_iter_table = True
            cells = [int(x) for x in _ITER_TABLE_CELL_RE.findall(ln)] or \
                [int(x) for x in _ITER_CELL_RE.findall(ln)]
            if cells:
                for c in cells:
                    add_cap(c, ln)
            continue
        table_cells = [int(x) for x in _ITER_TABLE_CELL_RE.findall(ln)]
        if in_iter_table:
            if table_cells:
                for c in table_cells:
                    add_cap(c, ln)
                continue
            in_iter_table = False
        for m in _INVERT_RE.finditer(ln):
            add_invert(m.group("name"), m.group("culv"), m.group("end"),
                       m.group("inv"), m.group("cell"), m.group("elev"), ln)
            break
        else:
            m = _INVERT_CULV_RE.search(ln)
            if m:
                add_invert(last_conn, m.group("culv"), m.group("end"),
                           m.group("inv"), m.group("cell"), m.group("elev"), ln)
        for m in _WEIR_RE.finditer(ln):
            ft = _round(m.group("ft"), 3)
            weirs.append({
                "connection": last_conn,
                "raise_ft": ft,
                "station": _round(m.group("sta"), 3),
                "flag": bool(ft is not None and ft >= WEIR_RAISE_FT - 1e-9),
                "line": ln,
            })
        if table_cells:
            for c in table_cells:
                add_cap(c, ln)
            continue
        if _ITER_LINE_RE.search(ln):
            cells = [int(x) for x in _ITER_CELL_RE.findall(ln)]
            if not cells:
                continue
            for c in cells:
                add_cap(c, ln)
    by_cell = [{"cell_1": c, "count": n} for c, n in sorted(cap_by_cell.items(),
                                                            key=lambda kv: (-kv[1], kv[0]))]
    return {
        "inverts_below_cell": inverts,
        "weir_raised": weirs,
        "iteration_caps": caps,
        "iteration_cap_count": len(caps),
        "iteration_cap_cells": len(cap_by_cell),
        "iteration_cap_cell_ids": list(cap_by_cell),
        "iteration_by_cell": by_cell[:50],
        "lower_than_cell_lines": sum(1 for ln in text.splitlines() if _LOWER_LINE_RE.search(ln)),
    }


def scale_messages_to_ft(msg, to_ft):
    """Compute-message elevations are in the plan's units. Convert to feet in place.

    Weir 'flag' is recomputed against WEIR_RAISE_FT after the scale."""
    if not msg or to_ft is None or abs(float(to_ft) - 1.0) < 1e-12:
        return msg
    k = float(to_ft)
    for r in msg.get("inverts_below_cell") or []:
        if r.get("invert_ft") is not None:
            r["invert_ft"] = _round(r["invert_ft"] * k, 3)
        if r.get("cell_elev_ft") is not None:
            r["cell_elev_ft"] = _round(r["cell_elev_ft"] * k, 3)
    for w in msg.get("weir_raised") or []:
        if w.get("raise_ft") is not None:
            w["raise_ft"] = _round(w["raise_ft"] * k, 3)
            w["flag"] = bool(w["raise_ft"] is not None and w["raise_ft"] >= WEIR_RAISE_FT - 1e-9)
    return msg


# --- array-level checks (no HDF) ---------------------------------------------------------
def neighbour_area_ratios(area, faces, n=None):
    """Per-face neighbour area ratio and the per-cell maximum, from Cells Surface Area and
    Faces Cell Indexes. `faces` is (F, 2). Ghost / negative indexes are skipped."""
    area = np.asarray(area, float).reshape(-1)
    fc = np.asarray(faces)
    if fc.ndim != 2 or fc.shape[1] < 2:
        return {"ratio": np.zeros(0), "i": np.zeros(0, np.int64), "j": np.zeros(0, np.int64),
                "cell_ratio": np.ones(len(area))}
    n = int(n if n is not None else len(area))
    a = fc[:, 0].astype(np.int64)
    b = fc[:, 1].astype(np.int64)
    ok = (a >= 0) & (b >= 0) & (a < n) & (b < n) & (a < len(area)) & (b < len(area))
    a, b = a[ok], b[ok]
    ai, aj = area[a], area[b]
    lo = np.minimum(ai, aj)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(lo > 0, np.maximum(ai, aj) / lo, np.inf)
    cell_ratio = np.ones(n)
    if len(a):
        np.maximum.at(cell_ratio, a, ratio)
        np.maximum.at(cell_ratio, b, ratio)
    return {"ratio": ratio, "i": a, "j": b, "cell_ratio": cell_ratio}


def size_jumps(area, faces, xy, lines=(), n=None, ratio_warn=SIZE_JUMP_RATIO,
               near_cells=SIZE_JUMP_NEAR_CELLS):
    """Neighbour area-ratio jumps. `lines` are BC / break polylines; jumps within `near_cells`
    typical cell sizes of one are high priority (the Raleigh 6.7x jump sat on the breach
    inflow line)."""
    area = np.asarray(area, float).reshape(-1)
    n = int(n if n is not None else len(area))
    got = neighbour_area_ratios(area, faces, n)
    ratio, i, j = got["ratio"], got["i"], got["j"]
    big = np.isfinite(ratio) & (ratio > ratio_warn)
    typ = float(np.sqrt(np.nanmedian(area[:n][np.isfinite(area[:n]) & (area[:n] > 0)]))) \
        if n and np.isfinite(area[:n]).any() else 0.0
    near = np.zeros(n, dtype=bool)
    if lines and typ > 0 and n:
        x = np.asarray(xy, float).reshape(-1, 2)[:n, 0]
        y = np.asarray(xy, float).reshape(-1, 2)[:n, 1]
        d = he._dist_to_lines(x, y, lines)
        near = np.isfinite(d) & (d <= near_cells * typ)
    rows = []
    order = np.argsort(-np.where(np.isfinite(ratio), ratio, -1.0))
    for k in order:
        if not big[k]:
            break
        ci, cj = int(i[k]), int(j[k])
        pri = bool(near[ci] or near[cj]) if ci < n and cj < n else False
        rows.append({
            "cells": [ci, cj],
            "cells_1": [ci + 1, cj + 1],
            "ratio": _round(float(ratio[k]), 2),
            "areas": [_round(float(area[ci]), 1), _round(float(area[cj]), 1)],
            "priority": pri,
            "near_bc_or_breakline": pri,
        })
    pri_cells = sorted({c for r in rows if r["priority"] for c in r["cells"]})
    finite = ratio[np.isfinite(ratio)]
    return {
        "max_ratio": _round(float(np.max(finite)), 2) if len(finite) else None,
        "n_faces_over": int(big.sum()),
        "n_zero_area": int(np.isinf(ratio).sum()) if len(ratio) else 0,
        "n_priority": int(sum(1 for r in rows if r["priority"])),
        "typical_cell_ft": _round(typ, 2),
        "jumps": rows[:200],
        "worst": rows[:WORST_N],
        "priority_cells": pri_cells,
        "cell_ratio": got["cell_ratio"],
    }


def cells_1_to_0(cells, n):
    """Explicit 1-based ids (1..n) onto 0-based mesh indexes."""
    out = []
    for c in cells or ():
        try:
            c = int(c)
        except (TypeError, ValueError):
            continue
        if 1 <= c <= n:
            out.append(c - 1)
    return out


def mesh_cells_from_messages(cells, n):
    """Printed compute-message cell numbers onto 0-based mesh indexes.

    HEC-RAS 6.6 tables print the 0-based mesh index (Raleigh: Cell # 46815 is
    cell_min[46815]). A printed n cannot be 0-based, so it is treated as 1-based."""
    out = []
    for c in cells or ():
        try:
            c = int(c)
        except (TypeError, ValueError):
            continue
        if 0 <= c < n:
            out.append(c)
        elif 1 <= c <= n:
            out.append(c - 1)
    return out


def barrel_index_base(n, messages=None, cell_min=None, barrels=None):
    """0 if HDF barrel cell ids are 0-based (Faces Cell Indexes convention), 1 if they are
    1-based.

    A stored 0 cannot be 1-based; a stored n cannot be 0-based. Those beat elevation
    matching. Compute-message 'Cell N cell elev: Z' on Raleigh matches cell_min[N]
    (0-based: both the message and Barrels/Downstream Cells said 92513, whose bed is
    cell_min[92513] = 2042.09). When that elevation matches cell_min[N-1] and not
    cell_min[N], a table that stores N is 1-based. A flat bed matches both neighbours,
    so a tie falls through to 0-based rather than shifting every barrel by one."""
    ids = []
    for b in barrels or ():
        ids.extend(int(c) for c in (b.get("cells") or ()) if c is not None)
    if ids and min(ids) == 0:
        return 0
    if ids and n in ids:
        return 1
    votes_0 = votes_1 = 0
    z = None if cell_min is None else np.asarray(cell_min, float).reshape(-1)
    for m in (messages or {}).get("inverts_below_cell") or []:
        c1, elev = m.get("cell_1"), _num(m.get("cell_elev_ft"))
        if not c1 or elev is None or z is None:
            continue
        if 0 <= c1 < n and c1 < len(z) and np.isfinite(z[c1]) and abs(float(z[c1]) - elev) < 0.02:
            votes_0 += 1
        if 1 <= c1 <= n and np.isfinite(z[c1 - 1]) and abs(float(z[c1 - 1]) - elev) < 0.02:
            votes_1 += 1
    if votes_1 > votes_0:
        return 1
    return 0


def align_barrel_cells(barrels, n, messages=None, cell_min=None):
    """Copy of `barrels` with `cells` mapped to 0-based indexes."""
    base = barrel_index_base(n, messages=messages, cell_min=cell_min, barrels=barrels)
    out = []
    for b in barrels:
        rec = dict(b)
        cells = []
        for c in b.get("cells") or ():
            try:
                c = int(c)
            except (TypeError, ValueError):
                continue
            if base == 1:
                if 1 <= c <= n:
                    cells.append(c - 1)
            else:
                if 0 <= c < n:
                    cells.append(c)
                elif c == n:
                    cells.append(c - 1)
        rec["cells"] = cells
        rec["hdf_cell_base"] = base
        out.append(rec)
    return out


def invert_vs_connected_cells(barrels, cell_min, margin_ft=FIT_MARGIN_FT):
    """Each barrel end against the cell(s) HEC-RAS listed on that end.

    Flag when the invert is below any connected cell minimum + `margin_ft` (the same seat
    `hecras_structures.fit_to_cells` uses). Proposed reseat is the highest connected cell
    min + margin (what silences HEC-RAS's warning). Surveyed vs guessed is the caller's
    `origin` on each barrel. `barrels`: iterable of dicts with connection, end ('us'/'ds'),
    invert_ft, cells [int, 0-based], origin ('guess'|'terrain'|'surveyed'|None)."""
    z = np.asarray(cell_min, float).reshape(-1)
    n = len(z)
    out = []
    for b in barrels:
        cells = []
        for c in b.get("cells") or ():
            c = int(c)
            if 0 <= c < n:
                cells.append(c)
            elif 1 <= c <= n:
                cells.append(c - 1)
        if not cells:
            continue
        mins = [float(z[c]) for c in cells if np.isfinite(z[c])]
        if not mins:
            continue
        lo, hi = min(mins), max(mins)
        inv = _num(b.get("invert_ft"))
        if inv is None:
            continue
        below_any = inv < hi + margin_ft - 1e-9
        below_lo = inv < lo + margin_ft - 1e-9
        proposed = _round(hi + margin_ft, 2)
        origin = (b.get("origin") or ("guess" if is_guessed_name(b.get("connection"))
                                      else "surveyed"))
        if below_any:
            try:
                culvert_i = int(b.get("culvert_i") if b.get("culvert_i") is not None else 0)
            except (TypeError, ValueError):
                culvert_i = 0
            out.append({
                "connection": b.get("connection") or "",
                "culvert": b.get("culvert") or "",
                "culvert_i": culvert_i,
                "length": _num(b.get("length")),
                "rise": _num(b.get("rise")),
                "end": b.get("end") or "",
                "origin": origin,
                "invert_ft": _round(inv, 3),
                "cells": cells,
                "cells_1": [c + 1 for c in cells],
                "lowest_cell_min_ft": _round(lo, 3),
                "highest_cell_min_ft": _round(hi, 3),
                "below_lowest": below_lo,
                "deficit_ft": _round(hi - inv, 3),
                "proposed_ft": proposed,
                "change_ft": _round(proposed - inv, 3),
                "apply": origin in ("guess", "terrain"),
            })
    return out


def steep_channel_faces(cell_min, faces, xy, channel_lines, error_ft=None, cap_cells=None,
                        n=None, near_ft=STEEP_NEAR_FT, top_frac=0.01, top_min=15):
    """Steep neighbour bed steps, flagged only on cells near a channel breakline that also
    show a high WSE error or an iteration-cap hit. A plain steepness rule on Raleigh flagged
    about 27,000 cells; this join is the useful check."""
    z = np.asarray(cell_min, float).reshape(-1)
    n = int(n if n is not None else len(z))
    fc = np.asarray(faces)
    drop = np.zeros(n)
    if fc.ndim == 2 and fc.shape[1] >= 2 and n:
        a = fc[:, 0].astype(np.int64)
        b = fc[:, 1].astype(np.int64)
        ok = (a >= 0) & (b >= 0) & (a < n) & (b < n) & (a < len(z)) & (b < len(z))
        a, b = a[ok], b[ok]
        if len(a):
            dz = np.abs(z[a] - z[b])
            np.maximum.at(drop, a, dz)
            np.maximum.at(drop, b, dz)
    near = np.zeros(n, dtype=bool)
    if channel_lines and n:
        p = np.asarray(xy, float).reshape(-1, 2)[:n]
        d = he._dist_to_lines(p[:, 0], p[:, 1], channel_lines)
        near = np.isfinite(d) & (d <= near_ft)
    err = np.zeros(n)
    if error_ft is not None:
        e = np.asarray(error_ft, float).reshape(-1)
        m = min(n, len(e))
        err[:m] = np.nan_to_num(np.abs(e[:m]), nan=0.0)
    caps = np.zeros(n, dtype=bool)
    for c in cap_cells or ():
        c = int(c)
        if 0 <= c < n:
            caps[c] = True
        elif 1 <= c <= n:
            caps[c - 1] = True
    if n and err.any():
        k = max(top_min, int(np.ceil(top_frac * n)))
        thr = float(np.partition(err, n - k)[n - k]) if k < n else 0.0
        high_err = err >= max(thr, WS_ERROR_FAIL_FT) if thr > 0 else err >= WS_ERROR_FAIL_FT
    else:
        high_err = np.zeros(n, dtype=bool)
    pick = near & (high_err | caps)
    rows = []
    if pick.any():
        for c in np.argsort(-np.where(pick, drop, -1.0)):
            if not pick[c]:
                break
            rows.append({
                "cell": int(c),
                "cell_1": int(c) + 1,
                "bed_drop_ft": _round(float(drop[c]), 2),
                "ws_error_ft": _round(float(err[c]), 3),
                "iteration_cap": bool(caps[c]),
            })
            if len(rows) >= 200:
                break
    return {
        "n_flagged": int(pick.sum()),
        "n_channel_near": int(near.sum()),
        "max_bed_drop_ft": _round(float(drop.max()), 2) if n else None,
        "cells": rows[:WORST_N] if rows else [],
        "all": rows,
    }


def storage_remaining(volume, outflow_series=None):
    """Share of inflow still stored at the end, and whether the outflow is still rising."""
    if not volume:
        return None
    vin = _num(volume.get("inflow"))
    start = _num(volume.get("start")) or 0.0
    end = _num(volume.get("end"))
    if vin is None or vin <= 0 or end is None:
        return None
    frac = (end - start) / vin
    rising = _outflow_rising(outflow_series) if outflow_series is not None else None
    rec = {
        "storage_frac": _round(frac, 4),
        "start": start,
        "end": end,
        "inflow": vin,
        "outflow": _num(volume.get("outflow")),
        "outflow_pct": _num(volume.get("outflow_pct")),
        "outflow_rising": rising,
        "warn": bool(frac > STORAGE_WARN_FRAC or rising),
    }
    return rec


# --- HDF readers -------------------------------------------------------------------------
def _open(hdf):
    return hecras._open_hdf(hdf)


def _cell_count(f, area, fallback):
    return he._real_cell_count(f, area, fallback)


def _ds(cat, keys, **kw):
    hits = cat.find(keys, **kw)
    return hits[0] if hits else None


def _arr(item):
    if item is None:
        return None
    return np.asarray(hecras._read(item[1]))


def _field_key(s):
    return re.sub(r"[^a-z0-9]+", " ", hecras._norm(s)).strip()


def _names_from_table(arr, prefer=None, fallback=True):
    """Name-like field of a compound HDF table as a list of str.

    `prefer` is tried first (punctuation-insensitive). A trailing 'name' fallback is
    off when `fallback=False`, so a Culvert Groups `Name` is not treated as the
    SA/2D connection."""
    if arr is None or not getattr(arr.dtype, "names", None):
        return []
    prefer = prefer or ("name", "connection", "sa 2d connection", "conn name")
    low = {_field_key(n): n for n in arr.dtype.names}
    key = next((low[p] for p in (_field_key(p) for p in prefer) if p in low), None)
    if key is None:
        key = next((n for n in arr.dtype.names if "connection" in _field_key(n)), None)
    if key is None and fallback:
        key = next((n for n in arr.dtype.names if "name" in _field_key(n)), None)
    if key is None:
        return []
    return [hecras._text(v).strip() for v in arr[key]]


def _field(arr, *cands):
    if arr is None or not getattr(arr.dtype, "names", None):
        return None
    low = {hecras._norm(n): n for n in arr.dtype.names}
    for c in cands:
        if hecras._norm(c) in low:
            return np.asarray(arr[low[hecras._norm(c)]])
    for n in arr.dtype.names:
        nn = hecras._norm(n)
        if any(hecras._norm(c) in nn for c in cands):
            return np.asarray(arr[n])
    return None


def _int_cells(arr):
    """Integer cell ids from a 1-d / 2-d / compound dataset. -1 and NaN dropped later."""
    if arr is None:
        return None
    if getattr(arr.dtype, "names", None):
        col = _field(arr, "cell", "cells", "cell index", "cell indexes")
        return None if col is None else np.asarray(col)
    a = np.asarray(arr)
    if a.dtype.kind in "OUS":
        return None
    return a


def _barrel_cell_map(arr):
    """Map barrel-row index -> [cell ids] from Barrels Upstream/Downstream Cells.

    RAS 6.6 writes a compound table (Structure ID, Culv Group ID, Barrel ID, Cell
    Index) with one row per connected cell, so row i is not barrel i. Barrel ID is
    the 0-based index in Barrels/Attributes. A 1-d / 2-d int array (tests) has no
    map and the caller indexes by barrel row."""
    if arr is None or not getattr(arr.dtype, "names", None):
        return None
    cell = _field(arr, "cell index", "cell", "cells", "cell indexes")
    bid = _field(arr, "barrel id", "barrel")
    if cell is None or bid is None:
        return None
    from collections import defaultdict
    out = defaultdict(list)
    for i in range(len(np.atleast_1d(cell))):
        try:
            b, c = int(np.atleast_1d(bid)[i]), int(np.atleast_1d(cell)[i])
        except (TypeError, ValueError, IndexError):
            continue
        if c >= 0:
            out[b].append(c)
    return dict(out)


def _structures_connection_names(cat):
    """Geometry/Structures/Attributes Connection names, indexed by Structure ID."""
    hits = cat.find("attributes", exact=True, under="structures")
    for p, o in hits:
        pl = p.replace("\\", "/").lower()
        if "culvert" in pl or "barrel" in pl or "bridge" in pl:
            continue
        names = _names_from_table(_arr((p, o)), prefer=("connection", "sa 2d connection",
                                                         "node name", "groupname"))
        if names:
            return names
    return []


def _polylines(cat, under=None, area=None):
    """HEC-RAS polyline tables: Attributes.Name + Polyline Info (start, count) + Points.

    Each Polyline Points dataset is paired with Info / Attributes in the same group, so two
    Break Lines folders (channel and breach) are both read."""
    pts_hits = cat.find(("polyline", "points"), under=under, area=area)
    if not pts_hits:
        pts_hits = cat.find("polyline points", under=under, area=area)
    info_hits = cat.find(("polyline", "info"), under=under, area=area)
    att_hits = cat.find("attributes", exact=True, under=under, area=area)
    out = []
    for ppath, pobj in pts_hits:
        geo = ppath.rsplit("/", 1)[0]
        info_hit = next((h for h in info_hits if h[0].rsplit("/", 1)[0] == geo), None)
        att_hit = next((h for h in att_hits if h[0].rsplit("/", 1)[0] == geo), None)
        if info_hit is None:
            continue
        pts = np.asarray(hecras._read(pobj), float)
        if pts.ndim == 1:
            pts = pts.reshape(-1, 2)
        if pts.ndim != 2 or pts.shape[1] < 2:
            continue
        info = np.asarray(hecras._read(info_hit[1]))
        names = _names_from_table(_arr(att_hit)) if att_hit is not None else []
        for i, row in enumerate(np.atleast_1d(info)):
            if getattr(row, "dtype", None) is not None and getattr(row.dtype, "names", None):
                start = int(row[row.dtype.names[0]])
                count = int(row[row.dtype.names[1]]) if len(row.dtype.names) > 1 else 0
            else:
                row = np.atleast_1d(row)
                start = int(row[0])
                count = int(row[1]) if len(row) > 1 else 0
            if count <= 0 or start < 0:
                continue
            xy = pts[start:start + count, :2]
            if len(xy) < 2:
                continue
            name = names[i] if i < len(names) else "line {}".format(i + 1)
            out.append({"name": name, "line": xy})
    return out


def _break_and_bc_lines(cat, area):
    """Breaklines and boundary-condition polylines of the 2D area, plus channel-only lines."""
    breaks, bcs = [], []
    for under, bucket in (("break line", breaks), ("breakline", breaks),
                          ("boundary condition", bcs), ("bc line", bcs)):
        try:
            hits = _polylines(cat, under=under, area=area)
            if not hits:
                hits = _polylines(cat, under=under)
            bucket.extend(hits)
        except Exception:                                # noqa - optional tables
            pass
    # de-dupe by name + first point
    def uniq(rows):
        seen, out = set(), []
        for r in rows:
            k = (r["name"], round(float(r["line"][0, 0]), 2), round(float(r["line"][0, 1]), 2))
            if k in seen:
                continue
            seen.add(k)
            out.append(r)
        return out
    breaks, bcs = uniq(breaks), uniq(bcs)
    channel = [r for r in breaks if is_channel_name(r["name"])]
    return breaks, bcs, channel


def _inv_at(arr, i):
    if arr is None:
        return None
    a = np.atleast_1d(arr)
    if i >= len(a):
        return None
    return _num(a[i])


def _sig_atom(arr, i):
    """Stable per-row token for grouping: a number to 4 dp, else a lowercased string."""
    if arr is None:
        return None
    v = _inv_at(arr, i)
    if v is not None:
        return round(float(v), 4)
    a = np.atleast_1d(arr)
    if i >= len(a):
        return None
    try:
        t = hecras._text(a[i])
    except Exception:
        t = str(a[i])
    t = (t or "").strip().lower()
    return t or None


def _same_num(a, b, tol=0.02):
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= tol


def _count_list(counts):
    if counts is None:
        return None
    try:
        c = [max(1, int(x)) for x in np.atleast_1d(counts)]
    except (TypeError, ValueError):
        return None
    return c or None


def _expand_by_counts(arr, counts, n):
    """Repeat per-group values across each group's barrels. Leave per-barrel arrays alone."""
    c = _count_list(counts)
    if arr is None or not c or sum(c) != int(n or 0):
        return arr
    a = list(arr) if isinstance(arr, list) else np.atleast_1d(arr).tolist()
    if len(a) != len(c):
        return arr
    out = []
    for gi, nb in enumerate(c):
        out.extend([a[gi]] * nb)
    return out


def _indexes_from_group_counts(n, names, counts):
    """Map barrel rows onto Culvert Groups when Number of Barrels partitions n.

    `names` may be per-group or per-barrel connection names (Connection= in the .g01).
    Per-barrel names are sampled at the first barrel of each group so a later group is
    not given the previous group's barrel name."""
    c = _count_list(counts)
    if not c or sum(c) != int(n or 0):
        return None
    names = list(names or [])
    if len(names) == int(n or 0) and len(names) != len(c):
        sampled, k = [], 0
        for nb in c:
            sampled.append(names[k] if k < len(names) else (names[-1] if names else ""))
            k += nb
        names = sampled
    out = []
    nxt = {}
    for gi, nb in enumerate(c):
        if gi < len(names):
            name = names[gi]
        elif names:
            name = names[-1]
        else:
            name = ""
        idx = nxt.get(name, 0)
        nxt[name] = idx + 1
        out.extend([idx] * nb)
    return out


def culvert_group_indexes(n, names, inv_us, inv_ds, extras=None):
    """Per HDF barrel row, the Connection Culv= index under that connection.

    Consecutive barrels are one culvert group when the connection name, both inverts, and
    the optional group extras (length, rise, span, n, shape) all match — one
    `Connection Culv=` line with barrel count > 1. Two groups can share inverts and still
    differ in size or losses; extras keep those as separate Culv indexes."""
    extras = list(extras or [])
    last = {}
    nxt = {}
    out = []
    for i in range(int(n or 0)):
        name = names[i] if i < len(names) else "barrel {}".format(i + 1)
        u, d = _inv_at(inv_us, i), _inv_at(inv_ds, i)
        extra = tuple(_sig_atom(a, i) for a in extras)
        prev = last.get(name)
        if (prev is not None and _same_num(prev[0], u) and _same_num(prev[1], d)
                and prev[2] == extra):
            gi = prev[3]
        else:
            gi = nxt.get(name, 0)
            nxt[name] = gi + 1
        last[name] = (u, d, extra, gi)
        out.append(gi)
    return out


def _barrels_from_hdf(cat, f):
    """Barrel ends and the cells HEC-RAS connected them to, from Geometry/Structures."""
    us = _ds(cat, ("upstream", "cells"), under="culvert") or \
        _ds(cat, ("upstream", "cells"), under="barrel")
    ds = _ds(cat, ("downstream", "cells"), under="culvert") or \
        _ds(cat, ("downstream", "cells"), under="barrel")
    if us is None and ds is None:
        us = _ds(cat, ("upstream", "cells"), under="structures")
        ds = _ds(cat, ("downstream", "cells"), under="structures")
    att = _ds(cat, "attributes", exact=True, under="barrel") or \
        _ds(cat, "attributes", exact=True, under="culvert groups")
    grp = _ds(cat, "attributes", exact=True, under="culvert groups")
    us_a, ds_a = _int_cells(_arr(us)), _int_cells(_arr(ds))
    us_map, ds_map = _barrel_cell_map(_arr(us)), _barrel_cell_map(_arr(ds))
    att_a = _arr(att)
    grp_a = _arr(grp)
    struct_names = _structures_connection_names(cat)
    sid_col = _field(att_a, "structure id")
    gid_col = _field(att_a, "culvert group id", "culv group id", "group id")
    conn_prefer = ("sa 2d connection", "connection", "conn name")
    names = (_names_from_table(att_a, prefer=conn_prefer)
             or _names_from_table(grp_a, prefer=conn_prefer)
             or _names_from_table(att_a) or _names_from_table(grp_a))
    if struct_names and sid_col is not None:
        sid_names = []
        for i, sid in enumerate(np.atleast_1d(sid_col)):
            try:
                s = int(sid)
            except (TypeError, ValueError):
                s = -1
            if 0 <= s < len(struct_names) and struct_names[s]:
                sid_names.append(struct_names[s])
            elif i < len(names):
                sid_names.append(names[i])
            else:
                sid_names.append("")
        if any(sid_names):
            names = sid_names
    grp_conn = _names_from_table(grp_a, prefer=conn_prefer, fallback=False)
    inv_us = _field(att_a, "us invert", "upstream invert", "invert us", "inlet invert")
    inv_ds = _field(att_a, "ds invert", "downstream invert", "invert ds", "outlet invert")
    # Culvert Groups inverts are per group. Join them by Culvert Group ID when that
    # column exists; otherwise they are expanded by barrel counts below.
    if gid_col is None:
        if inv_us is None:
            inv_us = _field(grp_a, "us invert", "upstream invert", "invert us")
        if inv_ds is None:
            inv_ds = _field(grp_a, "ds invert", "downstream invert", "invert ds")
    length = _field(att_a, "length", "culvert length") or _field(grp_a, "length", "culvert length")
    rise = _field(att_a, "rise", "height", "diameter") or _field(grp_a, "rise", "height", "diameter")
    span = _field(att_a, "span", "width") or _field(grp_a, "span", "width")
    mann = _field(att_a, "mannings n", "n value", "roughness") or _field(grp_a, "mannings n", "n value")
    shape = _field(att_a, "shape") or _field(grp_a, "shape")
    counts = _field(grp_a, "barrels", "number of barrels", "num barrels", "n barrels")
    # how many barrels? RAS 6.6 US/DS Cells tables have one row per connected cell, not
    # per barrel — count Barrels/Attributes (or inverts/names) when a Barrel ID map exists.
    n = 0
    sized = [inv_us, inv_ds, names, att_a]
    if not (us_map or ds_map):
        sized.extend([us_a, ds_a])
    for a in sized:
        if a is None:
            continue
        n = max(n, len(a) if not isinstance(a, list) else len(a))
    if n == 0:
        return []
    c = _count_list(counts)
    if c and sum(c) == n:
        if grp_conn and len(grp_conn) == len(c):
            names = _expand_by_counts(grp_conn, counts, n) or names
        names = _expand_by_counts(names, counts, n) or names
        inv_us = _expand_by_counts(inv_us, counts, n)
        inv_ds = _expand_by_counts(inv_ds, counts, n)
        length = _expand_by_counts(length, counts, n)
        rise = _expand_by_counts(rise, counts, n)
        span = _expand_by_counts(span, counts, n)
        mann = _expand_by_counts(mann, counts, n)
        shape = _expand_by_counts(shape, counts, n)

    def row_cells(arr, mapped, i):
        if mapped is not None:
            return list(mapped.get(i) or [])
        if arr is None or i >= (arr.shape[0] if hasattr(arr, "shape") else len(arr)):
            return []
        row = np.atleast_1d(arr[i])
        out = []
        for v in row.ravel().tolist():
            try:
                c = int(v)
            except (TypeError, ValueError):
                continue
            if c >= 0:
                out.append(c)
        return out

    if gid_col is not None and grp_a is not None:
        # Barrels/Attributes Culvert Group ID is the Culvert Groups row. Pull that
        # group's inverts when the barrel table itself has none.
        for i, gid in enumerate(np.atleast_1d(gid_col)):
            try:
                g = int(gid)
            except (TypeError, ValueError):
                continue
            if inv_us is None or (i < len(np.atleast_1d(inv_us)) and _inv_at(inv_us, i) is None):
                got = _inv_at(_field(grp_a, "us invert", "upstream invert", "invert us"), g)
                if got is not None:
                    if inv_us is None:
                        inv_us = [None] * n
                    elif not isinstance(inv_us, list):
                        inv_us = list(np.atleast_1d(inv_us))
                    while len(inv_us) < n:
                        inv_us.append(None)
                    inv_us[i] = got
            if inv_ds is None or (i < len(np.atleast_1d(inv_ds)) and _inv_at(inv_ds, i) is None):
                got = _inv_at(_field(grp_a, "ds invert", "downstream invert", "invert ds"), g)
                if got is not None:
                    if inv_ds is None:
                        inv_ds = [None] * n
                    elif not isinstance(inv_ds, list):
                        inv_ds = list(np.atleast_1d(inv_ds))
                    while len(inv_ds) < n:
                        inv_ds.append(None)
                    inv_ds[i] = got

    group_names = grp_conn if (c and grp_conn and len(grp_conn) == len(c)) else names
    group_i = _indexes_from_group_counts(n, group_names, counts)
    if group_i is None:
        group_i = culvert_group_indexes(
            n, names, inv_us, inv_ds, extras=[length, rise, span, mann, shape])
    barrels = []
    for i in range(n):
        name = names[i] if i < len(names) else "barrel {}".format(i + 1)
        origin = "guess" if is_guessed_name(name) else "surveyed"
        culvert_i = group_i[i]
        for end, cells, invs in (("us", row_cells(us_a, us_map, i), inv_us),
                                 ("ds", row_cells(ds_a, ds_map, i), inv_ds)):
            inv = None
            if invs is not None and i < len(np.atleast_1d(invs)):
                inv = _num(np.atleast_1d(invs)[i])
            barrels.append({
                "connection": name,
                "culvert": "",
                "culvert_i": culvert_i,
                "length": _inv_at(length, i),
                "rise": _inv_at(rise, i),
                "end": end,
                "invert_ft": inv,
                "cells": cells,
                "origin": origin,
            })
    return barrels


def _ws_error(cat, area, n):
    err = cat.find(("maximum", "water surface", "error"), area=area)
    if not err:
        return None
    v, _ = hecras._values(hecras._read(err[0][1]))
    v = hecras._clean(np.asarray(v, float).reshape(-1))
    return v[:n]


_OUTFLOW_BASE_RE = re.compile(r"(?:^|[^\w])out(?:flow)?(?:$|[^\w])")


def _is_outflow_dataset(path):
    """True when the dataset *name* (not an 'Output' folder) looks like an outflow series."""
    base = hecras._norm((path or "").rsplit("/", 1)[-1])
    if "inflow" in base:
        return False
    return "outflow" in base or bool(_OUTFLOW_BASE_RE.search(base))


def _nansum_keep_empty(a, axis):
    """Sum along `axis`. An all-missing slice stays NaN (numpy nansum would make it 0)."""
    a = np.asarray(a, float)
    tot = np.asarray(np.nansum(a, axis=axis), float)
    tot[~np.any(np.isfinite(a), axis=axis)] = np.nan
    return tot


def _series_vs_time(a):
    """One value per time step. 1-D is already vs time. 2-D is always (times, faces):
    sum the faces. Do not flatten, and do not treat two time rows as a summary table.
    RAS sentinels (<= -9998) become NaN. An all-missing time step stays NaN, not 0."""
    a = hecras._clean(np.asarray(a, float))
    a = np.squeeze(a)
    if a.ndim == 0:
        return None
    if a.ndim == 1:
        return a
    if a.ndim == 2:
        return _nansum_keep_empty(a, axis=1)
    return _nansum_keep_empty(a, axis=tuple(range(1, a.ndim)))


def _outflow_rising(series):
    """True when the last two *consecutive* finite samples rise. Trailing missing
    samples are dropped. A hole before the last sample is unknown, not a rise from 0."""
    s = _series_vs_time(series)
    if s is None:
        return None
    s = np.asarray(s, float)
    i = len(s)
    while i > 0 and not np.isfinite(s[i - 1]):
        i -= 1
    s = s[:i]
    if len(s) < 2 or not np.isfinite(s[-2]):
        return None
    return bool(s[-1] > s[-2] + abs(s[-2]) * 1e-6 + 1e-9)


def _outflow_series(cat):
    """Total outflow vs time: every matching Boundary Flux dataset of the same length,
    summed. A 2-D series is summed across faces, not flattened. Missing samples stay
    missing (not zero)."""
    parts = []
    for p, o in cat.find(("boundary", "flux"), under="time series"):
        if not _is_outflow_dataset(p):
            continue
        s = _series_vs_time(hecras._read(o))
        if s is None:
            continue
        s = np.asarray(s, float)
        if len(s) >= 2:
            parts.append(s)
    if not parts:
        return None
    n = max(len(s) for s in parts)
    same = [s for s in parts if len(s) == n]
    if not same:
        return None
    if len(same) == 1:
        return same[0]
    return _nansum_keep_empty(np.vstack(same), axis=0)


def _messages_from_cat(cat):
    hits = cat.find("compute messages")
    if not hits:
        return ""

    def _rank(path):
        p = (path or "").lower()
        if "(text)" in p or p.endswith("text"):
            return 0
        if "(rtf)" in p or "rtf" in p.rsplit("/", 1)[-1]:
            return 2
        return 1

    hits = sorted(hits, key=lambda h: (_rank(h[0]), len(h[0])))
    return _plain_compute_text(he._h5_text(hecras._read(hits[0][1])))


def _unit_to_ft(cat, path, fallback="us"):
    u = cat.units_of(path) if path else None
    u = u or fallback
    return 1.0 if u != "si" else 1.0 / 0.3048


# --- report ------------------------------------------------------------------------------
def _status_of(checks):
    rank = {"pass": 0, "warn": 1, "fail": 2, "skip": -1}
    st = "pass"
    for c in checks:
        if rank.get(c.get("status"), 0) > rank[st]:
            st = c["status"]
    return st


def _add(checks, name, status, text, extra=None):
    rec = {"name": name, "status": status, "text": text}
    if extra:
        rec.update(extra)
    checks.append(rec)


def health_patch(report):
    """Fields run_health.assess reads off hecras_quality (safe to merge into that dict)."""
    if not report:
        return {}
    st = report.get("storage") or {}
    it = report.get("messages") or {}
    err = report.get("ws_error") or {}
    out = {
        "storage_frac": st.get("storage_frac"),
        "outflow_rising": st.get("outflow_rising"),
        "iteration_cap_count": it.get("iteration_cap_count"),
        "iteration_cap_cells": it.get("iteration_cap_cells"),
        "qa_status": report.get("status"),
        "qa_n_inverts": len(report.get("inverts") or []),
        "qa_n_size_jumps_priority": (report.get("size_jumps") or {}).get("n_priority"),
    }
    mx = err.get("max_ft", report.get("max_ws_error_ft"))
    if mx is not None:
        out["max_ws_error_ft"] = mx
    return out


def log_lines(report):
    out = []
    if not report:
        return out
    out.append("HEC-RAS QA: {} ({}).".format(report.get("status", "?").upper(),
                                             "; ".join(
                                                 "{} {}".format(c["name"], c["status"])
                                                 for c in report.get("checks") or [])))
    for c in report.get("checks") or []:
        if c.get("status") in ("warn", "fail"):
            out.append("HEC-RAS QA {}: {} - {}".format(c["status"].upper(), c["name"],
                                                       c["text"]))
    return out


def assess(hdf, messages_text=None, g01=None, area=None, units_fallback=None):
    """Read-only QA of a plan HDF (path or open h5py-like file)."""
    notes = []
    checks = []
    report = {
        "tool": "DamSafety Runner HEC-RAS QA",
        "runner_version": plugin_version(),
        "date": datetime.date.today().isoformat(),
        "hdf": os.path.abspath(hdf) if isinstance(hdf, str) else None,
        "g01": os.path.abspath(g01) if g01 else None,
        "read_only": True,
        "thresholds": {
            "size_jump_ratio": SIZE_JUMP_RATIO,
            "size_jump_near_cells": SIZE_JUMP_NEAR_CELLS,
            "invert_margin_ft": FIT_MARGIN_FT,
            "weir_raise_ft": WEIR_RAISE_FT,
            "ws_error_warn_ft": WS_ERROR_WARN_FT,
            "ws_error_fail_ft": WS_ERROR_FAIL_FT,
            "storage_warn_frac": STORAGE_WARN_FRAC,
            "steep_near_ft": STEEP_NEAR_FT,
        },
        "notes": notes,
        "checks": checks,
        "features": [],
    }
    try:
        f, close = _open(hdf)
    except hecras.HecRasError as e:
        notes.append(str(e))
        report["status"] = "skip"
        _add(checks, "hdf", "skip", str(e))
        return report
    try:
        cat = hecras.Catalog(f)
        try:
            lay = hecras.discover(cat, area)
        except hecras.HecRasError as e:
            notes.append(str(e))
            report["status"] = "skip"
            _add(checks, "hdf", "skip", str(e))
            return report
        area_name = lay["area"]
        xy = np.asarray(hecras._read(lay["centers"][1]), dtype=np.float64)
        z = hecras._clean(np.asarray(hecras._read(lay["min_elev"][1]), float).reshape(-1))
        n_xy = len(xy) if xy.ndim == 2 else 0
        n = _cell_count(f, area_name, min(len(z), n_xy) if n_xy else len(z))
        n = min(n, len(z), n_xy) if n_xy else min(n, len(z))
        xy = xy[:n, :2] if n_xy else np.zeros((n, 2))
        z = z[:n]
        to_ft = _unit_to_ft(cat, lay["min_elev"][0], units_fallback or "us")
        report["to_ft"] = to_ft
        report["units"] = "si" if to_ft != 1.0 else "us"
        z_ft = z * to_ft
        faces = _arr(lay["face_cells"]) if lay.get("face_cells") else None
        area_hit = cat.find("cells surface area", area=area_name)
        areas = _arr(area_hit[0]) if area_hit else None
        if areas is not None:
            areas = np.asarray(areas, float).reshape(-1)[:n]
        breaks, bcs, channel = _break_and_bc_lines(cat, area_name)
        near_lines = [r["line"] for r in breaks + bcs]
        chan_lines = [r["line"] for r in channel]

        # 1. cell-size jumps
        if areas is not None and faces is not None:
            jumps = size_jumps(areas, faces, xy, near_lines, n=n)
            report["size_jumps"] = {k: v for k, v in jumps.items() if k != "cell_ratio"}
            mx = jumps["max_ratio"]
            if mx is None:
                _add(checks, "size jump", "skip", "no finite cell areas")
            elif jumps["n_priority"]:
                w = jumps["worst"][0]
                _add(checks, "size jump", "warn",
                     "largest neighbour area ratio {}x ({} faces over {}x, {} of them within "
                     "{:g} cells of a BC or breakline); worst cells {} / {} at {:.1f}x".format(
                         mx, jumps["n_faces_over"], SIZE_JUMP_RATIO, jumps["n_priority"],
                         SIZE_JUMP_NEAR_CELLS, w["cells"][0], w["cells"][1], w["ratio"]))
            elif jumps["n_faces_over"]:
                _add(checks, "size jump", "warn",
                     "largest neighbour area ratio {}x ({} faces over {}x); none next to a "
                     "BC or breakline".format(mx, jumps["n_faces_over"], SIZE_JUMP_RATIO))
            else:
                _add(checks, "size jump", "pass",
                     "largest neighbour area ratio {}x (limit {}x)".format(mx, SIZE_JUMP_RATIO))
            seen = set()
            for r in list(jumps["worst"]) + [x for x in jumps["jumps"] if x["priority"]]:
                key = tuple(r["cells"])
                if key in seen:
                    continue
                seen.add(key)
                report["features"].append({
                    "kind": "cell", "check": "size jump",
                    "cell": r["cells"][0], "severity": "priority" if r["priority"] else "warn",
                    "ratio": r["ratio"], "cells_1": r["cells_1"],
                })
        else:
            _add(checks, "size jump", "skip",
                 "plan HDF has no Cells Surface Area or Faces Cell Indexes")
            notes.append("Size jumps need Geometry/.../Cells Surface Area and Faces Cell Indexes.")

        # 3. compute messages (needed to tell 0- vs 1-based barrel cell ids)
        text = messages_text if messages_text is not None else _messages_from_cat(cat)
        if not text and isinstance(hdf, str):
            base = os.path.basename(hdf)
            m = re.match(r"(.+)\.p(\d+)\.(?:tmp\.)?hdf$", base, re.I)
            if m:
                cm = he.compute_messages(os.path.dirname(hdf), m.group(1), m.group(2))
                text = cm.get("text") or ""
                if cm.get("source"):
                    report["messages_source"] = cm["source"]
        msg = scale_messages_to_ft(parse_compute_messages(text), to_ft)
        report["messages"] = {k: v for k, v in msg.items() if k != "iteration_caps"}
        report["messages"]["iteration_caps_head"] = (msg.get("iteration_by_cell") or [])[:WORST_N]

        # 2. culvert inverts vs HEC-RAS connected cells
        raw_barrels = _barrels_from_hdf(cat, f)
        if to_ft != 1.0:
            for b in raw_barrels:
                if b.get("invert_ft") is not None:
                    b["invert_ft"] = b["invert_ft"] * to_ft
        barrels = align_barrel_cells(raw_barrels, n, messages=msg, cell_min=z_ft)
        report["barrels_read"] = len(barrels)
        report["hdf_cell_base"] = (barrels[0].get("hdf_cell_base") if barrels else 0)
        inverts = invert_vs_connected_cells(barrels, z_ft)
        report["inverts"] = inverts
        if not barrels:
            _add(checks, "culvert invert", "skip",
                 "no Culvert Groups / Barrels cell tables in the geometry")
        elif not inverts:
            _add(checks, "culvert invert", "pass",
                 "{} barrel ends, none below the cells HEC-RAS connected".format(len(barrels)))
        else:
            worst = max(inverts, key=lambda r: r.get("deficit_ft") or 0)
            _add(checks, "culvert invert", "warn",
                 "{} barrel end(s) below the connected 2D cell (worst {} {} {} ft below cell(s) "
                 "{}; HEC-RAS cell min {:.2f} to {:.2f} ft)".format(
                     len(inverts), worst["connection"], worst["end"], worst["deficit_ft"],
                     ", ".join(str(c) for c in worst["cells"]),
                     worst["lowest_cell_min_ft"], worst["highest_cell_min_ft"]))
            for r in inverts:
                report["features"].append({
                    "kind": "structure", "check": "culvert invert",
                    "connection": r["connection"], "end": r["end"],
                    "cells_1": r["cells_1"], "severity": "warn",
                    "invert_ft": r["invert_ft"], "proposed_ft": r["proposed_ft"],
                    "origin": r["origin"],
                })

        # 3. compute messages (parsed above so barrel cell numbering can use them)
        # merge message inverts that the barrel table missed
        seen = {(r["connection"].lower(), r["end"], (r.get("cells") or [None])[0]) for r in inverts}
        extra = 0
        for mrec in msg["inverts_below_cell"]:
            key = (mrec["connection"].lower(), mrec["end"], mrec["cell_1"])
            if key in seen:
                continue
            extra += 1
            report["features"].append({
                "kind": "structure", "check": "culvert invert (compute message)",
                "connection": mrec["connection"], "end": mrec["end"],
                "cells_1": [mrec["cell_1"]], "severity": "warn",
                "invert_ft": mrec["invert_ft"], "cell_elev_ft": mrec["cell_elev_ft"],
            })
        n_weir = sum(1 for w in msg["weir_raised"] if w.get("flag"))
        if msg["inverts_below_cell"] or n_weir or extra:
            _add(checks, "compute messages", "warn",
                 "{} 'lower than the cell' invert warning(s), {} weir raise(s) of at least "
                 "{:g} ft".format(len(msg["inverts_below_cell"]), n_weir, WEIR_RAISE_FT))
        elif text:
            _add(checks, "compute messages", "pass",
                 "no invert-below-cell or weir-raised warnings parsed")
        else:
            _add(checks, "compute messages", "skip", "no compute messages in the plan HDF")
        for w in msg["weir_raised"]:
            if w.get("flag"):
                report["features"].append({
                    "kind": "structure", "check": "weir raised",
                    "station": w["station"], "raise_ft": w["raise_ft"], "severity": "warn",
                })
        if msg["iteration_cap_count"]:
            head = msg["iteration_by_cell"][:3]
            bits = ", ".join("cell {} x{}".format(h["cell_1"], h["count"]) for h in head) or \
                "ungrouped"
            _add(checks, "iteration caps", "warn",
                 "{:,} maximum-iteration record(s) in {:,} cell(s) ({})".format(
                     msg["iteration_cap_count"], msg["iteration_cap_cells"], bits))
        else:
            _add(checks, "iteration caps", "pass" if text else "skip",
                 "no maximum-iteration records" if text else "no compute messages")

        # 4. steep channel faces (post-run join)
        err = _ws_error(cat, area_name, n)
        if err is not None:
            err_ft = np.abs(err) * to_ft
            report["ws_error"] = {
                "max_ft": _round(float(np.nanmax(err_ft)) if np.isfinite(err_ft).any() else 0, 3),
                "n_over_1ft": int(np.sum(err_ft >= WS_ERROR_FAIL_FT)),
                "n_over_0p1ft": int(np.sum(err_ft >= WS_ERROR_WARN_FT)),
            }
            report["max_ws_error_ft"] = report["ws_error"]["max_ft"]
        cap_cells_1 = msg.get("iteration_cap_cell_ids") or [
            h["cell_1"] for h in msg["iteration_by_cell"] if h.get("cell_1") is not None]
        cap_cells_0 = mesh_cells_from_messages(cap_cells_1, n)
        near_model = STEEP_NEAR_FT / to_ft if to_ft else STEEP_NEAR_FT
        if faces is not None:
            steep = steep_channel_faces(z_ft, faces, xy, chan_lines, error_ft=err_ft
                                        if err is not None else None,
                                        cap_cells=cap_cells_0, n=n, near_ft=near_model)
            report["steep_faces"] = {k: v for k, v in steep.items() if k != "all"}
            if not chan_lines:
                _add(checks, "steep channel faces", "skip",
                     "no channel breakline in the geometry (plain steepness is not flagged)")
            elif err is None and not cap_cells_1:
                _add(checks, "steep channel faces", "skip",
                     "no cell WSE error and no iteration-cap records to join with")
            elif steep["n_flagged"]:
                w = steep["cells"][0]
                _add(checks, "steep channel faces", "warn",
                     "{} channel cell(s) with a steep neighbour bed and a high WSE error or "
                     "iteration cap (worst cell {} drop {} ft, WSE error {} ft)".format(
                         steep["n_flagged"], w["cell"], w["bed_drop_ft"], w["ws_error_ft"]))
                for r in steep["cells"]:
                    report["features"].append({
                        "kind": "cell", "check": "steep channel face",
                        "cell": r["cell"], "severity": "flag",
                        "bed_drop_ft": r["bed_drop_ft"], "ws_error_ft": r["ws_error_ft"],
                    })
            else:
                _add(checks, "steep channel faces", "pass",
                     "no channel cell near a breakline with both a steep face and a high "
                     "WSE error / iteration cap")
        else:
            _add(checks, "steep channel faces", "skip", "no Faces Cell Indexes")

        # 5. volume / storage / WSE (run_health grades these too)
        try:
            vol = he.volume_accounting(f)
        except Exception as e:                               # noqa - a report, not a gate
            vol = None
            notes.append("Volume accounting: {}: {}".format(type(e).__name__, e))
        report["volume"] = vol
        st = storage_remaining(vol, _outflow_series(cat))
        report["storage"] = st
        if vol and _num(vol.get("error_pct")) is not None:
            ep = abs(vol["error_pct"])
            stt = "fail" if ep > 1.0 else "warn" if ep > 0.5 else "pass"
            _add(checks, "volume error", stt,
                 "HEC-RAS volume accounting error {:g}%".format(vol["error_pct"]))
        else:
            _add(checks, "volume error", "skip", "no volume accounting in the plan HDF")
        if st:
            bits = "{:.0%} of inflow still stored at the end".format(st["storage_frac"])
            if st.get("outflow_rising"):
                bits += "; outflow still rising"
            _add(checks, "storage remaining", "warn" if st["warn"] else "pass", bits)
        else:
            _add(checks, "storage remaining", "skip", "no start/end/inflow volume")
        we = report.get("ws_error") or {}
        if we.get("max_ft") is not None:
            mx = we["max_ft"]
            stt = "fail" if mx > WS_ERROR_FAIL_FT else "warn" if mx > WS_ERROR_WARN_FT else "pass"
            _add(checks, "WSE error", stt,
                 "largest cell water-surface error {:g} ft ({} cells over 1 ft)".format(
                     mx, we.get("n_over_1ft") or 0))
        else:
            _add(checks, "WSE error", "skip", "no Maximum Water Surface Error")

        report["area"] = area_name
        report["n_cells"] = n
        report["crs_wkt"] = hecras._text((cat.group_attrs.get("") or {}).get("Projection"))
        report["breaklines"] = [b["name"] for b in breaks]
        report["bc_lines"] = [b["name"] for b in bcs]
        report["channel_breaklines"] = [b["name"] for b in channel]
        # cell xy for GeoJSON
        report["_xy"] = xy
        report["status"] = _status_of(checks)
        return report
    finally:
        close()


def _feature_xy(report, feat):
    xy = report.get("_xy")
    if xy is None:
        return None
    c = feat.get("cell")
    if c is None and feat.get("cells_1"):
        c = int(feat["cells_1"][0]) - 1
    if c is None:
        return None
    c = int(c)
    if 0 <= c < len(xy):
        return [round(float(xy[c, 0]), 2), round(float(xy[c, 1]), 2)]
    return None


def write_geojson(report, path, crs=None):
    feats = []
    for feat in report.get("features") or []:
        xy = _feature_xy(report, feat)
        geom = {"type": "Point", "coordinates": xy} if xy else None
        props = {k: _jsonable(v) for k, v in feat.items()}
        if xy:
            props["x"], props["y"] = xy
        if geom is None:
            continue
        feats.append({"type": "Feature", "geometry": geom, "properties": props})
    doc = {"type": "FeatureCollection", "name": "hecras_qa", "features": feats}
    if crs:
        doc["crs"] = {"type": "name", "properties": {"name": crs}}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1)
    os.replace(tmp, path)
    return len(feats)


def markdown_report(report):
    t = report.get("thresholds") or {}
    L = ["# HEC-RAS QA", "",
         "DamSafety Runner {} · {} · **{}**".format(report.get("runner_version"),
                                                    report.get("date"),
                                                    (report.get("status") or "?").upper()),
         "",
         "Read-only checks of a finished HEC-RAS plan HDF (the `.p##.hdf` with its geometry). "
         "Nothing here edits the original model. Proposed invert reseats go to a **copy** of "
         "the `.g01` and only when `--propose-fixes` is set; surveyed inverts are flagged only.",
         "",
         "| | |", "|---|---|",
         "| Plan HDF | `{}` |".format(report.get("hdf") or ""),
         "| 2D area | {} ({:,} cells) |".format(report.get("area") or "?",
                                                report.get("n_cells") or 0),
         "| Status | **{}** |".format((report.get("status") or "?").upper()),
         ""]
    L += ["## Checks", "",
          "| Check | Status | Finding |", "|---|---|---|"]
    for c in report.get("checks") or []:
        L.append("| {} | {} | {} |".format(c["name"], c["status"].upper(),
                                           str(c["text"]).replace("|", "/")))
    L += ["", "## Thresholds", "",
          "| Check | Rule |", "|---|---|",
          "| Size jump | Neighbour cell-area ratio over {:g}x; priority within {:g} typical "
          "cell sizes of a BC or breakline |".format(t.get("size_jump_ratio", SIZE_JUMP_RATIO),
                                                     t.get("size_jump_near_cells",
                                                           SIZE_JUMP_NEAR_CELLS)),
          "| Culvert invert | Invert below any cell min + {:g} ft on "
          "`Barrels/Upstream Cells` or `Downstream Cells` (HEC-RAS's own tables, not the "
          "Runner's nearest computation point) |".format(t.get("invert_margin_ft", FIT_MARGIN_FT)),
          "| Weir raised | Compute-message raise of at least {:g} ft |".format(
              t.get("weir_raise_ft", WEIR_RAISE_FT)),
          "| WSE error | Warn above {:g} ft, fail above {:g} ft |".format(
              t.get("ws_error_warn_ft", WS_ERROR_WARN_FT),
              t.get("ws_error_fail_ft", WS_ERROR_FAIL_FT)),
          "| Volume error | Existing run_health limits: warn over 0.5 %, fail over 1 % |",
          "| Storage remaining | (Volume Ending − Starting) / inflow; warn over {:.0%} or "
          "if the outflow is still rising |".format(t.get("storage_warn_frac",
                                                          STORAGE_WARN_FRAC)),
          "| Steep channel faces | Flag only: cells within {:g} ft of a channel breakline "
          "that also have a high WSE error or an iteration-cap hit |".format(
              t.get("steep_near_ft", STEEP_NEAR_FT)),
          "| Iteration caps | Count of 'Maximum iteration location' / 2D iteration-cap "
          "records, grouped by cell |",
          ""]
    jumps = report.get("size_jumps") or {}
    if jumps.get("worst"):
        L += ["## Size jumps", "",
              "| Cells | Ratio | Areas | Near BC / breakline |", "|---|---|---|---|"]
        for r in jumps["worst"]:
            L.append("| {} | {}x | {} | {} |".format(
                " / ".join(str(c) for c in r["cells"]), r["ratio"],
                ", ".join(str(a) for a in r["areas"]),
                "yes" if r["priority"] else ""))
        L.append("")
    inv = report.get("inverts") or []
    if inv:
        L += ["## Culvert inverts below the connected cell", "",
              "Cells are the ones on `Barrels/Upstream Cells` and `Downstream Cells`, not "
              "the nearest computation point. Guessed and terrain-derived inverts may be "
              "reseated on a copy (`--propose-fixes` + accept list). Surveyed inverts stay "
              "flagged only.", "",
              "| Connection | End | Origin | Invert (ft) | Connected cells | Cell min "
              "(low / high) | Proposed (ft) |", "|---|---|---|---|---|---|---|"]
        for r in inv:
            L.append("| {} | {} | {} | {} | {} | {} / {} | {} |".format(
                r["connection"], r["end"], r["origin"], r["invert_ft"],
                ", ".join(str(c) for c in r["cells"]),
                r["lowest_cell_min_ft"], r["highest_cell_min_ft"],
                r["proposed_ft"] if r.get("apply") else "flag only"))
        L.append("")
    msg = report.get("messages") or {}
    weirs = [w for w in (msg.get("weir_raised") or []) if w.get("flag")]
    if weirs:
        L += ["## Weir raised (compute messages)", "",
              "| Connection | Station | Raise (ft) |", "|---|---|---|"]
        for w in weirs[:50]:
            L.append("| {} | {} | {} |".format(w.get("connection") or "",
                                               w["station"], w["raise_ft"]))
        L.append("")
    head = msg.get("iteration_caps_head") or msg.get("iteration_by_cell") or []
    if head:
        L += ["## Iteration caps by cell", "",
              "| Cell | Records |", "|---|---|"]
        for h in head[:WORST_N]:
            L.append("| {} | {} |".format(h.get("cell_1"), h.get("count")))
        L.append("")
    steep = (report.get("steep_faces") or {}).get("cells") or []
    if steep:
        L += ["## Steep channel faces (flag only)", "",
              "| Cell | Bed drop (ft) | WSE error (ft) | Iteration cap |", "|---|---|---|---|"]
        for r in steep:
            L.append("| {} | {} | {} | {} |".format(
                r["cell"], r["bed_drop_ft"], r["ws_error_ft"],
                "yes" if r.get("iteration_cap") else ""))
        L.append("")
    if report.get("notes"):
        L += ["## Notes", ""]
        for n in report["notes"]:
            L.append("- " + n)
        L.append("")
    L.append("Outputs: `hecras_qa.json`, this Markdown file, and `hecras_qa.geojson` of flagged "
             "cells and structures.")
    return "\n".join(L) + "\n"


def write_reports(report, out_dir, crs=None):
    """Write the JSON, Markdown and GeoJSON reports. Returns {kind: path}."""
    os.makedirs(out_dir, exist_ok=True)
    slim = {k: v for k, v in report.items() if k != "_xy"}
    paths = {}
    jp = os.path.join(out_dir, QA_JSON)
    tmp = jp + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(_jsonable(slim), f, indent=1)
    os.replace(tmp, jp)
    paths["json"] = jp
    mp = os.path.join(out_dir, QA_MD)
    tmp = mp + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(markdown_report(report))
    os.replace(tmp, mp)
    paths["md"] = mp
    gp = os.path.join(out_dir, QA_GEOJSON)
    write_geojson(report, gp, crs=crs)
    paths["geojson"] = gp
    report["files"] = paths
    return paths


# --- proposed invert copy (explicit flag, never the original) ----------------------------
def read_accept(path):
    """{item_id: proposed_ft or None} from a change-log CSV or a list of ids."""
    out = {}
    if not path:
        return out
    with open(path, encoding="utf-8-sig", newline="") as f:
        text = f.read()
    first = text.splitlines()[0] if text.strip() else ""
    if "item_id" in first and "," in first:
        for r in csv.DictReader(text.splitlines()):
            if str(r.get("accept") or "").strip().lower() in ACCEPT_WORDS:
                iid = (r.get("item_id") or "").strip()
                if iid:
                    out[iid] = _num(r.get("proposed_ft"))
    else:
        for ln in text.splitlines():
            ln = ln.split("#", 1)[0].strip()
            if ln:
                out[ln.split(",")[0].strip()] = None
    return out


def invert_change_items(report):
    """Change-log rows for invert findings. Surveyed inverts cannot be applied."""
    items = []
    for i, r in enumerate(report.get("inverts") or [], 1):
        iid = "{}:{}:{}".format(re.sub(r"[^A-Za-z0-9_.-]+", "_", r["connection"]) or "conn",
                                r["end"], i)
        apply = bool(r.get("apply"))
        items.append({
            "item_id": iid,
            "accept": "",
            "status": ST_SURVEYED if not apply else ST_FLAGGED,
            "connection": r["connection"],
            "culvert_i": int(r.get("culvert_i") or 0),
            "length": r.get("length"),
            "rise": r.get("rise"),
            "end": r["end"],
            "origin": r["origin"],
            "hdf_cells": " ".join(str(c) for c in r.get("cells_1") or []),
            "invert_ft": r["invert_ft"],
            "lowest_cell_min_ft": r["lowest_cell_min_ft"],
            "highest_cell_min_ft": r["highest_cell_min_ft"],
            "proposed_ft": r["proposed_ft"] if apply else None,
            "change_ft": r["change_ft"] if apply else None,
            "reason": ("surveyed invert: flagged only" if not apply else
                       "raise to the highest connected HEC-RAS cell min + {:g} ft".format(
                           FIT_MARGIN_FT)),
        })
    return items


def _rewrite_g01_inverts(text, applied):
    """Replace Connection Culv invert fields for accepted items. `applied` is
    {(connection_lower, culvert_i, end): (old, new, length, rise)}. `culvert_i` is
    the Culv-line index under that Connection=. Length and rise, when known, must
    still match (skip the line rather than write the wrong group). Values are in
    the .g01's own units. Returns (text, n_fields, written_keys)."""
    if not applied:
        return text, 0, set()
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    conn = None
    culv_i = {}
    n = 0
    written = set()
    out = []
    for ln in lines:
        if ln.startswith("Connection="):
            conn = ln.split("=", 1)[1].split(",")[0].strip()
        if conn and ln.startswith("Connection Culv="):
            key_conn = conn.lower()
            i = culv_i.get(key_conn, 0)
            culv_i[key_conn] = i + 1
            parts = ln.split("=")[1].split(",")
            # shape, rise, span, length, n, Ke, exit, chart, scale, inv_up, inv_dn, ...
            if len(parts) >= 11:
                changed = False
                have_len = _num(parts[3]) if len(parts) > 3 else None
                have_rise = _num(parts[1]) if len(parts) > 1 else None
                for end, idx in (("us", 9), ("ds", 10)):
                    rec = applied.get((key_conn, i, end))
                    if not rec:
                        continue
                    old_want, new_native = rec[0], rec[1]
                    have = _num(parts[idx])
                    if old_want is not None and have is not None and abs(have - old_want) > 0.02:
                        continue
                    length_want = rec[2] if len(rec) > 2 else None
                    rise_want = rec[3] if len(rec) > 3 else None
                    if length_want is not None and have_len is not None and \
                            abs(have_len - length_want) > 0.05:
                        continue
                    if rise_want is not None and have_rise is not None and \
                            abs(have_rise - rise_want) > 0.05:
                        continue
                    parts[idx] = "{:.2f}".format(new_native)
                    n += 1
                    changed = True
                    written.add((key_conn, i, end))
                if changed:
                    ln = "Connection Culv=" + ",".join(parts)
        out.append(ln)
    return nl.join(out) + (nl if text.endswith(("\n", "\r")) else ""), n, written


def propose_invert_copy(g01, report, dest, accept=None, overwrite=False):
    """Copy `g01` to `dest` and apply accepted guessed/terrain invert reseats. The input is
    never written. Surveyed inverts stay flagged. Returns the change-log dict."""
    g01 = os.path.abspath(g01)
    dest = os.path.abspath(dest)
    if dest == g01:
        raise ValueError("the invert copy must not be the input .g01")
    if os.path.exists(dest) and not overwrite:
        raise ValueError("refusing to replace {} (pass overwrite=True)".format(dest))
    sha_in = _sha256(g01)
    items = invert_change_items(report)
    accept = dict(accept or {})
    applied_map = {}
    to_ft = _num((report or {}).get("to_ft")) or 1.0
    for it in items:
        if it["status"] == ST_SURVEYED:
            continue
        if it["item_id"] not in accept:
            it["status"] = ST_NOT_ACCEPTED
            continue
        want = accept[it["item_id"]]
        if want is not None and it["proposed_ft"] is not None and \
                abs(want - it["proposed_ft"]) > 0.005:
            it["status"] = ST_STALE
            continue
        it["status"] = ST_ACCEPTED
        it["accept"] = "yes"
        old_native = None if it["invert_ft"] is None else it["invert_ft"] / to_ft
        new_native = None if it["proposed_ft"] is None else it["proposed_ft"] / to_ft
        key = (it["connection"].lower(), int(it.get("culvert_i") or 0), it["end"])
        old_r, new_r = _round(old_native, 2), new_native
        length_r, rise_r = _num(it.get("length")), _num(it.get("rise"))
        rec = (old_r, new_r, length_r, rise_r)
        prev = applied_map.get(key)
        if prev is None:
            applied_map[key] = rec
        else:
            prev_new = prev[1]
            if new_r is not None and (prev_new is None or new_r > prev_new):
                applied_map[key] = (
                    prev[0] if prev[0] is not None else old_r, new_r,
                    prev[2] if len(prev) > 2 and prev[2] is not None else length_r,
                    prev[3] if len(prev) > 3 and prev[3] is not None else rise_r)
    with open(g01, encoding="latin-1", newline="") as f:
        text = f.read()
    new, n_fields, written = _rewrite_g01_inverts(text, applied_map)
    for it in items:
        if it["status"] != ST_ACCEPTED:
            continue
        key = (it["connection"].lower(), int(it.get("culvert_i") or 0), it["end"])
        if key not in written:
            it["status"] = ST_ACCEPT_SKIPPED
            it["reason"] = ("accepted, but the .g01 Culv line did not match "
                            "(connection, index, invert, length or rise)")
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    tmp = dest + ".qa_tmp"
    with open(tmp, "w", encoding="latin-1", newline="") as f:
        f.write(new)
    os.replace(tmp, dest)
    sha_out = _sha256(dest)
    count = {}
    for it in items:
        count[it["status"]] = count.get(it["status"], 0) + 1
    return {
        "tool": "DamSafety Runner HEC-RAS QA invert copy",
        "runner_version": plugin_version(),
        "date": datetime.date.today().isoformat(),
        "input": g01, "input_sha256": sha_in,
        "output": dest, "output_sha256": sha_out,
        "fields_rewritten": n_fields,
        "counts": count,
        "items": items,
        "accepted_ids_not_found": sorted(k for k in accept if k not in {i["item_id"] for i in items}),
    }


def write_change_log(log, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    jp = os.path.join(out_dir, QA_CHANGES_JSON)
    with open(jp, "w", encoding="utf-8") as f:
        json.dump(_jsonable(log), f, indent=1)
    cp = os.path.join(out_dir, QA_CHANGES_CSV)
    with open(cp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, LOG_COLUMNS)
        w.writeheader()
        for it in log.get("items") or []:
            w.writerow({k: it.get(k, "") for k in LOG_COLUMNS})
    log["files"] = {"json": jp, "csv": cp}
    return log["files"]


# --- orchestration -----------------------------------------------------------------------
def find_plan_hdf(path):
    """A plan HDF, or the first one in a dam / project / `_hecras` folder."""
    path = os.path.abspath(path)
    if os.path.isfile(path) and path.lower().endswith(".hdf"):
        return path
    if not os.path.isdir(path):
        raise FileNotFoundError("no such HEC-RAS plan HDF or folder: {}".format(path))
    stage = os.path.join(path, "_hecras", "hecras_stage.json")
    if os.path.isfile(stage):
        try:
            with open(stage, encoding="utf-8") as f:
                st = json.load(f) or {}
            p = st.get("results_hdf")
            if p and os.path.isfile(p):
                return p
        except (OSError, ValueError):
            pass
        keep = os.path.join(path, "_hecras")
        hits = sorted(n for n in os.listdir(keep) if re.search(r"\.p\d+\.hdf$", n, re.I))
        if hits:
            return os.path.join(keep, hits[0])
    hits = []
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for n in files:
            if re.search(r"\.p\d+\.hdf$", n, re.I):
                hits.append(os.path.join(root, n))
        if hits:
            break
    if not hits:
        raise FileNotFoundError("no .p##.hdf in {}".format(path))
    return sorted(hits)[0]


def find_g01(hdf, given=None):
    if given:
        return given
    hdf = os.path.abspath(hdf)
    d, base = os.path.dirname(hdf), os.path.basename(hdf)
    m = re.match(r"(.+)\.p\d+\.(?:tmp\.)?hdf$", base, re.I)
    stem = m.group(1) if m else os.path.splitext(base)[0]
    for n in (stem + ".g01", stem + ".g02", stem + ".g03"):
        p = os.path.join(d, n)
        if os.path.isfile(p):
            return p
    return None


def run_on_plan(path, out_dir=None, g01=None, messages_text=None, propose_fixes=False,
                accept_path=None, overwrite=False, crs=None, units_fallback=None):
    """Assess a plan HDF (or a folder that holds one), write reports, optionally a .g01 copy."""
    hdf = find_plan_hdf(path)
    g01 = find_g01(hdf, g01)
    out_dir = os.path.abspath(out_dir or os.path.dirname(hdf))
    report = assess(hdf, messages_text=messages_text, g01=g01,
                    units_fallback=units_fallback)
    write_reports(report, out_dir, crs=crs)
    if propose_fixes:
        if not g01:
            report.setdefault("notes", []).append(
                "No .g01 next to the plan HDF; invert copy not written.")
        else:
            dest = os.path.join(out_dir, os.path.splitext(os.path.basename(g01))[0] +
                                "_qa_copy.g01")
            accept = read_accept(accept_path) if accept_path else {}
            log = propose_invert_copy(g01, report, dest, accept=accept, overwrite=overwrite)
            write_change_log(log, out_dir)
            report["invert_copy"] = {k: log[k] for k in
                                     ("output", "output_sha256", "counts", "fields_rewritten")
                                     if k in log}
            report["files"] = dict(report.get("files") or {}, changes_csv=os.path.join(
                out_dir, QA_CHANGES_CSV), invert_g01=dest)
    # drop the private xy array before returning (reports already used it)
    report.pop("_xy", None)
    return report


# --- CLI ---------------------------------------------------------------------------------
USAGE = """hecras-qa: read-only checks of a finished HEC-RAS plan HDF.

  ndbreach_cli.py hecras-qa PLAN.p01.hdf [--out DIR]
  ndbreach_cli.py hecras-qa DAM_FOLDER [--out DIR]
  ndbreach_cli.py hecras-qa PLAN.p01.hdf --propose-fixes --accept hecras_qa_changes.csv

Writes hecras_qa.json, hecras_qa.md and hecras_qa.geojson. The original model is never
written. --propose-fixes copies the .g01 and applies only accepted guessed/terrain invert
reseats (surveyed inverts stay flagged).
"""


def _parser():
    import argparse
    ap = argparse.ArgumentParser(prog="ndbreach_cli.py hecras-qa", description=USAGE,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("path", help="a .p##.hdf, a dam folder, or a HEC-RAS project folder")
    ap.add_argument("--out", default="", help="report folder (default: the HDF's folder)")
    ap.add_argument("--g01", default="", help="geometry file for an invert copy")
    ap.add_argument("--messages", default="", help="computeMsgs.txt if the HDF has none")
    ap.add_argument("--propose-fixes", action="store_true",
                    help="write a COPY of the .g01; apply only accepted guessed/terrain inverts")
    ap.add_argument("--accept", default="", help="change-log CSV with accept=yes, or a list of ids")
    ap.add_argument("--overwrite", action="store_true", help="replace an earlier copy in --out")
    ap.add_argument("--crs", default="", help="CRS name for the GeoJSON, e.g. EPSG:2266")
    return ap


def main(argv=None):
    import sys
    a = _parser().parse_args(argv)
    text = None
    if a.messages:
        with open(a.messages, encoding="latin-1") as f:
            text = f.read()
    try:
        report = run_on_plan(a.path, out_dir=a.out or None, g01=a.g01 or None,
                             messages_text=text, propose_fixes=a.propose_fixes,
                             accept_path=a.accept or None, overwrite=a.overwrite,
                             crs=a.crs or None)
    except (OSError, ValueError, hecras.HecRasError) as e:
        sys.stderr.write("hecras-qa: {}\n".format(e))
        return 2
    files = report.get("files") or {}
    print("HEC-RAS QA {}: {} -> {}".format((report.get("status") or "?").upper(),
                                           report.get("hdf"), files.get("md") or a.out or "."))
    for c in report.get("checks") or []:
        if c.get("status") in ("warn", "fail"):
            print("  {} {}: {}".format(c["status"].upper(), c["name"], c["text"]))
    return 0


if __name__ == "__main__":                                   # pragma: no cover
    import sys
    sys.exit(main())
