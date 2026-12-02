def _core_missing(exc):
    text = str(exc)
    return "damsuite" in text or "DamSafety_Core" in text or "tm11_curves" in text


class _MissingCore(object):
    """QGIS still loads the plugin. Say what to install instead of a raw import error."""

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


def classFactory(iface):
    try:
        # The plugin module imports without Core (its Core import is swallowed). Ask first,
        # or the missing Core shows up later as a raw error inside initGui.
        import DamSafety_Core.damsuite  # noqa: F401
        from .plugin import NDPMPPlugin
        return NDPMPPlugin(iface)
    except ImportError as exc:
        if _core_missing(exc):
            return _MissingCore(iface)
        raise
