"""M13 regression: the ND 5.2.1.2 AADT join search radius on a feet-CRS dam folder.

algorithms_ndhazard._join_aadt takes 30 m, or an AADT_JOIN_FT value, as the search radius. The join
once measured in the grid's own units, so on a feet CRS 30 m was read as 30 ft (~9 m) and overtopped
roads stopped matching their traffic layer. It now measures in metres (road_aadt.Join, EPSG:5070):
the roads are moved there, and the overtopped part is asked for in the grid's own coordinates."""
import shutil
import tempfile

from nd_breach_runner.core import nd_hazard as nh
from nd_breach_runner.tests.registry import test
from nd_breach_runner.tests.test_aadt_road_rule import _hpms
from nd_breach_runner.tests.test_ndhazard_tool import _load_tool

UNIT_M = {"EPSG:2265": 0.3048, "EPSG:4326": 1.0e5}      # metres per unit (the rest 1): feet, degrees


def _joined(grid, off, ft=0, srs=5070):
    """The AADT a road on a grid in the CRS `grid` takes from a traffic line `off` beside it in a file in
    the CRS `srs`. Another line, as near, follows the road's dry part: it is taken when the wet test reads
    the wrong coordinates."""
    an, fq, _ = _load_tool()
    unit_m = UNIT_M.get(grid, 1.0)

    class Scale(fq.QgsCoordinateTransform):
        """To metres and back; as in QGIS, a transform from or to no CRS moves nothing."""
        def __init__(self, src, dst, *_a):
            a, b = src.authid(), dst.authid()
            self.k = UNIT_M.get(a, 1.0) / UNIT_M.get(b, 1.0) if a and b else 1.0

        def transform(self, p):
            return fq.QgsPointXY(p.x() * self.k, p.y() * self.k)
    an.QgsCoordinateTransform = Scale
    d = tempfile.mkdtemp()
    try:
        p = _hpms(d, lines=[([(0, off), (200, off)], 10113.0), ([(200, off), (1000, off)], 60.0)], srs=srs)
        a = an.NDHazardAlgorithm()
        a.initAlgorithm()
        road = nh.Road("overtopped", 0.8, x=100.0 / unit_m, y=0.0)        # aadt is None -> needs a join
        a._road_parts = {id(road): [[(0.0, 0.0), (1000.0 / unit_m, 0.0)]]}
        a._is_wet = lambda x, y: x * unit_m < 200.0
        ctx, fb = fq.QgsProcessingContext(), fq.QgsProcessingFeedback()
        a._join_aadt({"AADT_JOIN_FT": ft, "AADT_LAYERS": p}, ctx, None, fq.QgsCoordinateReferenceSystem(grid),
                     [road], fb)
        assert not fb.errors, fb.errors
        return road.aadt
    finally:
        shutil.rmtree(d, ignore_errors=True)


@test
def m13_aadt_radius_is_metres_in_a_feet_crs():
    for grid in ("EPSG:26914", "EPSG:2265"):
        # 30 m by default: 20 m off is the road's line (a 30 ft radius missed it), 35 m off is not
        assert _joined(grid, 20.0) == 10113.0, grid
        assert _joined(grid, 35.0) is None, grid
        # an explicit AADT_JOIN_FT is feet on the ground in both: 50 ft = 15.24 m
        assert _joined(grid, 15.0, ft=50.0) == 10113.0, grid
        assert _joined(grid, 16.0, ft=50.0) is None, grid


@test
def m13_rasters_without_a_crs_join_in_their_own_coordinates():
    """Such a folder is taken as it is: a traffic file moved to EPSG:5070 would lie away from its road."""
    assert _joined("", 20.0, srs=4326) == 10113.0
