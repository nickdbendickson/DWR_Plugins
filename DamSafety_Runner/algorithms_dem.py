"""Download DEM on the Runner provider (ndbreach:downloaddem).

DamSafety Screening's nddam:downloaddem is the full tool (county, state, ND LiDAR, 1 m
lidar tiles). The wizard asks for that id first. This algorithm is the same dialog when
Screening is installed, and a USGS 3DEP download for one dam when it is not, so Start here
can fetch terrain without the optional Screening plugin.
"""
import os

from qgis.core import (QgsProcessingAlgorithm, QgsProcessingException,
                       QgsProcessingOutputFile, QgsProcessingParameterBoolean,
                       QgsProcessingParameterEnum, QgsProcessingParameterFile,
                       QgsProcessingParameterFolderDestination, QgsProcessingParameterNumber,
                       QgsProcessingParameterString)

from .compat import FILE_FOLDER as _FOLDER, NUM_DOUBLE


class DownloadDemAlgorithm(QgsProcessingAlgorithm):
    def name(self):
        return "downloaddem"

    def displayName(self):
        return "Download DEM (dam, county, or state)"

    def group(self):
        return "Data preparation and tools"

    def groupId(self):
        return "tools"

    def shortHelpString(self):
        return ("Writes a local DEM for a dam. With DamSafety Screening installed this is that "
                "plugin's Download DEM tool (USGS 3DEP, ND DWR LiDAR, or 1 m lidar tiles, for a "
                "dam, a county or the state). Without Screening it downloads a USGS 3DEP GeoTIFF "
                "for one dam point: EPSG:5070, elevations in metres, 10 m or 1 m.")

    def createInstance(self):
        return DownloadDemAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterEnum(
            "SOURCE", "Source",
            ["USGS 3DEP", "ND DWR LiDAR (lidar.dwr.nd.gov)", "USGS 3DEP 1 m lidar tiles"],
            defaultValue=0))
        self.addParameter(QgsProcessingParameterEnum(
            "RES", "Local DEM resolution", ["10 m", "1 m"], defaultValue=0))
        self.addParameter(QgsProcessingParameterEnum(
            "SCOPE", "Area", ["Dam", "County", "State"], defaultValue=0))
        self.addParameter(QgsProcessingParameterString(
            "DAM_POINT", "Dam point, longitude,latitude", optional=True))
        self.addParameter(QgsProcessingParameterString(
            "DAM_ID", "Dam ID (names the file <DAM_ID>_10m_5070.tif)", optional=True))
        self.addParameter(QgsProcessingParameterNumber(
            "BUFFER_MI", "Buffer around the dam (miles)", NUM_DOUBLE, 10.0, minValue=1.0))
        self.addParameter(QgsProcessingParameterString(
            "BEARING_DEG", "Downstream bearing (deg from north; blank = centered on the dam)",
            optional=True))
        self.addParameter(QgsProcessingParameterString("COUNTY", "County", optional=True))
        self.addParameter(QgsProcessingParameterNumber(
            "CELL", "Cell size (m; 10 m = 32.8 ft; used only if RES is not set)", NUM_DOUBLE, 10.0,
            minValue=1.0, optional=True))
        self.addParameter(QgsProcessingParameterString("DWR_PATH", "ND LiDAR path", optional=True))
        self.addParameter(QgsProcessingParameterBoolean("ASCII_FT", "ND LiDAR ASCII feet grids", False))
        self.addParameter(QgsProcessingParameterBoolean("IMAGINE", "ND LiDAR DEM_Imagine", True))
        self.addParameter(QgsProcessingParameterString("WORK_CRS", "Extra CRS", optional=True))
        self.addParameter(QgsProcessingParameterString("BBOX", "1 m tiles box", optional=True))
        self.addParameter(QgsProcessingParameterFile(
            "DAM_FOLDER", "1 m tiles: dam folder", behavior=_FOLDER, optional=True))
        self.addParameter(QgsProcessingParameterNumber(
            "DOMAIN_PAD_M", "1 m tiles: margin (m; 500 m = 1,640 ft)", NUM_DOUBLE, 500.0,
            minValue=0.0))
        self.addParameter(QgsProcessingParameterFile(
            "TILE_FOLDER", "1 m tiles: tile folder", behavior=_FOLDER, optional=True))
        self.addParameter(QgsProcessingParameterBoolean(
            "LIDAR_DOWNLOAD", "1 m tiles: download the listed tiles", defaultValue=False))
        self.addParameter(QgsProcessingParameterNumber(
            "LIDAR_MAX_GB", "1 m tiles: largest download (GB)", NUM_DOUBLE, 10.0, minValue=0.1))
        self.addParameter(QgsProcessingParameterBoolean("LIDAR_KEEP_OLDER", "1 m tiles: keep older", False))
        self.addParameter(QgsProcessingParameterFile("FALLBACK_DEM", "1 m tiles: coarser DEM", optional=True))
        self.addParameter(QgsProcessingParameterFolderDestination("OUT", "Output folder"))
        self.addOutput(QgsProcessingOutputFile("VRT", "Local DEM"))

    def processAlgorithm(self, parameters, context, feedback):
        screening = _screening_download()
        if screening is not None:
            alg = screening()
            alg.initAlgorithm()
            return alg.processAlgorithm(parameters, context, feedback)
        source = self.parameterAsEnum(parameters, "SOURCE", context)
        scope = self.parameterAsEnum(parameters, "SCOPE", context)
        if source != 0 or scope != 0:
            raise QgsProcessingException(
                "County, state and ND LiDAR downloads are part of DamSafety Screening. "
                "Install DamSafety Screening, or download a USGS 3DEP DEM for one dam.")
        raw = (self.parameterAsString(parameters, "DAM_POINT", context) or "").strip()
        try:
            lon, lat = [float(x) for x in raw.replace(" ", "").split(",")[:2]]
        except ValueError:
            raise QgsProcessingException("Dam point must be longitude,latitude")
        out = self.parameterAsString(parameters, "OUT", context)
        if not out:
            raise QgsProcessingException("Choose an output folder")
        os.makedirs(out, exist_ok=True)
        cell = 10 if self.parameterAsEnum(parameters, "RES", context) == 0 else 1
        from .wizard_logic import dem_stem, point_dem_stem
        # Without a dam ID the download is named for its point, the rule DamSafety
        # Screening's core/dem_names.dam_scope_stem follows, so the wizard's
        # wizard_logic.point_dem_stem lookup finds this file again afterwards.
        dam_id = (dem_stem(self.parameterAsString(parameters, "DAM_ID", context))
                  or point_dem_stem(raw.replace(" ", "").split(",")[:2]) or "dam")
        bearing = (self.parameterAsString(parameters, "BEARING_DEG", context) or "").strip()
        from .core.dem_3dep import Cancelled, download_dam
        feedback.pushInfo("USGS 3DEP for one dam (DamSafety Screening is not installed)")

        def log(msg):
            feedback.pushInfo(msg)

        def progress(i, total):
            if feedback.isCanceled():
                raise Cancelled("cancelled")
            feedback.setProgress(int(90 * i / max(total, 1)))

        try:
            dest = download_dam(
                lon, lat, self.parameterAsDouble(parameters, "BUFFER_MI", context) or 10.0,
                cell, out, dam_id, bearing_deg=bearing or None, log=log, progress=progress,
                cancel=feedback.isCanceled)
        except Cancelled:
            feedback.pushInfo("Cancelled. Nothing was written.")
            return {"VRT": "", "OUT": out}
        except (IOError, ValueError, RuntimeError) as e:
            raise QgsProcessingException(str(e))
        feedback.setProgress(100)
        feedback.pushInfo("local DEM: {}".format(dest))
        return {"VRT": dest, "OUT": out}


def _screening_download():
    """Screening's Download DEM class, or None when that plugin is not installed."""
    try:
        from DamSafety_Screening.algorithms.download_dem import DownloadDem
        return DownloadDem
    except ImportError:
        return None


DEM_ALGORITHMS = (DownloadDemAlgorithm,)
