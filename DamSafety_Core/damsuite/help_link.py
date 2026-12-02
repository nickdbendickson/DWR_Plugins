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


def _description(param):
    desc = getattr(param, "description", "")
    if callable(desc):
        try:
            desc = desc()
        except Exception:
            return ""
    return str(desc or "")


def _set_description(param, text):
    setter = getattr(param, "setDescription", None)
    if callable(setter):
        try:
            setter(text)
            return
        except Exception:
            pass
    try:
        param.description = text
    except Exception:
        pass


def _set_help(param, text):
    setter = getattr(param, "setHelp", None)
    if not callable(setter):
        return
    try:
        setter(text)
    except Exception:
        pass


def shorten_label(text):
    """(short label, full text for the tooltip). The full text is empty when the label stays."""
    import re
    text = " ".join(str(text or "").split())
    if len(text) <= 32:
        return text, ""
    idx = text.find(" (")
    if idx >= 4:
        end = text.find(")", idx)
        inside = text[idx + 2:end] if end != -1 else text[idx + 2:]
        unit = re.match(r"(?i)(m|ft|h|hrs?|s|cfs|cms|min|minutes|ac-ft|acres|%|mi)\b", inside or "")
        if unit and end != -1 and len(text[end + 1:].strip()) >= 8:
            short = text[:end + 1].strip(" ,;")
            if short and short != text:
                return short, text
        if not unit:
            short = text[:idx].strip(" ,;")
            if len(short) >= 4 and short != text:
                return short, text
    cut = text.find(", ")
    if 8 <= cut <= 64:
        return text[:cut].strip(), text
    if len(text) > 90:
        return text[:87].rstrip() + "\u2026", text
    return text, ""


def _optional(param):
    if getattr(param, "optional", False):
        return True
    try:
        from qgis.core import QgsProcessingParameterDefinition as Defn
        flag = getattr(getattr(Defn, "Flag", Defn), "FlagOptional", None)
        if flag is None:
            flag = Defn.FlagOptional
        return bool(param.flags() & flag)
    except Exception:
        return False


def _destination(param):
    if callable(getattr(param, "isDestination", None)):
        try:
            if param.isDestination():
                return True
        except Exception:
            pass
    name = type(param).__name__
    return name.endswith("Destination") or name.endswith("Sink")


def _mark_advanced(param):
    try:
        from qgis.core import QgsProcessingParameterDefinition as Defn
        flag = getattr(getattr(Defn, "Flag", Defn), "FlagAdvanced", None)
        if flag is None:
            flag = Defn.FlagAdvanced
        param.setFlags(param.flags() | flag)
    except Exception:
        pass


def _definitions(alg):
    fn = getattr(alg, "parameterDefinitions", None)
    if callable(fn):
        try:
            found = list(fn())
            if found:
                return found
        except Exception:
            pass
    return list(getattr(alg, "_params", {}).values())


def face_parameters(alg):
    """Short labels, with the long text on the parameter's help, and optional values under
    Advanced. Only a tool with more than 20 parameters. Required values stay on the main list.
    A failure here must not stop the tool from opening."""
    try:
        defs = _definitions(alg)
    except Exception:
        return
    if len(defs) <= 20:
        return
    for param in defs:
        if _destination(param):
            continue
        short, full = shorten_label(_description(param))
        if full:
            _set_description(param, short)
            _set_help(param, full)
        if _optional(param):
            _mark_advanced(param)


def _faced(cls):
    """A subclass whose initAlgorithm then shortens the fat tools. createInstance is unchanged
    until with_guide replaces it, and that subclass inherits this initAlgorithm."""
    if getattr(cls, "_nd_face", False):
        return cls
    orig = cls.initAlgorithm

    def initAlgorithm(self, config=None):
        orig(self, config)
        face_parameters(self)

    sub = type(cls.__name__, (cls,), {"initAlgorithm": initAlgorithm, "_nd_face": True})
    sub.__module__ = cls.__module__
    return sub


def add_guided(provider, alg_or_cls, url=GUIDE):
    """provider.addAlgorithm, with the guide Help button. A class is constructed; an instance
    that was only just constructed is replaced by one of the guided subclass."""
    if isinstance(alg_or_cls, type):
        provider.addAlgorithm(with_guide(_faced(alg_or_cls), url)())
        return
    guided = with_guide(_faced(type(alg_or_cls)), url)
    provider.addAlgorithm(guided())
