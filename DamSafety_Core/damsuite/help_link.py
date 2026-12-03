"""The Help button on a Processing tool opens the suite user guide.

The guide is docs/USER_GUIDE.md in this repository. A QGIS install does not ship that
file beside the plugin, so the button opens the copy on GitHub.
"""

GUIDE = "https://github.com/nickdbendickson/DWR_Plugins/blob/main/docs/USER_GUIDE.md"


def with_guide(cls, url=GUIDE):
    """A subclass of a tool class whose Help button opens `url`. The algorithm id is unchanged.

    createInstance is replaced so a tool that returns its own class by name (PMP, Hazard Lite)
    still comes back as this subclass. QGIS builds the dialog from that copy, and that is the
    copy whose Help button it shows.
    """
    if getattr(cls, "_nd_guide", False):
        return cls

    def helpUrl(self):
        return url

    def createInstance(self):
        return type(self)()

    sub = type(cls.__name__, (cls,), {"helpUrl": helpUrl, "createInstance": createInstance,
                                      "_nd_guide": True})
    sub.__module__ = cls.__module__
    return sub


def add_guided(provider, alg_or_cls, url=GUIDE):
    """provider.addAlgorithm, with the guide Help button. A class is constructed; an instance
    that was only just constructed is replaced by one of the guided subclass."""
    if isinstance(alg_or_cls, type):
        provider.addAlgorithm(with_guide(alg_or_cls, url)())
        return
    guided = with_guide(type(alg_or_cls), url)
    provider.addAlgorithm(guided())
