# -*- coding: utf-8 -*-
def _install_transform_guard():
    """Re-create intermittently invalid coordinate transformations (see damsuite/transformguard.py).
    Loaded by file so it runs before any plugin module imports QgsCoordinateTransform."""
    try:
        import importlib.util
        import os
        # Core 1.0.0: damsuite lives in the DamSafety_Core plugin beside this one
        here = os.path.dirname(os.path.abspath(__file__))
        spec = importlib.util.spec_from_file_location(
            "_nd_transformguard", os.path.join(os.path.dirname(here), "DamSafety_Core",
                                               "damsuite", "transformguard.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.install()
    except Exception:
        pass


_install_transform_guard()


def classFactory(iface):
    """QGIS plugin entry point."""
    try:
        # The plugin module itself imports without Core. Ask for Core first, or a missing
        # Core is swallowed later and the menu still appears.
        import DamSafety_Core.damsuite  # noqa: F401
        from .plugin import NDdamHazardHelperPlugin
        return NDdamHazardHelperPlugin(iface)
    except ImportError as exc:
        text = str(exc)
        if "damsuite" in text or "DamSafety_Core" in text or "tm11_curves" in text:
            return _MissingCore(iface)
        raise


class _MissingCore(object):
    def __init__(self, iface):
        self.iface = iface

    def initGui(self):
        try:
            self.iface.messageBar().pushCritical(
                "Dam safety", "Install DamSafety Core first, then restart QGIS.")
        except Exception:
            pass

    def unload(self):
        pass
