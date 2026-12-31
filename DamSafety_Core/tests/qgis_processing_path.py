"""sys.path entry for QGIS Processing: this build, not a leftover Debian tree.

The real-QGIS checks used to insert /usr/share/qgis/python/plugins before
`import processing`. That is the Debian QGIS 3 / Qt5 plugin. On a machine that
also has a conda Qt6 QGIS, that insert loads PyQt5 into the Qt6 interpreter:

    ImportError: PyQt5 classes cannot be imported in a QGIS build based on Qt6.

Call put_processing_on_path() after QgsApplication.initQgis().
"""
import os
import sys


def processing_plugin_dir():
    from qgis.core import QgsApplication
    here = os.path.join(QgsApplication.pkgDataPath(), "python", "plugins")
    if os.path.isdir(os.path.join(here, "processing")):
        return here
    debian = "/usr/share/qgis/python/plugins"
    if os.path.isdir(os.path.join(debian, "processing")):
        return debian
    return here


def put_processing_on_path():
    """Put this QGIS's Processing plugin directory first on sys.path. Returns it."""
    root = processing_plugin_dir()
    try:
        sys.path.remove(root)
    except ValueError:
        pass
    sys.path.insert(0, root)
    return root
