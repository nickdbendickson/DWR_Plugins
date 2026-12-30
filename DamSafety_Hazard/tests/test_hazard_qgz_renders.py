"""A project saved with the ACER style reopens with a working ramp and renders
(not magenta / not background). Regression for the qgz that rendered nothing
until ticked+zoomed, then magenta: the renderer carried nan classification
min/max. Offscreen; run with the QGIS python."""
import os
import sys
import tempfile
import unittest

from qgis.core import (
    QgsApplication, QgsProject, QgsRasterLayer, QgsRectangle,
    QgsMapRendererParallelJob, QgsMapSettings,
)
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from DamSafety_Hazard import helpers, styles  # noqa: E402


def _write_zone_tif(path):
    """3x3 int16 grid: a row of 1, a row of 2, a row of 3, georeferenced."""
    from osgeo import gdal, osr
    import numpy as np
    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(path, 3, 3, 1, gdal.GDT_Int16)
    ds.SetGeoTransform((500000.0, 10.0, 0, 4900000.0, 0, -10.0))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(32614)
    ds.SetProjection(srs.ExportToWkt())
    a = np.array([[1, 1, 1], [2, 2, 2], [3, 3, 3]], dtype="int16")
    ds.GetRasterBand(1).WriteArray(a)
    ds.GetRasterBand(1).SetNoDataValue(-9999)
    ds = None


class TestAcerQgzRenders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication([], False)
        cls.app.initQgis()

    @classmethod
    def tearDownClass(cls):
        cls.app.exitQgis()

    def test_styled_layer_renders_zones(self):
        tmp = tempfile.mkdtemp()
        tif = os.path.join(tmp, "Hazard_Foundations.tif")
        _write_zone_tif(tif)
        lyr = QgsRasterLayer(tif, "ACER zones Houses")
        self.assertTrue(lyr.isValid())
        self.assertTrue(helpers.apply_acer11_style(lyr))

        # the saved-on-renderer range must be the class range, not nan
        ren = lyr.renderer()
        self.assertAlmostEqual(ren.classificationMin(), helpers.CLASS_HIGH)
        self.assertAlmostEqual(ren.classificationMax(), helpers.CLASS_LOW)

        p = QgsProject.instance()
        p.addMapLayer(lyr)
        p.write(os.path.join(tmp, "t.qgz"))  # must survive save/reload
        p.clear()

        p2 = QgsProject.instance()
        p2.read(os.path.join(tmp, "t.qgz"))
        l2 = list(p2.mapLayers().values())[0]
        self.assertTrue(l2.isValid())
        ren2 = l2.renderer()
        self.assertAlmostEqual(ren2.classificationMin(), helpers.CLASS_HIGH)
        self.assertAlmostEqual(ren2.classificationMax(), helpers.CLASS_LOW)

        ms = QgsMapSettings()
        ms.setLayers([l2])
        ms.setDestinationCrs(p2.crs())
        ms.setOutputSize(QSize(90, 90))
        ms.setBackgroundColor(QColor("#ffffff"))
        ms.setExtent(l2.extent())
        job = QgsMapRendererParallelJob(ms)
        job.start()
        job.waitForFinished()
        img = job.renderedImage()
        colors = set(img.pixelColor(x, y).name() for x in range(0, 90, 3)
                     for y in range(0, 90, 3))
        self.assertNotIn("#ff00ff", colors, "magenta = unmapped values rendered")
        zones = {c for c in colors if c in ("#ef9897", "#f9f4a3", "#c4e0ad")}
        self.assertTrue(zones, "no zone colour rendered; got {}".format(colors))

    def test_depth_style_range_survives_reopening(self):
        tmp = tempfile.mkdtemp()
        tif = os.path.join(tmp, "depth.tif")
        _write_zone_tif(tif)
        lyr = QgsRasterLayer(tif, "Depth")
        self.assertTrue(styles.style_depth(lyr, 12.0))
        p = QgsProject()
        p.addMapLayer(lyr)
        self.assertTrue(p.write(os.path.join(tmp, "d.qgz")))
        q = QgsProject()
        self.assertTrue(q.read(os.path.join(tmp, "d.qgz")))
        ren = list(q.mapLayers().values())[0].renderer()
        self.assertAlmostEqual(ren.classificationMin(), 0.0)
        self.assertAlmostEqual(ren.classificationMax(), 12.0)


if __name__ == "__main__":
    unittest.main()
