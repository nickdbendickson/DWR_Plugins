from qgis.core import QgsProcessingProvider
from .algorithm import NDPMPAlgorithm
from .algorithm_hydro import InflowHydrographAlgorithm
from .algorithm_pothole import PotholeStorageAlgorithm
from .algorithm_spatial_snow import SpatialDistributionAlgorithm, SnowmeltAlgorithm
from .algorithm_hms import ExportHMSAlgorithm
from .algorithm_atlas14 import ALGORITHMS as ATLAS14_ALGORITHMS

SETTING_DATA_HOME = "nd_pmp/data_home"   # QgsSettings key: path to the 'PMP_Evaluation_Tool' folder


class NDPMPProvider(QgsProcessingProvider):
    def id(self):
        return "ndpmp"

    def name(self):
        return "DamSafety PMP"

    def longName(self):
        return "DamSafety PMP"

    def loadAlgorithms(self):
        from DamSafety_Core.damsuite.help_link import add_guided
        add_guided(self, NDPMPAlgorithm)
        add_guided(self, InflowHydrographAlgorithm)
        add_guided(self, PotholeStorageAlgorithm)
        add_guided(self, SpatialDistributionAlgorithm)
        add_guided(self, SnowmeltAlgorithm)
        add_guided(self, ExportHMSAlgorithm)
        for alg in ATLAS14_ALGORITHMS:      # NOAA Atlas 14 group (0.6.0; shared core in noaa14/)
            add_guided(self, alg)
