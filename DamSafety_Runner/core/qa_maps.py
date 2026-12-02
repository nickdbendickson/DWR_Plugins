"""QA maps written after every run into the dam's output folder:

  qa_inflow_map.png  hillshade + contours of the DEM near the dam, the crest line, the breach
                     (dam) point, the breach inflow point, the inflow search circle and the
                     downstream trace; the title gives the dam ID and the inflow elevation
                     against the top of dam.
  qa_depth_map.png   the maximum depth (ft) over a hillshade, with the trace and the dam.
                     v3.10.27 (#91): the title also gives the area at any depth, >= 0.1, 1 and
                     2 ft, the P99 and max velocity (with the depth at the max cell), and the
                     water-body mask (reporting only) is outlined and hatched.

QA_MAPS setting: "off" | "inflow" | "inflow+depth" (default). matplotlib (in the QGIS python)
draws them; without it a plain Qt image is drawn (hillshade and symbols, no contours). A map
never fails the run: write_qa_maps() catches everything and returns the problem as text.

3.11.0 (Docs & QA aerial-basemap spec, PierreD): both maps are drawn over an aerial photo
(core/basemap.py: ND DWR NAIP 2025 WMS, then Esri World Imagery, then USGS) with Esri street /
town labels above the flood, a scale bar (m and ft), a true-north arrow and a credit line
(imagery, flight dates, CRS, plugin version). QA_BASEMAP ("qa_basemap") = auto (default) |
imagery | hillshade; "qa_basemap_labels" (on). Offline, or when no service answers within the
map's 30 s network budget: pack imagery, else the hillshade as before (the credit says which;
"imagery" warns when it falls back). A grid with no CRS keeps the hillshade (no request).
The depth is Blues 0.35-1 at 60 % opacity with the 0.1 ft extent outlined in yellow."""
import math
import os
import time

import numpy as np

QA_OFF, QA_INFLOW, QA_BOTH = "off", "inflow", "inflow+depth"
QA_MODES = (QA_OFF, QA_INFLOW, QA_BOTH)
QA_LABELS = ("Off", "Inflow map only", "Inflow map and depth map")
DEFAULT_QA_MAPS = QA_BOTH
INFLOW_PNG = "qa_inflow_map.png"
DEPTH_PNG = "qa_depth_map.png"
FT = 0.3048
BASEMAP_PX = 1200          # longest side of the base map picture
DEPTH_ALPHA = 0.6


def normalize(mode):
    """A QA_MAPS value (name, label, index, bool or None) as one of QA_MODES."""
    if mode is None or mode == "":
        return DEFAULT_QA_MAPS
    if mode is True:
        return QA_BOTH
    if mode is False:
        return QA_OFF
    if isinstance(mode, (int, np.integer)) and not isinstance(mode, bool):
        if 0 <= int(mode) < len(QA_MODES):
            return QA_MODES[int(mode)]
        raise ValueError("QA_MAPS index {} is not one of 0-{}".format(mode, len(QA_MODES) - 1))
    m = str(mode).strip().lower().replace(" ", "")
    for name, label in zip(QA_MODES, QA_LABELS):
        if m in (name.replace(" ", ""), label.lower().replace(" ", "")):
            return name
    if m in ("none", "no", "false", "0"):
        return QA_OFF
    if m in ("both", "all", "depth", "yes", "true", "1"):
        return QA_BOTH
    raise ValueError("QA_MAPS must be one of {} (got {!r})".format(", ".join(QA_MODES), mode))


def _hillshade(z, cell):
    z = np.where(np.isfinite(z), z, np.nanmean(z) if np.isfinite(z).any() else 0.0)
    gy, gx = np.gradient(z, cell)
    slope = np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    az, alt = math.radians(315.0), math.radians(45.0)
    hs = math.sin(alt) * np.cos(slope) + math.cos(alt) * np.sin(slope) * np.cos(az - aspect)
    return np.clip(hs, 0, 1)


def _window(grid, centre, half):
    """(sub-array, extent) of `grid` within `half` m of `centre` (clipped to the grid)."""
    r0, c0 = grid.rc(centre[0] - half, centre[1] + half)
    r1, c1 = grid.rc(centre[0] + half, centre[1] - half)
    r0, c0 = max(r0, 0), max(c0, 0)
    r1, c1 = min(r1 + 1, grid.ny), min(c1 + 1, grid.nx)
    if r1 - r0 < 2 or c1 - c0 < 2:
        r0, c0, r1, c1 = 0, 0, grid.ny, grid.nx
    a = grid.masked()[r0:r1, c0:c1]
    x0 = grid.x0 + c0 * grid.dx
    y0 = grid.y0 - r0 * grid.dx
    return a, (x0, x0 + (c1 - c0) * grid.dx, y0 - (r1 - r0) * grid.dx, y0)


def _plt():
    import matplotlib
    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt
    return plt


def inflow_title(dam_id, inflow_z, top_m):
    if inflow_z is None or top_m is None or not np.isfinite(inflow_z):
        return "{}: breach inflow (elevation not known)".format(dam_id)
    return "{}: inflow at {:.1f} ft, {:.1f} ft below the top of dam ({:.1f} ft)".format(
        dam_id, inflow_z / FT, (top_m - inflow_z) / FT, top_m / FT)


def _bbox(ext):
    return (ext[0], ext[2], ext[1], ext[3])


def _px(bbox):
    W, H = bbox[2] - bbox[0], bbox[3] - bbox[1]
    if W >= H:
        return BASEMAP_PX, max(16, int(round(BASEMAP_PX * H / max(W, 1e-9))))
    return max(16, int(round(BASEMAP_PX * W / max(H, 1e-9)))), BASEMAP_PX


def _get_basemap(bbox, grid, opts):
    """core.basemap.render() for the map (None for no base map at all: matplotlib-less)."""
    from . import basemap as BM
    o = dict(opts or {})
    w, h = _px(bbox)
    return BM.render(bbox, getattr(grid, "crs_wkt", None) or None, w, h,
                     mode=o.get("mode", BM.DEFAULT_MODE), want_labels=o.get("labels", True),
                     budget_s=o.get("budget_s", BM.BUDGET_S), avoid=o.get("avoid", ()),
                     cache=o.get("cache"), opener=o.get("opener"), dirs=o.get("pack_dirs"))


def _version():
    try:
        from .damjson import plugin_version
        return "DamSafety Runner {}".format(plugin_version())
    except Exception:                        # noqa: BLE001
        return "DamSafety Runner"


def _finish(fig, ax, bbox, grid, bm, opts):
    """Scale bar, north arrow and credit; the map's record into opts["record"]."""
    from . import basemap as BM
    crs = getattr(grid, "crs_wkt", None) or None
    _ang, bar_m = BM.decorate(ax, bbox, crs)
    text = bm.credit(crs, _version(), (opts or {}).get("dem_label") or "the run's DEM")
    BM.footer(fig, text, ax=ax)
    rec = dict(bm.info)
    rec.update(credit=text, north_arrow=True, scale_bar_m=bar_m)
    if opts is not None and isinstance(opts.get("record"), dict):
        opts["record"][opts.get("key", "map")] = rec
    return rec


def point_check_overlay(point_check, dam_xy):
    """3.20.11: what the inflow map draws of the dam point check (core/dam_point_check.py), or
    None: the point given (when the check moved it or flagged it), how far, and on a review the
    embankment found but not used."""
    pc = point_check or {}
    if pc.get("outcome") not in ("moved", "review") or not pc.get("original_xy"):
        return None
    ox, oy = (float(v) for v in pc["original_xy"][:2])
    emb = pc.get("embankment") or {}
    return {"outcome": pc["outcome"], "original_xy": (ox, oy),
            "distance_m": math.hypot(ox - dam_xy[0], oy - dam_xy[1]),
            "moved_m": pc.get("moved_m"),
            "unused_line": (emb.get("line_xy") if pc["outcome"] == "review" else None)}


def draw_inflow_map(path, grid, dam_id, dam_xy, inflow_xy, top_m, radius_m=None, trace=None,
                    crest_line=None, breach_xy=None, basemap=None, point_check=None):
    """qa_inflow_map.png. `grid` is a core.grid.Grid of terrain (m) around the dam.
    `basemap`: options for core.basemap.render (mode, labels, avoid, ...; None = defaults).
    3.20.11 `point_check`: the run_report "dam_point_check" block; a moved or flagged point
    is drawn as a hollow red circle (the window widens to show it; when it is past the
    terrain read, an arrow at the map's edge points to it)."""
    half = max(3.0 * (radius_m or 90.0), 300.0)
    ov = point_check_overlay(point_check, dam_xy)
    if ov is not None:
        half = max(half, ov["distance_m"] + 60.0)
    a, ext = _window(grid, dam_xy, half)
    if ov is not None:
        ox, oy = ov["original_xy"]
        ov["inside"] = ext[0] <= ox <= ext[1] and ext[2] <= oy <= ext[3]
    r, c = grid.rc(*inflow_xy) if inflow_xy else (-1, -1)
    z = grid.masked()
    inflow_z = float(z[r, c]) if grid.inside(r, c) else None
    title = inflow_title(dam_id, inflow_z, top_m)
    if ov is not None and ov["outcome"] == "moved":
        title += " - dam point moved {:.0f} m".format(ov.get("moved_m") or ov["distance_m"])
    try:
        plt = _plt()
    except Exception:                        # noqa: BLE001 - no matplotlib: plain Qt image
        return _qt_map(path, a, ext, grid.dx, title, dam_xy, inflow_xy, trace, None,
                       original_xy=ov["original_xy"] if ov else None)
    opts = dict(basemap or {}, key="inflow_map")
    bbox = _bbox(ext)
    bm = _get_basemap(bbox, grid, opts)
    fig, ax = plt.subplots(figsize=(8, 8))
    try:
        im = None
        if bm.rgb is not None:
            ax.imshow(bm.rgb, extent=ext, interpolation="bilinear", zorder=0)
        else:
            ax.imshow(_hillshade(a, grid.dx), cmap="gray", extent=ext, zorder=0)
            im = ax.imshow(a, cmap="terrain", alpha=0.5, extent=ext, zorder=1)
        if np.isfinite(a).sum() > 4 and np.nanmax(a) > np.nanmin(a):
            lo, hi = np.nanmin(a), np.nanmax(a)
            step = max(0.5, round((hi - lo) / 12.0, 1))
            X = np.linspace(ext[0], ext[1], a.shape[1])
            Y = np.linspace(ext[3], ext[2], a.shape[0])
            if bm.rgb is not None:                       # over the photo: coloured contours
                cs = ax.contour(X, Y, a, levels=np.arange(math.floor(lo), hi + step, step),
                                cmap="terrain", linewidths=0.9, zorder=2)
                ax.clabel(cs, fontsize=6, fmt="%.0f", colors="w")
                im = cs
            else:
                cs = ax.contour(X, Y, a, levels=np.arange(math.floor(lo), hi + step, step),
                                colors="k", linewidths=0.4, zorder=2)
                ax.clabel(cs, fontsize=6, fmt="%.0f")
        if bm.labels is not None:
            ax.imshow(bm.labels, extent=ext, interpolation="bilinear", zorder=3)
        if crest_line:
            xy = np.asarray(crest_line, dtype=float)
            ax.plot(xy[:, 0], xy[:, 1], "-", color="saddlebrown", lw=3, label="crest line",
                    zorder=6)
        if trace is not None and len(trace) > 1:
            t = np.asarray(trace, dtype=float)
            ax.plot(t[:, 0], t[:, 1], "-", color="deepskyblue" if bm.rgb is not None else "b",
                    lw=1.5, label="downstream trace", zorder=6)
        if radius_m:
            ax.add_patch(plt.Circle(dam_xy, radius_m, fill=False, ls=":",
                                    color="w" if bm.rgb is not None else "k", zorder=6,
                                    label="inflow search ({:.0f} m)".format(radius_m)))
        if breach_xy is not None and tuple(breach_xy) != tuple(dam_xy) and ov is None:
            ax.plot(*breach_xy, "kx", ms=10, mec="w", label="dam point given", zorder=7)
        if ov is not None:
            _draw_point_check(ax, ov, dam_xy, ext)
        ax.plot(*dam_xy, "k*", ms=14, mec="w", label="breach (dam) point", zorder=7)
        if inflow_xy:
            ax.plot(*inflow_xy, "ro", ms=11, mec="w", label="breach inflow point", zorder=7)
        ax.set_xlim(ext[0], ext[1])
        ax.set_ylim(ext[2], ext[3])
        ax.set_aspect("equal")
        ax.ticklabel_format(useOffset=False, style="plain")
        ax.set_title(title, fontsize=10)
        ax.legend(fontsize=7, loc="lower left", framealpha=0.85).set_zorder(30)
        if im is not None:
            fig.colorbar(im, ax=ax, shrink=0.6, label="elevation (m)")
        _finish(fig, ax, bbox, grid, bm, opts)
        fig.savefig(path, dpi=100, bbox_inches="tight")
    finally:
        plt.close(fig)
    return path


def _edge_arrow(dam_xy, target, ext, frac=0.08):
    """(tail, head) of an arrow inside the window `ext` pointing from dam_xy to `target`
    (outside the window): it ends at the window's edge."""
    dx, dy = target[0] - dam_xy[0], target[1] - dam_xy[1]
    n = math.hypot(dx, dy) or 1.0
    ux, uy = dx / n, dy / n
    ts = []
    for v, lo, hi, p in ((ux, ext[0], ext[1], dam_xy[0]), (uy, ext[2], ext[3], dam_xy[1])):
        if abs(v) > 1e-12:
            ts.append(((hi if v > 0 else lo) - p) / v)
    t = max(0.0, min(ts) if ts else 0.0)
    w = min(ext[1] - ext[0], ext[3] - ext[2])
    head = (dam_xy[0] + ux * t * 0.97, dam_xy[1] + uy * t * 0.97)
    tail = (head[0] - ux * frac * w, head[1] - uy * frac * w)
    return tail, head


def _draw_point_check(ax, ov, dam_xy, ext):
    """The dam point check overlay (3.20.11)."""
    lbl = "point given ({}, {:.0f} m)".format(
        "moved" if ov["outcome"] == "moved" else "dam point check: review", ov["distance_m"])
    if ov.get("inside", True):
        ax.plot(*ov["original_xy"], "o", ms=13, mfc="none", mec="red", mew=2.2, label=lbl,
                zorder=8)
    else:
        tail, head = _edge_arrow(dam_xy, ov["original_xy"], ext)
        ax.annotate("", xy=head, xytext=tail, zorder=8,
                    arrowprops=dict(arrowstyle="-|>", color="red", lw=2.2))
        ax.plot([], [], "-", color="red", lw=2.2, label=lbl + " (off the map)")
    line = ov.get("unused_line")
    if line and len(line) >= 2:
        xy = np.asarray(line, dtype=float)
        ax.plot(xy[:, 0], xy[:, 1], "--", color="darkorange", lw=2.2,
                label="embankment found (not used)", zorder=6)


def depth_title(dam_id, acres, dmax_ft, metrics=None):
    """The depth map's title: the 0.1 ft line as before, then (v3.10.27) the #91 figures."""
    t = "{}: max depth (ft), {:,.0f} ac over 0.1 ft, max {:.2f} ft".format(dam_id, acres, dmax_ft)
    try:
        from .report_metrics import qa_title_lines
        more = qa_title_lines(metrics)
    except Exception:                        # noqa: BLE001
        more = []
    return "\n".join([t] + more)


def draw_depth_map(path, grid, depth_m, dam_id, dam_xy, inflow_xy=None, trace=None,
                   metrics=None, water_mask=None, basemap=None):
    """qa_depth_map.png: the max depth (ft) of the final model grid over an aerial photo (3.11.0;
    the hillshade when there is none). `metrics`: the run summary (report_metrics fields go
    into the title); `water_mask`: bool array on `grid` drawn as a hatched outline (reporting
    only); `basemap`: options for core.basemap.render."""
    d = np.asarray(depth_m, dtype=float) / FT
    wet = np.isfinite(d) & (d > 0.1)
    z = grid.masked()
    ext = (grid.x0, grid.x0 + grid.nx * grid.dx, grid.y0 - grid.ny * grid.dx, grid.y0)
    acres = wet.sum() * grid.dx * grid.dx / 4046.86
    title = depth_title(dam_id, acres, float(np.nanmax(d)) if wet.any() else 0.0, metrics)
    wm = None
    if water_mask is not None and np.shape(water_mask) == d.shape and np.any(water_mask):
        wm = np.asarray(water_mask, dtype=bool)
    try:
        plt = _plt()
    except Exception:                        # noqa: BLE001
        return _qt_map(path, z, ext, grid.dx, title, dam_xy, inflow_xy, trace, np.where(wet, d, np.nan))
    lim = ext
    if wet.any():
        rr, cc = np.where(wet)
        pad = 10 * grid.dx
        lim = (max(ext[0], grid.x0 + cc.min() * grid.dx - pad),
               min(ext[1], grid.x0 + (cc.max() + 1) * grid.dx + pad),
               max(ext[2], grid.y0 - (rr.max() + 1) * grid.dx - pad),
               min(ext[3], grid.y0 - rr.min() * grid.dx + pad))
    bbox = _bbox(lim)
    opts = dict(basemap or {}, key="depth_map")
    bm = _get_basemap(bbox, grid, opts)
    X = grid.x0 + (np.arange(grid.nx) + 0.5) * grid.dx
    Y = grid.y0 - (np.arange(grid.ny) + 0.5) * grid.dx
    fig, ax = plt.subplots(figsize=(9, 8))
    try:
        from . import basemap as BM
        if bm.rgb is not None:
            ax.imshow(bm.rgb, extent=lim, interpolation="bilinear", zorder=0)
        else:
            ax.imshow(_hillshade(z, grid.dx), cmap="gray", extent=ext, zorder=0)
        im = ax.imshow(np.where(wet, d, np.nan), cmap=BM.depth_cmap(), extent=ext, vmin=0,
                       vmax=max(1.0, float(np.nanpercentile(d[wet], 98))) if wet.any() else 1.0,
                       alpha=DEPTH_ALPHA, interpolation="nearest", zorder=2)
        if bm.labels is not None:
            ax.imshow(bm.labels, extent=lim, interpolation="bilinear", zorder=3)
        if wet.any():
            ax.contour(X, Y, wet.astype(float), levels=[0.5], colors="yellow", linewidths=1.0,
                       zorder=4)
            ax.plot([], [], "-", color="yellow", label="0.1 ft extent")
        if trace is not None and len(trace) > 1:
            t = np.asarray(trace, dtype=float)
            ax.plot(t[:, 0], t[:, 1], "r-", lw=0.8, label="downstream trace", zorder=5)
        if wm is not None:
            ax.contourf(X, Y, wm.astype(float), levels=[0.5, 1.5], colors="none",
                        hatches=["////"], zorder=5)
            ax.contour(X, Y, wm.astype(float), levels=[0.5], colors="darkorange",
                       linewidths=1.0, zorder=5)
            ax.plot([], [], "-", color="darkorange", label="water-body mask (reporting only)")
        ax.plot(*dam_xy, "k*", ms=12, mec="w", label="dam", zorder=7)
        ax.set_xlim(lim[0], lim[1])
        ax.set_ylim(lim[2], lim[3])
        ax.set_aspect("equal")
        ax.ticklabel_format(useOffset=False, style="plain")
        ax.set_title(title, fontsize=10)
        ax.legend(fontsize=7, loc="lower left", framealpha=0.85).set_zorder(30)
        fig.colorbar(im, ax=ax, shrink=0.6, label="max depth (ft)")
        _finish(fig, ax, bbox, grid, bm, opts)
        fig.savefig(path, dpi=90, bbox_inches="tight")
    finally:
        plt.close(fig)
    return path


def _qt_has_fonts():
    """True when Qt can draw text here. Text needs a QGuiApplication: without one (the command
    line, a batch worker) Qt does not raise, it aborts the whole process (3.20.0)."""
    try:
        from qgis.PyQt.QtCore import QCoreApplication
        from qgis.PyQt.QtGui import QGuiApplication
        return isinstance(QCoreApplication.instance(), QGuiApplication)
    except Exception:                        # noqa: BLE001
        return False


def _qt_map(path, a, ext, cell, title, dam_xy, inflow_xy, trace, depth_ft, original_xy=None):
    """Fallback without matplotlib: a Qt image (hillshade, depth in blue, symbols). The title
    is left off when there is no Qt application to draw text with (_qt_has_fonts)."""
    from qgis.PyQt.QtGui import QImage, QPainter, QColor, QPen
    from qgis.PyQt.QtCore import QPointF
    hs = (_hillshade(a, cell) * 255).astype(np.uint8)
    h, w = hs.shape
    fmt = getattr(QImage, "Format_RGB32", None)          # Qt6 scopes the enum
    if fmt is None:
        fmt = QImage.Format.Format_RGB32
    img = QImage(w, h + 20, fmt)
    img.fill(QColor(255, 255, 255))
    for r in range(h):
        for c in range(w):
            v = int(hs[r, c])
            if depth_ft is not None and np.isfinite(depth_ft[r, c]):
                img.setPixel(c, r + 20, QColor(max(0, v - 120), max(0, v - 60), 255).rgb())
            else:
                img.setPixel(c, r + 20, QColor(v, v, v).rgb())
    p = QPainter(img)
    try:
        def px(x, y):
            return QPointF((x - ext[0]) / (ext[1] - ext[0]) * w, 20 + (ext[3] - y) / (ext[3] - ext[2]) * h)
        if trace is not None and len(trace) > 1:
            p.setPen(QPen(QColor(0, 0, 255), 2))
            pts = [px(*t) for t in trace]
            for i in range(len(pts) - 1):
                p.drawLine(pts[i], pts[i + 1])
        p.setPen(QPen(QColor(0, 0, 0), 2))
        p.drawEllipse(px(*dam_xy), 5, 5)
        if inflow_xy:
            p.setPen(QPen(QColor(255, 0, 0), 3))
            p.drawEllipse(px(*inflow_xy), 5, 5)
        if original_xy is not None:          # 3.20.11: the dam point given (clamped to the map)
            ox = min(max(original_xy[0], ext[0]), ext[1])
            oy = min(max(original_xy[1], ext[2]), ext[3])
            p.setPen(QPen(QColor(255, 0, 0), 2))
            p.drawEllipse(px(ox, oy), 9, 9)
        if _qt_has_fonts():
            p.setPen(QPen(QColor(0, 0, 0)))
            p.drawText(4, 14, title.split("\n")[0])
    finally:
        p.end()
    if not img.save(path, "PNG"):
        raise OSError("could not save {}".format(path))
    return path


def write_qa_maps(mode, out_folder, dam_id, terrain_grid, dam_xy, inflow_xy, top_m, radius_m=None,
                  trace=None, crest_line=None, breach_xy=None, model_grid=None, depth_m=None,
                  log=None, metrics=None, water_mask=None, basemap=None, basemap_labels=True,
                  avoid=(), dem_label=None, basemap_opts=None, point_check=None):
    """Write the QA maps `mode` asks for into `out_folder`. Never raises.
    Returns ({"inflow_map": path, "depth_map": path, "seconds": s, "mode": mode,
    "basemap": {"mode", "inflow_map": {...}, "depth_map": {...}}}, [problems]).
    basemap: qa_basemap (auto | imagery | hillshade); basemap_labels: qa_basemap_labels;
    avoid: folders the tile cache must not be in (the run / input folders; out_folder always)."""
    out, problems = {}, []
    t0 = time.time()
    try:
        mode = normalize(mode)
    except ValueError as e:
        return {"mode": str(mode)}, [str(e)]
    out["mode"] = mode
    if mode == QA_OFF:
        return out, problems
    from . import basemap as BM
    try:
        bmode = BM.normalize_mode(basemap)
    except ValueError as e:
        problems.append(str(e))
        bmode = BM.DEFAULT_MODE
    record = {}
    opts = dict(basemap_opts or {})
    opts.update(mode=bmode, labels=bool(basemap_labels), record=record,
                avoid=tuple(a for a in (tuple(avoid or ()) + (out_folder,)) if a),
                dem_label=dem_label)
    out["basemap"] = {"mode": bmode, "labels": bool(basemap_labels), "maps": record}
    try:
        os.makedirs(out_folder, exist_ok=True)
    except OSError as e:
        return out, ["QA maps not written: {}".format(e)]
    jobs = [("inflow_map", INFLOW_PNG, lambda p: draw_inflow_map(
        p, terrain_grid, dam_id, dam_xy, inflow_xy, top_m, radius_m, trace, crest_line, breach_xy,
        basemap=opts, point_check=point_check), terrain_grid is not None)]
    if mode == QA_BOTH:
        jobs.append(("depth_map", DEPTH_PNG, lambda p: draw_depth_map(
            p, model_grid, depth_m, dam_id, dam_xy, inflow_xy, trace, metrics, water_mask,
            basemap=opts), model_grid is not None and depth_m is not None))
    for key, name, fn, ok in jobs:
        if not ok:
            problems.append("QA {} not written: no data for it".format(key.replace("_", " ")))
            continue
        try:
            out[key] = fn(os.path.join(out_folder, name))
        except Exception as e:  # noqa: BLE001 - a QA map never fails the run
            problems.append("QA {} not written: {}: {}".format(key.replace("_", " "), type(e).__name__, e))
    for key, rec in record.items():
        if rec.get("source") == "hillshade" and bmode == "imagery":
            problems.append("QA {}: no aerial imagery ({}); drawn over the hillshade".format(
                key.replace("_", " "), rec.get("fallback") or "no answer"))
    credits = [rec.get("credit") for rec in record.values() if rec.get("credit")]
    if credits:
        out["basemap"]["credit"] = credits[0]
    if point_check_overlay(point_check, dam_xy) is not None and out.get("inflow_map"):
        out["point_check"] = True                         # 3.20.11: the overlay was drawn
    out["seconds"] = round(time.time() - t0, 2)
    if log:
        for p in problems:
            log(p)
    return out, problems
