"""Runner 3.212.0: read-only HEC-RAS QA (core/hecras_qa.py).

Array-level checks and the compute-message parser need no HDF. A small FakeH5 stand-in of
tests/test_hecras's 6 x 6 mesh covers assess() without h5py; when h5py is installed the same
layout is also written to a real file. No large binaries."""
import io
import os
import shutil
import tempfile

import numpy as np

from nd_breach_runner.core import hecras
from nd_breach_runner.core import hecras_qa as qa
from nd_breach_runner.core import run_health
from nd_breach_runner.tests import test_hecras as th
from nd_breach_runner.tests.registry import Skip, test

N = th.N
GEO = th.GEO
SUMM = th.SUMM


def _need_h5py():
    if not th._has_h5py():
        raise Skip("h5py is not installed")


def _st(h, name):
    return next((c["status"] for c in h["checks"] if c["name"] == name), None)


def _txt(h, name):
    return next((c["text"] for c in h["checks"] if c["name"] == name), None)


# --- compute messages (Raleigh-style lines; no HDF) --------------------------------------
RALEIGH_MSGS = """
Plan: 'hyd48' (hyd48.p01)
The following culverts have an invert elevation lower than the cell they are connected to:
  GUESS stream cro Culvert #1 Elev DS: 2038.75 Cell 92513 cell elev: 2042.09
  guess_ road 2049 Culvert #1 Elev US: 2048.50 Cell 100 Cell 101 cell elev: 2049.02
The weir was raised a maximum of 1.48 at station 293.23
The weir was raised a maximum of 0.05 at station 10.00
Maximum iteration location: Cell 46815 at time 01JAN2000 12:00:00
2D area Downstream: Maximum iterations of 20 reached at cell 46815
Maximum iteration location: Cell 85381
ERROR with Connection(s). This is not allowed in HEC-RAS.
"""


@test
def hecras_qa_parses_invert_weir_and_iteration_messages():
    """The invert / weir / iteration lines the Runner used to ignore (only ERROR was excerpted)."""
    m = qa.parse_compute_messages(RALEIGH_MSGS)
    assert m["lower_than_cell_lines"] >= 1
    inv = m["inverts_below_cell"]
    assert any(r["connection"].endswith("GUESS stream cro") or r["connection"] == "GUESS stream cro"
               for r in inv), inv
    ds = next(r for r in inv if r["end"] == "ds" and r["cell_1"] == 92513)
    assert ds["invert_ft"] == 2038.75 and ds["cell_elev_ft"] == 2042.09, ds
    weirs = m["weir_raised"]
    assert any(abs(w["raise_ft"] - 1.48) < 1e-9 and w["flag"] and w["station"] == 293.23
               for w in weirs), weirs
    small = next(w for w in weirs if abs(w["raise_ft"] - 0.05) < 1e-9)
    assert small["flag"] is False, small
    assert m["iteration_cap_count"] >= 3 and m["iteration_cap_cells"] >= 2, m
    by = {h["cell_1"]: h["count"] for h in m["iteration_by_cell"]}
    assert by[46815] >= 2 and 85381 in by, by
    empty = qa.parse_compute_messages("")
    assert empty["iteration_cap_count"] == 0 and empty["inverts_below_cell"] == []


RALEIGH_TEXT_MSGS = """
The SA 2D Connection at  GUESS stream cro  Downstream
has a culvert lower than the cell it is connected to.
  Culvert #1    Elev DS:  2038.75  Cell            92513  cell elev:   2042.09

The SA 2D Connection at  guess_ SARP cr 2  Downstream
  Culvert #1    Elev DS:  2120.40  Cell            68335  cell elev:   2121.13

The SA 2D Connection at  NBI 000000030155  Downstream

  The weir was raised a maximum of:     1.48 at station:   293.23

  The weir was raised a maximum of:     0.05 at station:   336.91

Maximum iteration location\t\tCell\t WSEL\tERROR\tITERATIONS

01JAN2000 00:00:12  Downstream\tCell #\t     83617\t 2149.66\t   0.010\t20
01JAN2000 00:00:14  Downstream\tCell #\t     46815\t 1770.00\t   8.440\t20
01JAN2000 00:00:16  Downstream\tCell #\t     46815\t 1770.10\t   8.400\t20
"""

RALEIGH_RTF_MSGS = (
    r"{\rtf1\ansi" "\n"
    r"\par The SA 2D Connection at  GUESS stream cro  Downstream" "\n"
    r"\par   Culvert #1    Elev DS:  2038.75  Cell            92513  cell elev:   2042.09" "\n"
    r"\par   The weir was raised a maximum of:     1.48 at station:   293.23" "\n"
    r"\par Maximum iteration location" "\n"
    r"\par 01JAN2000 00:00:12  Downstream\tab Cell #\tab      46815\tab  1770.00\tab    8.440\tab 20" "\n"
    r"}"
)


@test
def hecras_qa_parses_ras66_text_layout_and_rtf():
    """RAS 6.6: connection on the previous line, colons after of/station, Cell # table."""
    m = qa.parse_compute_messages(RALEIGH_TEXT_MSGS)
    ds = next(r for r in m["inverts_below_cell"] if r["cell_1"] == 92513)
    assert ds["connection"] == "GUESS stream cro" and abs(ds["invert_ft"] - 2038.75) < 1e-9, ds
    sarp = next(r for r in m["inverts_below_cell"] if r["cell_1"] == 68335)
    assert sarp["connection"] == "guess_ SARP cr 2", sarp
    weir = next(w for w in m["weir_raised"] if abs(w["raise_ft"] - 1.48) < 1e-9)
    assert weir["flag"] is True and weir["station"] == 293.23, weir
    assert weir["connection"] == "NBI 000000030155", weir
    small = next(w for w in m["weir_raised"] if abs(w["raise_ft"] - 0.05) < 1e-9)
    assert small["flag"] is False, small
    by = {h["cell_1"]: h["count"] for h in m["iteration_by_cell"]}
    assert by[46815] == 2 and by[83617] == 1, by
    assert m["iteration_cap_count"] == 3 and None not in m["iteration_cap_cell_ids"], m
    rtf = qa.parse_compute_messages(RALEIGH_RTF_MSGS)
    assert any(r["cell_1"] == 92513 and r["connection"] == "GUESS stream cro"
               for r in rtf["inverts_below_cell"]), rtf["inverts_below_cell"]
    assert any(abs(w["raise_ft"] - 1.48) < 1e-9 for w in rtf["weir_raised"]), rtf["weir_raised"]
    assert 46815 in rtf["iteration_cap_cell_ids"], rtf


# --- size jumps --------------------------------------------------------------------------
def _grid_faces(n=N):
    faces = []
    for j in range(n):
        for i in range(n - 1):
            faces.append((j * n + i, j * n + i + 1))
    for j in range(n - 1):
        for i in range(n):
            faces.append((j * n + i, (j + 1) * n + i))
    return np.array(faces, dtype=np.int32)


def _grid_xy(n=N):
    ii, jj = [a.ravel() for a in np.meshgrid(np.arange(n), np.arange(n))]
    return np.column_stack([1005.0 + 10 * ii, 2005.0 + 10 * jj])


@test
def hecras_qa_size_jump_priority_is_near_a_bc_line():
    """A 10x jump is flagged; the one on the BC line is high priority (Raleigh 6.7x on the
    breach inflow). A 2x jump is not."""
    n = N
    area = np.full(n * n, 100.0)
    area[0] = 10.0                          # 10x vs cell 1
    area[35] = 50.0                         # 2x vs cell 34, under the 4x limit
    xy = _grid_xy()
    faces = _grid_faces()
    bc = [np.array([[1000.0, 2000.0], [1010.0, 2010.0]])]     # through cell 0
    got = qa.size_jumps(area, faces, xy, bc, n=n * n)
    assert got["max_ratio"] == 10.0 and got["n_faces_over"] >= 1, got
    assert got["n_priority"] >= 1 and 0 in got["priority_cells"], got
    worst = got["worst"][0]
    assert worst["ratio"] == 10.0 and worst["priority"] is True, worst
    quiet = qa.size_jumps(np.full(n * n, 100.0), faces, xy, bc, n=n * n)
    assert quiet["n_faces_over"] == 0 and quiet["max_ratio"] == 1.0, quiet


# --- inverts vs HEC-RAS connected cells -------------------------------------------------
@test
def hecras_qa_invert_uses_hecras_connected_cells_not_a_predicted_cell():
    """Raleigh: the Runner seated on cell 92512; HEC-RAS connected 92513, 3.34 ft higher."""
    z = np.zeros(20)
    z[12] = 2038.70                         # the cell the Runner predicted
    z[13] = 2042.09                         # the cell HEC-RAS listed
    barrels = [
        {"connection": "GUESS stream cro", "end": "ds", "invert_ft": 2038.75,
         "cells": [13], "origin": "guess"},
        {"connection": "NBI 000000030155", "end": "us", "invert_ft": 2040.00,
         "cells": [13], "origin": "surveyed"},
        {"connection": "ok culvert", "end": "ds", "invert_ft": 2042.20,
         "cells": [13], "origin": "guess"},
    ]
    hit = qa.invert_vs_connected_cells(barrels, z)
    names = {r["connection"]: r for r in hit}
    assert "GUESS stream cro" in names and "ok culvert" not in names, hit
    g = names["GUESS stream cro"]
    assert g["cells"] == [13] and g["apply"] is True, g
    assert abs(g["deficit_ft"] - (2042.09 - 2038.75)) < 1e-6, g
    assert abs(g["proposed_ft"] - (2042.09 + qa.FIT_MARGIN_FT)) < 1e-6, g
    assert names["NBI 000000030155"]["apply"] is False, names
    # 1-based HDF cell ids: 14 means index 13 when 14 == n is not required; 13 is in range
    # so it is used as 0-based. A value of 20 with n=20 is pulled back to 19.
    z2 = np.arange(20, dtype=float)
    one = qa.invert_vs_connected_cells(
        [{"connection": "guess_ x", "end": "us", "invert_ft": 0.0, "cells": [20]}], z2)
    assert one and one[0]["cells"] == [19], one


@test
def hecras_qa_hdf_barrel_cells_follow_compute_message_numbering():
    """Raleigh DWR-2710 stores 0-based cell ids (message Cell 92513 matches
    cell_min[92513] = 2042.09). A 1-based table is still detected when the message
    elevation matches cell_min[N-1] and not cell_min[N]. Stored 0 is 0-based."""
    n = 94716
    z = np.zeros(n)
    z[92513] = 2042.09
    z[92512] = 2038.70
    barrels = [{"connection": "GUESS stream cro", "end": "ds", "invert_ft": 2038.75,
                "cells": [92513], "origin": "guess"}]
    msg = qa.parse_compute_messages(
        "GUESS stream cro Culvert #1 Elev DS: 2038.75 Cell 92513 cell elev: 2042.09")
    aligned = qa.align_barrel_cells(barrels, n, messages=msg, cell_min=z)
    assert aligned[0]["cells"] == [92513] and aligned[0]["hdf_cell_base"] == 0, aligned
    hit = qa.invert_vs_connected_cells(aligned, z)
    assert hit and hit[0]["cells"] == [92513], hit
    assert abs(hit[0]["deficit_ft"] - (2042.09 - 2038.75)) < 1e-6, hit
    # synthetic 1-based: message elev matches cell_min[N-1]
    z1 = np.zeros(n)
    z1[92512] = 2042.09
    z1[92513] = 2038.70
    one = qa.align_barrel_cells(barrels, n, messages=msg, cell_min=z1)
    assert one[0]["cells"] == [92512] and one[0]["hdf_cell_base"] == 1, one
    # no message, stored 0 => 0-based
    raw = qa.align_barrel_cells(
        [{"connection": "x", "end": "us", "invert_ft": 0.0, "cells": [0, 8]}], 36)
    assert raw[0]["hdf_cell_base"] == 0 and raw[0]["cells"] == [0, 8], raw


@test
def hecras_qa_flat_bed_tie_keeps_zero_based_barrel_ids():
    """A flat bed matches both neighbours of the message cell. Prefer stored 0, then
    stored n, then 0-based — not a 1-based shift of every barrel."""
    n = 20
    z = np.full(n, 2042.09)
    msg = qa.parse_compute_messages(
        "guess_ x Culvert #1 Elev DS: 2038.75 Cell 5 cell elev: 2042.09")
    # 0-based table storing 5; 0 is not present, n is not present; elevation is a tie
    zero = qa.align_barrel_cells(
        [{"connection": "guess_ x", "end": "ds", "invert_ft": 2038.75, "cells": [5]}],
        n, messages=msg, cell_min=z)
    assert zero[0]["hdf_cell_base"] == 0 and zero[0]["cells"] == [5], zero
    # stored 0 wins even if the message would also match cell_min[N-1]
    with_zero = qa.align_barrel_cells(
        [{"connection": "guess_ x", "end": "ds", "invert_ft": 2038.75, "cells": [0, 5]}],
        n, messages=msg, cell_min=z)
    assert with_zero[0]["hdf_cell_base"] == 0 and with_zero[0]["cells"] == [0, 5], with_zero
    # stored n (last cell, 1-based) wins over a flat-bed tie
    one = qa.align_barrel_cells(
        [{"connection": "guess_ x", "end": "ds", "invert_ft": 2038.75, "cells": [n]}],
        n, messages=msg, cell_min=z)
    assert one[0]["hdf_cell_base"] == 1 and one[0]["cells"] == [n - 1], one


@test
def hecras_qa_identical_barrels_share_a_culvert_group():
    """HDF barrel rows are not Connection Culv= lines. Three identical barrels are group 0;
    a later invert pair is group 1."""
    names = ["GUESS stream cro"] * 4
    us = [2044.00, 2044.00, 2044.00, 2044.00]
    ds = [2038.75, 2038.75, 2038.75, 2040.00]
    assert qa.culvert_group_indexes(4, names, us, ds) == [0, 0, 0, 1]
    # a different connection name starts its own Culv index at 0
    assert qa.culvert_group_indexes(2, ["a", "b"], [1.0, 1.0], [2.0, 2.0]) == [0, 0]
    # same inverts, different length: two Culvert Groups, not one
    assert qa.culvert_group_indexes(
        2, ["GUESS stream cro", "GUESS stream cro"],
        [2044.0, 2044.0], [2038.75, 2038.75],
        extras=[[105.0, 80.0]]) == [0, 1]
    # Number of Barrels on Culvert Groups partitions barrel rows
    assert qa._indexes_from_group_counts(4, ["GUESS stream cro"], [3, 1]) == [0, 0, 0, 1]
    # two groups, same connection name (not Culvert #1 / #2 labels)
    assert qa._indexes_from_group_counts(
        4, ["GUESS stream cro", "GUESS stream cro"], [3, 1]) == [0, 0, 0, 1]
    # per-barrel names: do not read names[group] as if it were per-group
    assert qa._indexes_from_group_counts(
        4, ["A", "A", "A", "B"], [3, 1]) == [0, 0, 0, 0]
    att = np.array([("Culvert #1", "GUESS stream cro")],
                   dtype=[("Name", "U20"), ("SA/2D Connection", "U40")])
    assert qa._names_from_table(att, prefer=("sa 2d connection", "connection"),
                                fallback=False) == ["GUESS stream cro"]
    assert qa._names_from_table(att, prefer=("sa 2d connection", "connection"),
                                fallback=False) != ["Culvert #1"]
    # group-level length/rise must be repeated across that group's barrels
    assert qa._expand_by_counts([105.0, 80.0], [3, 1], 4) == [105.0, 105.0, 105.0, 80.0]
    assert qa.culvert_group_indexes(
        4, ["GUESS stream cro"] * 4,
        [2044.0] * 4, [2038.75] * 4,
        extras=[qa._expand_by_counts([105.0, 80.0], [3, 1], 4)]) == [0, 0, 0, 1]


@test
def hecras_qa_barrel_cells_group_by_barrel_id_not_row_index():
    """RAS 6.6 Upstream/Downstream Cells have one row per connected cell. Row 10 is
    not barrel 10; Barrel ID 18 holds cell 92513 for GUESS stream cro (Structure ID 19)."""
    dt = np.dtype([("Structure ID", "<i4"), ("Culv Group ID", "<i4"),
                   ("Barrel ID", "<i4"), ("Cell Index", "<i4")])
    # extra rows so a row-index join would attach cell 100 / 92831 to barrel 0
    ds = np.array([(1, 0, 99, 100), (8, 7, 98, 92831), (19, 18, 0, 92513),
                   (23, 22, 1, 68335)], dtype=dt)
    us = np.array([(19, 18, 0, 92521)], dtype=dt)
    mapped = qa._barrel_cell_map(ds)
    assert mapped[0] == [92513] and mapped[1] == [68335], mapped
    assert 99 in mapped and mapped[99] == [100]
    assert qa._barrel_cell_map(us)[0] == [92521]
    st = np.array([(b"Dam",), (b"GUESS stream 10",)] + [(b"",)] * 17
                  + [(b"GUESS stream cro",)] + [(b"",)] * 3 + [(b"guess_ SARP cr 2",)],
                  dtype=[("Connection", "S32")])
    assert len(st) == 24
    ba = np.array([(19, 18, b"Barrel #1"), (23, 22, b"Barrel #1")],
                  dtype=[("Structure ID", "<i4"), ("Culvert Group ID", "<i4"),
                         ("Name", "S16")])
    ga = np.zeros(23, dtype=[("Structure ID", "<i4"), ("Name", "S12"),
                             ("US Invert", "<f4"), ("DS Invert", "<f4"), ("Barrels", "<i4")])
    ga[18] = (19, b"Culvert #1", 2040.52, 2038.75, 1)
    ga[22] = (23, b"Culvert #1", 2120.20, 2120.40, 1)
    layout, root = th._mesh_layout(ghost=False, min_elev=True)
    g = GEO.format("Perimeter 1")
    z = np.zeros(N * N)
    layout[g + "Cells Minimum Elevation"] = (z, {"Units": np.bytes_(b"ft")})
    layout["Geometry/Structures/Attributes"] = (st, {})
    layout["Geometry/Structures/Culvert Groups/Attributes"] = (ga, {})
    layout["Geometry/Structures/Culvert Groups/Barrels/Attributes"] = (ba, {})
    layout["Geometry/Structures/Culvert Groups/Barrels/Downstream Cells"] = (ds, {})
    layout["Geometry/Structures/Culvert Groups/Barrels/Upstream Cells"] = (us, {})
    src = th._FakeH5(layout, root)
    cat = th.hecras.Catalog(src) if hasattr(th, "hecras") else None
    from nd_breach_runner.core import hecras as hecras_mod
    cat = hecras_mod.Catalog(src)
    barrels = qa._barrels_from_hdf(cat, src)
    by = {(b["connection"], b["end"]): b for b in barrels}
    assert by[("GUESS stream cro", "ds")]["cells"] == [92513], barrels
    assert by[("GUESS stream cro", "ds")]["invert_ft"] == 2038.75, barrels
    assert by[("guess_ SARP cr 2", "ds")]["cells"] == [68335], barrels
    assert by[("GUESS stream cro", "us")]["cells"] == [92521], barrels
    assert by[("GUESS stream cro", "ds")]["origin"] == "guess"


@test
def hecras_qa_prefers_compute_messages_text_over_rtf():
    layout, root = th._mesh_layout(ghost=False, min_elev=True)
    layout["Results/Summary/Compute Messages (rtf)"] = (
        np.array([b"{\\rtf1 this is rtf only}"]), {})
    layout["Results/Summary/Compute Messages (text)"] = (
        np.array([RALEIGH_TEXT_MSGS.encode()]), {})
    src = th._FakeH5(layout, root)
    from nd_breach_runner.core import hecras as hecras_mod
    cat = hecras_mod.Catalog(src)
    text = qa._messages_from_cat(cat)
    assert "GUESS stream cro" in text and "\\rtf" not in text[:40], text[:80]
    assert "Cell #" in text and "46815" in text


@test
def hecras_qa_zero_area_neighbour_does_not_skip_size_jumps():
    """A zero-area neighbour is inf, not a skip of the finite 10x jump."""
    n = N
    area = np.full(n * n, 100.0)
    area[0] = 10.0
    area[1] = 0.0
    xy = _grid_xy()
    faces = _grid_faces()
    got = qa.size_jumps(area, faces, xy, [], n=n * n)
    assert got["max_ratio"] == 10.0 and got["n_faces_over"] >= 1, got
    assert got.get("n_zero_area", 0) >= 1, got


@test
def hecras_qa_si_messages_and_steep_near_convert_to_feet():
    """SI plan elevations are metres; the invert check and weir flag run in feet."""
    to_ft = 1.0 / 0.3048
    msg = qa.parse_compute_messages(
        "GUESS stream cro Culvert #1 Elev DS: 621.411 Cell 9 cell elev: 622.429\n"
        "The weir was raised a maximum of 0.451 at station 89.4")
    qa.scale_messages_to_ft(msg, to_ft)
    ds = msg["inverts_below_cell"][0]
    assert abs(ds["invert_ft"] - 621.411 * to_ft) < 0.02, ds
    assert abs(ds["cell_elev_ft"] - 622.429 * to_ft) < 0.02, ds
    w = msg["weir_raised"][0]
    assert abs(w["raise_ft"] - 0.451 * to_ft) < 0.02 and w["flag"] is True, w
    assert abs(qa.STEEP_NEAR_FT / to_ft - 30.48) < 0.01
    z_ft = np.array([0.0] * 8 + [622.429 * to_ft])
    barrels = [{"connection": "GUESS stream cro", "end": "ds",
                "invert_ft": 621.411 * to_ft, "cells": [8], "origin": "guess"}]
    hit = qa.invert_vs_connected_cells(barrels, z_ft)
    assert hit and abs(hit[0]["deficit_ft"] - (622.429 - 621.411) * to_ft) < 0.05, hit


@test
def hecras_qa_outflow_path_ignores_the_output_folder():
    assert qa._is_outflow_dataset(
        "Results/Unsteady/Output/.../Boundary Flux Out") is True
    assert qa._is_outflow_dataset(
        "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series/Boundary Flux In"
        ) is False
    assert qa._is_outflow_dataset(
        "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series/Inflow") is False


@test
def hecras_qa_outflow_rising_uses_time_not_flattened_columns():
    """A (times, faces) series and a small first outlet must not drive outflow_rising."""
    vol = {"inflow": 100.0, "start": 0.0, "end": 10.0}
    # flatten C-order last two are 10 vs 20 (rising); sum vs time is 101, 52, 30 (falling)
    faces = np.array([[100.0, 1.0], [50.0, 2.0], [10.0, 20.0]])
    st = qa.storage_remaining(vol, outflow_series=faces)
    assert st["outflow_rising"] is False and st["warn"] is False, st
    assert qa.storage_remaining(vol, outflow_series=[1.0, 2.0, 5.0])["outflow_rising"] is True
    # two time rows, more faces than steps: first-row last two rise (1 vs 10); totals fall
    short = np.array([[100.0, 1.0, 1.0, 1.0, 10.0],
                      [50.0, 10.0, 10.0, 10.0, 10.0]])
    short_st = qa.storage_remaining(vol, outflow_series=short)
    assert short_st["outflow_rising"] is False, short_st
    assert abs(float(qa._series_vs_time(short)[-1]) - 90.0) < 1e-9
    # a missing last sample is not a drop to zero; a hole before the last is unknown
    assert qa._outflow_rising([10.0, 5.0, np.nan]) is False
    assert qa._outflow_rising([10.0, np.nan, 20.0]) is None
    miss = np.array([[100.0, 1.0], [np.nan, np.nan]])
    assert not np.isfinite(qa._series_vs_time(miss)[-1])
    assert qa._outflow_rising(miss) is None           # trailing missing dropped; one finite step
    # RAS sentinel -9999 is not real flow (would make the first step hugely negative)
    sent = np.array([[100.0, -9999.0], [50.0, 2.0]])
    sent_s = qa._series_vs_time(sent)
    assert abs(float(sent_s[0]) - 100.0) < 1e-9 and abs(float(sent_s[1]) - 52.0) < 1e-9
    assert qa._outflow_rising(sent) is False
    # two Boundary Flux datasets: a short rising outlet must not beat the hydrograph
    layout, root = th._mesh_layout(ghost=False, min_elev=True, time_series=False)
    layout[th.TS + "Boundary Flux Out 1"] = (np.array([1.0, 2.0, 10.0]), {})
    layout[th.TS + "Boundary Flux Out"] = (np.array([100.0, 80.0, 10.0]), {})
    s = qa._outflow_series(hecras.Catalog(th._FakeH5(layout, root)))
    assert s is not None and len(s) == 3, s
    assert abs(float(s[-1]) - 20.0) < 1e-9 and float(s[-1]) < float(s[-2]), s
    two_d = {th.TS + "Boundary Flux Out": (faces, {})}
    s2 = qa._outflow_series(hecras.Catalog(th._FakeH5(two_d, {})))
    assert s2 is not None and abs(float(s2[-1]) - 30.0) < 1e-9, s2
    assert float(s2[-1]) < float(s2[-2])
    # a missing last sample on one outlet is not filled with zero
    layout_m, root_m = th._mesh_layout(ghost=False, min_elev=True, time_series=False)
    layout_m[th.TS + "Boundary Flux Out 1"] = (np.array([1.0, 2.0, np.nan]), {})
    layout_m[th.TS + "Boundary Flux Out"] = (np.array([100.0, 80.0, 10.0]), {})
    sm = qa._outflow_series(hecras.Catalog(th._FakeH5(layout_m, root_m)))
    assert sm is not None and abs(float(sm[-1]) - 10.0) < 1e-9, sm
    layout_m[th.TS + "Boundary Flux Out"] = (np.array([100.0, 80.0, np.nan]), {})
    sm2 = qa._outflow_series(hecras.Catalog(th._FakeH5(layout_m, root_m)))
    assert sm2 is not None and not np.isfinite(sm2[-1]), sm2


@test
def hecras_qa_guessed_name_detects_runner_guess_prefix():
    assert qa.is_guessed_name("GUESS stream cro")
    assert qa.is_guessed_name("guess_ road 2049")
    assert qa.is_guessed_name("Guess SARP cr 2")
    assert not qa.is_guessed_name("NBI 000000030155")
    assert qa.is_channel_name("Channel left") and not qa.is_channel_name("Breach left")
    assert not qa.is_channel_name("Road 12")


# --- steep faces: the 27,000-cell trap -------------------------------------------------
@test
def hecras_qa_steep_faces_need_channel_and_error_or_cap():
    """A steep neighbour drop alone is not flagged; it must sit on a channel breakline and a
    high WSE error or iteration-cap cell."""
    n = N * N
    z = np.zeros(n)
    z[7] = 0.0
    z[8] = 10.0                             # 10 ft drop across 7-8
    xy = _grid_xy()
    faces = _grid_faces()
    err = np.zeros(n)
    err[7] = 2.0
    chan = [np.array([[1010.0, 2010.0], [1030.0, 2010.0]])]   # row j=1
    none = qa.steep_channel_faces(z, faces, xy, [], error_ft=err, n=n)
    assert none["n_flagged"] == 0, none
    no_err = qa.steep_channel_faces(z, faces, xy, chan, error_ft=np.zeros(n), n=n)
    assert no_err["n_flagged"] == 0, no_err
    hit = qa.steep_channel_faces(z, faces, xy, chan, error_ft=err, n=n)
    assert hit["n_flagged"] >= 1 and hit["cells"][0]["cell"] == 7, hit
    cap = qa.steep_channel_faces(z, faces, xy, chan, error_ft=np.zeros(n),
                                 cap_cells=[7], n=n)          # 0-based mesh index
    assert cap["n_flagged"] >= 1, cap
    assert qa.cells_1_to_0([8, 1, 0, 36], n=n) == [7, 0, 35]
    assert qa.mesh_cells_from_messages([8, 1, 0, 36], n=n) == [8, 1, 0, 35]


# --- storage / health --------------------------------------------------------------------
@test
def hecras_qa_storage_remaining_warns_above_20_percent_or_rising_outflow():
    absaraka = {"inflow": 1613.0, "outflow": 296.3, "start": 0.0, "end": 1344.0,
                "outflow_pct": 18.37}
    st = qa.storage_remaining(absaraka)
    assert abs(st["storage_frac"] - round(1344.0 / 1613.0, 4)) < 1e-9 and st["warn"] is True, st
    ok = qa.storage_remaining({"inflow": 100.0, "start": 0.0, "end": 10.0})
    assert ok["warn"] is False and abs(ok["storage_frac"] - 0.1) < 1e-9, ok
    rise = qa.storage_remaining({"inflow": 100.0, "start": 0.0, "end": 10.0},
                                outflow_series=[1.0, 2.0, 5.0])
    assert rise["outflow_rising"] is True and rise["warn"] is True, rise
    assert qa.storage_remaining({}) is None
    assert qa.storage_remaining({"inflow": 0.0, "end": 1.0}) is None


@test
def hecras_qa_run_health_grades_wse_storage_and_iteration_caps():
    """3.212.0: the health card grades HEC-RAS WSE error, storage remaining and iteration caps
    from hecras_quality; a clean LISFLOOD-FP report is unchanged."""
    from nd_breach_runner.tests.test_run_health import _rep
    clean = run_health.assess(_rep())
    assert _st(clean, "WSE error") is None and _st(clean, "storage remaining") is None
    assert _st(clean, "iteration caps") is None
    h = run_health.assess(_rep(hecras_quality={
        "volume": {"error_pct": 0.2, "inflow": 100.0, "start": 0.0, "end": 10.0},
        "max_ws_error_ft": 0.05, "iteration_cap_count": 0}))
    assert _st(h, "WSE error") == "pass" and _st(h, "storage remaining") == "pass"
    assert _st(h, "iteration caps") == "pass" and "WSE error" not in h["flags"]
    h = run_health.assess(_rep(hecras_quality={"max_ws_error_ft": 0.5}))
    assert _st(h, "WSE error") == "warn" and "WSE error" in h["flags"]
    h = run_health.assess(_rep(hecras_quality={"max_ws_error_ft": 8.44}))
    assert _st(h, "WSE error") == "fail" and h["status"] == "fail"
    h = run_health.assess(_rep(hecras_quality={
        "volume": {"error_pct": 0.1, "inflow": 1613.0, "start": 0.0, "end": 1344.0},
        "outflow_rising": True, "iteration_cap_count": 3299, "iteration_cap_cells": 15}))
    assert _st(h, "storage remaining") == "warn" and "storage remaining" in h["flags"]
    assert _st(h, "iteration caps") == "warn"
    assert "iteration-cap" in _txt(h, "iteration caps") and "iteration caps" not in h["flags"]


# --- g01 invert copy ---------------------------------------------------------------------
G01 = (
    "Geom Title=qa\r\n"
    "Connection=GUESS stream cro,1.0,2.0\r\n"
    "Connection Desc=guessed\r\n"
    "Connection Culv=1,3.000,,105.00,0.0130,0.500,1.000,1,1,2044.00,2038.75, 1 ,Culvert #1  , 0 ,\r\n"
    "Connection=NBI 000000030155,3.0,4.0\r\n"
    "Connection Desc=surveyed\r\n"
    "Connection Culv=1,4.000,6.000,80.00,0.0130,0.400,1.000,8,1,2042.00,2041.00, 1 ,Culvert #1  , 0 ,\r\n"
)


@test
def hecras_qa_invert_copy_applies_only_accepted_guesses_and_never_the_input():
    """Surveyed inverts stay flagged. Guessed reseats apply only with accept=yes, on a copy."""
    d = tempfile.mkdtemp()
    try:
        src = os.path.join(d, "model.g01")
        dest = os.path.join(d, "model_qa_copy.g01")
        with open(src, "w", encoding="latin-1", newline="") as f:
            f.write(G01)
        report = {"inverts": qa.invert_vs_connected_cells(
            [{"connection": "GUESS stream cro", "end": "ds", "invert_ft": 2038.75,
              "cells": [13], "origin": "guess"},
             {"connection": "NBI 000000030155", "end": "us", "invert_ft": 2042.00,
              "cells": [13], "origin": "surveyed"}],
            np.array([0.0] * 13 + [2042.09]))}
        items = qa.invert_change_items(report)
        guess = next(i for i in items if i["connection"].startswith("GUESS"))
        surv = next(i for i in items if i["connection"].startswith("NBI"))
        assert guess["status"] == qa.ST_FLAGGED and surv["status"] == qa.ST_SURVEYED
        try:
            qa.propose_invert_copy(src, report, src)
            assert False, "expected refusal to write the input"
        except ValueError as e:
            assert "must not be the input" in str(e)
        log = qa.propose_invert_copy(src, report, dest, accept={})
        assert log["fields_rewritten"] == 0, log
        assert open(dest, encoding="latin-1", newline="").read() == G01
        acc = os.path.join(d, "accept.csv")
        with open(acc, "w", encoding="utf-8") as f:
            f.write("item_id,accept,proposed_ft\n{},yes,{}\n".format(
                guess["item_id"], guess["proposed_ft"]))
        dest2 = os.path.join(d, "model_qa_copy2.g01")
        log = qa.propose_invert_copy(src, report, dest2, accept=qa.read_accept(acc))
        assert log["fields_rewritten"] >= 1, log
        text = open(dest2, encoding="latin-1").read()
        assert "{:.2f}".format(guess["proposed_ft"]) in text, text
        assert "2038.75" not in text.split("GUESS stream cro")[1].split("Connection=")[0]
        # surveyed invert is unchanged
        assert "2042.00,2041.00" in text
        applied = [i for i in log["items"] if i["status"] == qa.ST_ACCEPTED]
        assert len(applied) == 1 and applied[0]["connection"].startswith("GUESS"), log
        assert open(src, encoding="latin-1", newline="").read() == G01
        files = qa.write_change_log(log, d)
        assert os.path.isfile(files["csv"]) and "item_id" in open(files["csv"]).read()
        # a second barrel on the same connection keeps its own invert
        multi = (
            "Connection=GUESS stream cro,1.0,2.0\r\n"
            "Connection Culv=1,3.000,,105.00,0.0130,0.500,1.000,1,1,2044.00,2038.75, 1 ,Culvert #1  , 0 ,\r\n"
            "Connection Culv=1,3.000,,105.00,0.0130,0.500,1.000,1,1,2044.00,2040.00, 1 ,Culvert #2  , 0 ,\r\n"
        )
        src_m = os.path.join(d, "multi.g01")
        dest_m = os.path.join(d, "multi_copy.g01")
        with open(src_m, "w", encoding="latin-1", newline="") as f:
            f.write(multi)
        z = np.array([0.0] * 13 + [2042.09])
        report_m = {"inverts": qa.invert_vs_connected_cells(
            [{"connection": "GUESS stream cro", "end": "ds", "invert_ft": 2038.75,
              "cells": [13], "origin": "guess"}], z), "to_ft": 1.0}
        items_m = qa.invert_change_items(report_m)
        acc_m = os.path.join(d, "accept_m.csv")
        with open(acc_m, "w", encoding="utf-8") as f:
            f.write("item_id,accept,proposed_ft\n{},yes,{}\n".format(
                items_m[0]["item_id"], items_m[0]["proposed_ft"]))
        qa.propose_invert_copy(src_m, report_m, dest_m, accept=qa.read_accept(acc_m))
        text_m = open(dest_m, encoding="latin-1").read()
        assert "2040.00" in text_m and "2038.75" not in text_m
        # two Culv groups, same DS invert: accept only the second
        twins = (
            "Connection=GUESS stream cro,1.0,2.0\r\n"
            "Connection Culv=1,3.000,,105.00,0.0130,0.500,1.000,1,1,2044.00,2038.75, 1 ,Culvert #1  , 0 ,\r\n"
            "Connection Culv=1,3.000,,80.00,0.0130,0.500,1.000,1,1,2044.00,2038.75, 1 ,Culvert #2  , 0 ,\r\n"
        )
        src_t = os.path.join(d, "twins.g01")
        dest_t = os.path.join(d, "twins_copy.g01")
        with open(src_t, "w", encoding="latin-1", newline="") as f:
            f.write(twins)
        z_t = np.array([0.0] * 13 + [2042.09, 2050.00])
        report_t = {"inverts": qa.invert_vs_connected_cells(
            [{"connection": "GUESS stream cro", "end": "ds", "invert_ft": 2038.75,
              "cells": [13], "origin": "guess", "culvert_i": 0, "length": 105.0},
             {"connection": "GUESS stream cro", "end": "ds", "invert_ft": 2038.75,
              "cells": [14], "origin": "guess", "culvert_i": 1, "length": 80.0}], z_t),
            "to_ft": 1.0}
        items_t = qa.invert_change_items(report_t)
        second = next(i for i in items_t if i["culvert_i"] == 1)
        acc_t = os.path.join(d, "accept_t.csv")
        with open(acc_t, "w", encoding="utf-8") as f:
            f.write("item_id,accept,proposed_ft\n{},yes,{}\n".format(
                second["item_id"], second["proposed_ft"]))
        qa.propose_invert_copy(src_t, report_t, dest_t, accept=qa.read_accept(acc_t))
        text_t = open(dest_t, encoding="latin-1").read()
        lines_t = [ln for ln in text_t.splitlines() if ln.startswith("Connection Culv=")]
        assert "2038.75" in lines_t[0] and "{:.2f}".format(second["proposed_ft"]) in lines_t[1]
        assert "{:.2f}".format(second["proposed_ft"]) not in lines_t[0]
        # three identical barrels of one Culv group: one line, highest accepted reseat
        triple = (
            "Connection=GUESS stream cro,1.0,2.0\r\n"
            "Connection Culv=1,3.000,,105.00,0.0130,0.500,1.000,1,1,2044.00,2038.75, 3 ,Culvert #1  , 0 ,\r\n"
            "Connection Culv=1,3.000,,80.00,0.0130,0.500,1.000,1,1,2044.00,2040.00, 1 ,Culvert #2  , 0 ,\r\n"
        )
        src_g = os.path.join(d, "triple.g01")
        dest_g = os.path.join(d, "triple_copy.g01")
        with open(src_g, "w", encoding="latin-1", newline="") as f:
            f.write(triple)
        z_g = np.array([0.0] * 13 + [2042.09, 2050.00])
        report_g = {"inverts": qa.invert_vs_connected_cells(
            [{"connection": "GUESS stream cro", "end": "ds", "invert_ft": 2038.75,
              "cells": [13], "origin": "guess", "culvert_i": 0},
             {"connection": "GUESS stream cro", "end": "ds", "invert_ft": 2038.75,
              "cells": [14], "origin": "guess", "culvert_i": 0}], z_g), "to_ft": 1.0}
        items_g = qa.invert_change_items(report_g)
        acc_g = os.path.join(d, "accept_g.csv")
        with open(acc_g, "w", encoding="utf-8") as f:
            f.write("item_id,accept,proposed_ft\n")
            for it in items_g:
                f.write("{},yes,{}\n".format(it["item_id"], it["proposed_ft"]))
        qa.propose_invert_copy(src_g, report_g, dest_g, accept=qa.read_accept(acc_g))
        text_g = open(dest_g, encoding="latin-1").read()
        lines_g = [ln for ln in text_g.splitlines() if ln.startswith("Connection Culv=")]
        want = max(it["proposed_ft"] for it in items_g)
        assert "{:.2f}".format(want) in lines_g[0] and "2040.00" in lines_g[1]
        assert "2038.75" not in lines_g[0]
        # accepted, but the Culv invert / length do not match: not applied_accepted
        skip_g01 = (
            "Connection=GUESS stream cro,1.0,2.0\r\n"
            "Connection Culv=1,3.000,,105.00,0.0130,0.500,1.000,1,1,2044.00,2000.00, 1 ,Culvert #1  , 0 ,\r\n"
        )
        src_s = os.path.join(d, "skip.g01")
        dest_s = os.path.join(d, "skip_copy.g01")
        with open(src_s, "w", encoding="latin-1", newline="") as f:
            f.write(skip_g01)
        report_s = {"inverts": qa.invert_vs_connected_cells(
            [{"connection": "GUESS stream cro", "end": "ds", "invert_ft": 2038.75,
              "cells": [13], "origin": "guess", "culvert_i": 0, "length": 105.0}],
            np.array([0.0] * 13 + [2042.09])), "to_ft": 1.0}
        items_s = qa.invert_change_items(report_s)
        acc_s = os.path.join(d, "accept_s.csv")
        with open(acc_s, "w", encoding="utf-8") as f:
            f.write("item_id,accept,proposed_ft\n{},yes,{}\n".format(
                items_s[0]["item_id"], items_s[0]["proposed_ft"]))
        log_s = qa.propose_invert_copy(src_s, report_s, dest_s, accept=qa.read_accept(acc_s))
        assert log_s["fields_rewritten"] == 0, log_s
        skipped = [i for i in log_s["items"] if i["status"] == qa.ST_ACCEPT_SKIPPED]
        assert len(skipped) == 1 and skipped[0]["connection"].startswith("GUESS"), log_s
        assert not any(i["status"] == qa.ST_ACCEPTED for i in log_s["items"]), log_s
        assert "2000.00" in open(dest_s, encoding="latin-1").read()
        assert "2038.75" not in open(dest_s, encoding="latin-1").read()
    finally:
        shutil.rmtree(d, ignore_errors=True)


# --- reports -----------------------------------------------------------------------------
@test
def hecras_qa_writes_json_markdown_and_geojson_only_in_out_dir():
    d = tempfile.mkdtemp()
    outside = tempfile.mkdtemp()
    try:
        xy = _grid_xy()
        report = {
            "tool": "qa", "runner_version": "3.212.0", "date": "2027-01-01",
            "status": "warn", "hdf": "x.p01.hdf", "area": "Downstream", "n_cells": 36,
            "checks": [{"name": "size jump", "status": "warn", "text": "6.7x"}],
            "features": [{"kind": "cell", "check": "size jump", "cell": 0,
                          "cells_1": [1, 2], "severity": "priority", "ratio": 6.7}],
            "notes": [],
            "_xy": xy,
        }
        paths = qa.write_reports(report, d)
        assert os.path.isfile(paths["json"]) and os.path.isfile(paths["md"])
        assert os.path.isfile(paths["geojson"])
        md = open(paths["md"], encoding="utf-8").read()
        assert "Size jump" in md or "size jump" in md
        assert "Neighbour cell-area ratio" in md
        gj = open(paths["geojson"], encoding="utf-8").read()
        assert '"type": "FeatureCollection"' in gj and "size jump" in gj
        assert os.listdir(outside) == []
        slim = os.path.join(d, qa.QA_JSON)
        import json
        doc = json.load(open(slim, encoding="utf-8"))
        assert "_xy" not in doc and doc["status"] == "warn"
    finally:
        shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(outside, ignore_errors=True)


# --- FakeH5 / h5py assess() --------------------------------------------------------------
def _qa_layout():
    """6 x 6 mesh with a size jump at cell 0, a guessed invert below cell 8, a channel
    breakline, WSE error, volume accounting attrs (h5py only) and compute messages."""
    layout, root = th._mesh_layout(ghost=False, min_elev=True)
    g = GEO.format("Perimeter 1")
    area = np.full(N * N, 100.0)
    area[0] = 10.0
    layout[g + "Cells Surface Area"] = (area, {"Units": np.bytes_(b"ft2")})
    z = 100.0 + 0.5 * np.arange(N * N) % N
    z[8] = 2042.09
    z[7] = 2030.0
    layout[g + "Cells Minimum Elevation"] = (z, {"Units": np.bytes_(b"ft")})
    err = np.zeros(N * N)
    err[7] = 2.27
    layout[SUMM.format("Perimeter 1") + "Maximum Water Surface Error"] = (
        np.vstack([err, np.zeros(N * N)]), {"Units": np.bytes_(b"ft")})
    dt = np.dtype([("Name", "S32"), ("US Invert", "<f8"), ("DS Invert", "<f8")])
    att = np.array([(b"GUESS stream cro", 2044.0, 2038.75)], dtype=dt)
    layout["Geometry/Structures/Culvert Groups/Barrels/Attributes"] = (att, {})
    layout["Geometry/Structures/Culvert Groups/Barrels/Upstream Cells"] = (
        np.array([[9]], dtype=np.int32), {})
    layout["Geometry/Structures/Culvert Groups/Barrels/Downstream Cells"] = (
        np.array([[8]], dtype=np.int32), {})
    # channel breakline through cell 7 (i=1, j=1) at (1015, 2015)
    bdt = np.dtype([("Name", "S32")])
    layout[g + "Break Lines/Attributes"] = (np.array([(b"Channel left",)], dtype=bdt), {})
    layout[g + "Break Lines/Polyline Info"] = (np.array([[0, 2]], dtype=np.int32), {})
    layout[g + "Break Lines/Polyline Points"] = (
        np.array([[1010.0, 2015.0], [1030.0, 2015.0]]), {})
    layout[g + "Break Lines 2/Attributes"] = (np.array([(b"Breach Inflow",)], dtype=bdt), {})
    layout[g + "Break Lines 2/Polyline Info"] = (np.array([[0, 2]], dtype=np.int32), {})
    layout[g + "Break Lines 2/Polyline Points"] = (
        np.array([[1000.0, 2000.0], [1010.0, 2010.0]]), {})
    layout["Results/Summary/Compute Messages (text)"] = (
        np.array([RALEIGH_MSGS.encode()]), {})
    return layout, root, z


@test
def hecras_qa_assess_on_a_synthetic_plan_catches_raleigh_modes():
    layout, root, z = _qa_layout()
    src = th._FakeH5(layout, root)
    report = qa.assess(src)
    assert report["n_cells"] == N * N, report
    names = {c["name"]: c for c in report["checks"]}
    assert names["size jump"]["status"] == "warn", names["size jump"]
    assert report["size_jumps"]["max_ratio"] >= 4, report["size_jumps"]
    assert names["culvert invert"]["status"] == "warn", names["culvert invert"]
    inv = report["inverts"]
    assert inv and inv[0]["cells"] == [8] and inv[0]["apply"] is True, inv
    assert names["compute messages"]["status"] == "warn", names["compute messages"]
    assert report["messages"]["iteration_cap_count"] >= 3
    assert names["iteration caps"]["status"] == "warn"
    assert names["WSE error"]["status"] == "fail"          # 2.27 ft > 1 ft
    assert names["steep channel faces"]["status"] in ("warn", "pass"), names
    patch = qa.health_patch(report)
    assert patch["iteration_cap_count"] >= 3 and patch["max_ws_error_ft"] == 2.27
    h = run_health.assess({"hecras_quality": dict(patch, volume=None)})
    assert _st(h, "WSE error") == "fail" and _st(h, "iteration caps") == "warn"


@test
def hecras_qa_assess_h5py_round_trip_and_cli_out_dir():
    """The same synthetic plan as a real HDF5 file, plus the CLI writing only --out."""
    _need_h5py()
    import h5py
    layout, root, _z = _qa_layout()
    d = tempfile.mkdtemp()
    out = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "hyd48.p01.hdf")
        th._write_h5(p, layout, root)
        with h5py.File(p, "a") as f:
            g = f.require_group("Results/Unsteady/Summary/Volume Accounting")
            g.attrs["Error Percent"] = 0.17
            g.attrs["Error"] = 2.7
            g.attrs["Total Boundary Flux of Water In"] = 100.0
            g.attrs["Total Boundary Flux of Water Out"] = 80.0
            g.attrs["Volume Starting"] = 0.0
            g.attrs["Volume Ending"] = 30.0
            g.attrs["Vol Accounting in"] = np.bytes_(b"Acre Feet")
        g01 = os.path.join(d, "hyd48.g01")
        with open(g01, "w", encoding="latin-1", newline="") as f:
            f.write(G01)
        report = qa.run_on_plan(p, out_dir=out, g01=g01)
        assert os.path.isfile(os.path.join(out, qa.QA_JSON))
        assert os.path.isfile(os.path.join(out, qa.QA_MD))
        assert os.path.isfile(os.path.join(out, qa.QA_GEOJSON))
        assert report["volume"]["error_pct"] == 0.17, report["volume"]
        assert report["storage"]["warn"] is True, report["storage"]   # 30/100 = 30 %
        assert _st({"checks": report["checks"]}, "volume error") == "pass"
        # --propose-fixes without accept writes a copy that is still the original inverts
        report2 = qa.run_on_plan(p, out_dir=out, g01=g01, propose_fixes=True, overwrite=True)
        copy = os.path.join(out, "hyd48_qa_copy.g01")
        assert os.path.isfile(copy) and os.path.isfile(os.path.join(out, qa.QA_CHANGES_CSV))
        assert "2038.75" in open(copy, encoding="latin-1").read()
        assert report2.get("invert_copy", {}).get("fields_rewritten") == 0
        # the input run folder was not given extra files
        assert not os.path.isfile(os.path.join(d, qa.QA_JSON))
        rc = qa.main([p, "--out", out, "--overwrite"])
        assert rc == 0
    finally:
        shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(out, ignore_errors=True)


@test
def hecras_qa_cli_help_and_ndbreach_routing():
    from nd_breach_runner.scripts import ndbreach_cli as cli
    try:
        qa._parser().parse_args(["--help"])
        assert False, "expected SystemExit"
    except SystemExit as e:
        assert e.code == 0
    ns = cli.build_parser().parse_args(["hecras-qa", "plan.p01.hdf"])
    assert ns.command == "hecras-qa" and ns.rest == ["plan.p01.hdf"]
    rc = cli.main(["hecras-qa", os.path.join(tempfile.gettempdir(), "no_such_plan_xyz.p01.hdf")])
    assert rc == 2


@test
def hecras_qa_find_plan_hdf_from_a_dam_folder():
    d = tempfile.mkdtemp()
    try:
        keep = os.path.join(d, "_hecras")
        os.makedirs(keep)
        fake = os.path.join(keep, "hyd48.p01.hdf")
        open(fake, "wb").write(b"not-hdf")
        assert qa.find_plan_hdf(d) == fake
        assert qa.find_plan_hdf(fake) == fake
        try:
            qa.find_plan_hdf(os.path.join(d, "empty"))
            assert False
        except FileNotFoundError:
            pass
        g01 = os.path.join(keep, "hyd48.g01")
        open(g01, "w").write("x")
        assert qa.find_g01(fake) == g01
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def hecras_qa_run_stage_calls_the_module_after_run_quality():
    src = open(os.path.join(os.path.dirname(qa.__file__), "hecras_engine.py"),
               encoding="utf-8").read()
    i = src.index("quality = run_quality(")
    j = src.index("hecras_qa.run_on_plan(", i)
    k = src.index('"quality": quality', j)
    assert i < j < k
    assert "units_fallback=hu" in src[j:j + 160]
    rh = open(run_health.__file__, encoding="utf-8").read()
    assert "WSE error" in rh and "storage remaining" in rh and "iteration caps" in rh
