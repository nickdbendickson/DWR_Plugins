"""Tool 0's ArcGIS feature paging (core/offline._query), issue #792. No network: the page
reader is a fake server.

A service whose maxRecordCount is below the 2,000 rows asked for answers a flagged SHORT
page (exceededTransferLimit true with 1,000 rows). The loop used to stop at any short page,
so the county package held the first 1,000 roads / structures and nothing said so. Paging now
goes on while the service flags more (or sent a full page), the offset advances by the rows
actually received, the layer count is logged, and the 250,000-row ceiling warns.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
sys.path.insert(0, HERE)

from qgis.core import QgsProcessingFeedback  # noqa: E402
import nd_dam_screening.core.offline as off  # noqa: E402

BOX = (-99.25, 47.50, -98.45, 47.95)


class _Server(object):
    """An ArcGIS layer of `total` rows that never sends more than `limit` rows per request
    (its maxRecordCount), whatever resultRecordCount asks for."""

    def __init__(self, total, limit, flag="top", flag_on_full_last=True):
        self.total, self.limit, self.flag = total, limit, flag
        self.flag_on_full_last = flag_on_full_last
        self.calls = []

    def __call__(self, url, bbox, offset, page):
        assert bbox == BOX and url == "https://example.invalid/FeatureServer/0"
        self.calls.append((offset, page))
        n = min(self.limit, page)
        rows = [{"type": "Feature", "properties": {"OBJECTID": i}}
                for i in range(offset, min(offset + n, self.total))]
        more = offset + len(rows) < self.total
        fc = {"type": "FeatureCollection", "features": rows}
        if self.flag == "top":
            fc["exceededTransferLimit"] = more
        elif self.flag == "properties":
            fc["properties"] = {"exceededTransferLimit": more}
        # flag == "none": a server that never sends the flag (f=geojson on some releases)
        return fc


def _ids(feats):
    return [f["properties"]["OBJECTID"] for f in feats]


def _run(server, **kw):
    real = off._query_page
    off._query_page = server
    try:
        return off._query("https://example.invalid/FeatureServer/0", BOX, **kw)
    finally:
        off._query_page = real


# 1. maxRecordCount 1000 under a 2000-row request: flagged short pages, every row, no gap
srv = _Server(2500, 1000)
fb = QgsProcessingFeedback()
feats = _run(srv, feedback=fb, name="nd_roads")
assert _ids(feats) == list(range(2500)), (len(feats), _ids(feats)[:3], _ids(feats)[-3:])
assert [o for o, _p in srv.calls] == [0, 1000, 2000], srv.calls
assert all(p == 2000 for _o, p in srv.calls)
assert fb.log[-1] == "nd_roads: 2500 features in 3 page(s)", fb.log
assert not fb.warnings

# 2. the flag under "properties" (f=geojson) is read the same way
srv = _Server(2500, 1000, flag="properties")
assert _ids(_run(srv)) == list(range(2500))
assert [o for o, _p in srv.calls] == [0, 1000, 2000], srv.calls

# 3. a server that never sends the flag: a full page asks again, a short page ends it
srv = _Server(4500, 2000, flag="none")
assert _ids(_run(srv)) == list(range(4500))
assert [o for o, _p in srv.calls] == [0, 2000, 4000], srv.calls
srv = _Server(4000, 2000, flag="none")              # exactly full last page: one empty read
assert _ids(_run(srv)) == list(range(4000))
assert [o for o, _p in srv.calls] == [0, 2000, 4000], srv.calls

# 4. a classic server that says "no more" on a full last page is believed (no extra request)
srv = _Server(4000, 2000)
assert _ids(_run(srv)) == list(range(4000))
assert [o for o, _p in srv.calls] == [0, 2000], srv.calls

# 5. one short unflagged page is the whole layer; an empty layer is one request
srv = _Server(37, 2000)
assert _ids(_run(srv)) == list(range(37)) and srv.calls == [(0, 2000)]
srv = _Server(0, 2000)
assert _run(srv) == [] and srv.calls == [(0, 2000)]

# 6. the ceiling: stops, keeps what it has, and warns that the layer is incomplete
srv = _Server(10000, 1000)
fb = QgsProcessingFeedback()
feats = _run(srv, feedback=fb, name="nd_structures", ceiling=2500)
assert _ids(feats) == list(range(3000)), len(feats)
assert len(srv.calls) == 3, srv.calls
assert len(fb.warnings) == 1 and "nd_structures: stopped at 3000 features" in fb.warnings[0], fb.warnings
assert "incomplete" in fb.warnings[0]
assert fb.log[-1] == "nd_structures: 3000 features in 3 page(s)", fb.log[-1]

# 7. a service error is raised, not swallowed
def _err(url, bbox, offset, page):
    return {"error": {"code": 400, "message": "Invalid query"}}
try:
    _run(_err)
except RuntimeError as e:
    assert "Invalid query" in str(e)
else:
    raise AssertionError("a service error must raise")

# 8. the real page size and ceiling are the documented ones
assert off.QUERY_PAGE == 2000 and off.QUERY_CEILING == 250000

print("OK: offline paging (flagged short pages, geojson flag, no flag, ceiling warning)")
