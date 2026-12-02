def classFactory(iface):
    try:
        # The plugin module imports without Core. Ask first, or the missing Core shows up
        # later as a raw error inside initGui.
        import DamSafety_Core.damsuite  # noqa: F401
        from .plugin import Plugin
        return Plugin(iface)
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
