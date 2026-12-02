"""ND Data Updater - QGIS plugin entry point."""


def classFactory(iface):  # noqa: N802 - name required by QGIS
    try:
        from .plugin import NdDataUpdaterPlugin
        return NdDataUpdaterPlugin(iface)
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
