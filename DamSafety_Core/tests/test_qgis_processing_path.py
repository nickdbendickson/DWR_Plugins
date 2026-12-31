"""This QGIS's Processing plugin must win over /usr/share/qgis (Qt5) on Qt6.

Reproduces the Linux Qt6 failure of qgis_si_copies_check.py when Debian QGIS 3
is also installed: a /usr/share/qgis/python/plugins insert made `import
processing` load PyQt5. After put_processing_on_path(), processing comes from
QgsApplication.pkgDataPath().

    QT_QPA_PLATFORM=offscreen python3 DamSafety_Core/tests/test_qgis_processing_path.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis.core import QgsApplication                                # noqa: E402
from qgis.PyQt.QtCore import QT_VERSION_STR                         # noqa: E402
from qgis_processing_path import (                                  # noqa: E402
    processing_plugin_dir, put_processing_on_path)

FAILS = []


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + label + ("" if ok else " - " + str(detail)))
    if not ok:
        FAILS.append(label)


app = QgsApplication([], False)
app.initQgis()
# The old checks inserted this first. On Qt6 with Debian QGIS 3 present it is poison.
sys.path.insert(0, "/usr/share/qgis/python/plugins")
root = put_processing_on_path()
check("this build's processing dir is first on sys.path",
      sys.path[0] == root, sys.path[:3])
want_dir = processing_plugin_dir()
check("processing_plugin_dir is this QGIS prefix",
      want_dir == os.path.join(QgsApplication.pkgDataPath(), "python", "plugins")
      or not os.path.isdir(os.path.join(
          QgsApplication.pkgDataPath(), "python", "plugins", "processing")),
      (want_dir, QgsApplication.pkgDataPath(), QT_VERSION_STR))
for name in list(sys.modules):
    if name == "processing" or name.startswith("processing."):
        del sys.modules[name]
import processing                                                   # noqa: E402
got = os.path.realpath(os.path.dirname(processing.__file__))
want = os.path.realpath(os.path.join(root, "processing"))
check("import processing loads this QGIS, not /usr/share",
      got == want, (got, want, QT_VERSION_STR))
app.exitQgis()
print("FAILED: %d" % len(FAILS) if FAILS else "all ok")
sys.stdout.flush()
os._exit(1 if FAILS else 0)
