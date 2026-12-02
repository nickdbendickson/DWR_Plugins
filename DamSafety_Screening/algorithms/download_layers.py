"""Download every vector layer the three plugins need, plus the raster server list."""

from qgis.core import (QgsProcessingException, QgsProcessingParameterEnum,
                       QgsProcessingParameterFileDestination, QgsProcessingParameterNumber,
                       QgsProcessingParameterString)

from ..compat import NUM_DOUBLE
from ..core import offline
from ._common import UnitAlgorithm


class DownloadLayers(UnitAlgorithm):
    def name(self):
        return "downloadlayers"

    def displayName(self):
        return "0b - Download offline layers"

    def group(self):
        return "Dam screening"

    def groupId(self):
        return "dams"

    def createInstance(self):
        return DownloadLayers()

    def shortHelpString(self):
        return ("Downloads the vector layers all three plugins read (NID dams, flowlines, "
                "waterbodies, roads, railroads, structures, address points) for one county, "
                "or for a box around a dam. DWR dams and dam lines come from the DWR "
                "MapService (mapservice.dwr.nd.gov) for that same box. Writes one GeoPackage "
                "and the WMS and ArcGIS raster server list beside it. Selecting that package "
                "in the window adds the layers and the servers to the project.")

    def initAlgorithm(self, config=None):
        names = sorted(offline.COUNTIES)
        self.addParameter(QgsProcessingParameterEnum(
            "AREA", "Area", ["This county", "Around a dam"], defaultValue=0))
        self.addParameter(QgsProcessingParameterEnum("COUNTY", "County", names, defaultValue=0))
        self.addParameter(QgsProcessingParameterString(
            "LON", "Longitude (around a dam)", optional=True, defaultValue=""))
        self.addParameter(QgsProcessingParameterString(
            "LAT", "Latitude (around a dam)", optional=True, defaultValue=""))
        miles = QgsProcessingParameterNumber(
            "MILES", "Miles around the dam (half-width)", NUM_DOUBLE, 10.0, minValue=0.1)
        if hasattr(miles, "setHelp"):
            miles.setHelp("Used only for Around a dam. 10 miles reaches about 10 miles "
                          "north, south, east and west of the point.")
        self.addParameter(miles)
        self.addParameter(QgsProcessingParameterFileDestination(
            "OUT", "Offline package", "GeoPackage (*.gpkg)"))
        self._names = names

    def processAlgorithm(self, params, context, feedback):
        out = self.parameterAsFileOutput(params, "OUT", context)
        if not out.lower().endswith(".gpkg"):
            out += ".gpkg"
        area = self.parameterAsEnum(params, "AREA", context)
        try:
            if area == 1:
                try:
                    lon = float(str(self.parameterAsString(params, "LON", context)).strip())
                    lat = float(str(self.parameterAsString(params, "LAT", context)).strip())
                except (TypeError, ValueError):
                    raise QgsProcessingException(
                        "Around a dam needs a longitude and a latitude.")
                if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
                    raise QgsProcessingException(
                        "Around a dam needs a longitude from -180 to 180 and a latitude from -90 to 90.")
                miles = self.parameterAsDouble(params, "MILES", context)
                if not miles or miles <= 0:
                    miles = 10.0
                bbox = offline.box_around(lon, lat, miles)
                feedback.pushInfo("around a dam: {:.5f}, {:.5f}, {:.1f} miles".format(lon, lat, miles))
                r = offline.download_county(out, "around a dam", feedback, bbox=bbox)
            else:
                county = self._names[self.parameterAsEnum(params, "COUNTY", context)]
                r = offline.download_county(out, county, feedback)
        except QgsProcessingException:
            raise
        except Exception as e:
            raise QgsProcessingException(str(e))
        for note in r["notes"]:
            feedback.pushInfo(note)
        feedback.pushInfo("servers: " + r["servers"])
        return {"OUT": r["gpkg"]}