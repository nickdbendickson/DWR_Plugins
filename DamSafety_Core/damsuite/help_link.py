"""The Help button on a Processing tool opens the suite user guide.

The guide is docs/USER_GUIDE.md in this repository. A QGIS install does not ship that
file beside the plugin, so the button opens the copy on GitHub.

A tool with more than 20 parameters also gets short labels (the detail moves to the
parameter help) and Advanced on optional inputs that are not an everyday name, an
output, or a label that says the value is yours. Failure here must not stop the tool.
"""

GUIDE = "https://github.com/nickdbendickson/DWR_Plugins/blob/main/docs/USER_GUIDE.md"

# Optional inputs that stay on the main list. Required inputs and outputs stay too.
_EVERYDAY = {
    "DAMS", "DAM", "DAM_ID", "WORK", "OUT", "OUTPUT", "DEM", "LOCAL",
    "ENGINE", "FLOOD_ENGINE", "SCENARIO", "SCEN", "HYDRO", "INFLOW", "CELL",
    "DAML", "DAMLINES", "STREAMS", "ROADS", "STRUCTURES", "WB", "WATERBODIES",
}
_YOURS = ("your value", "your choice", "your assumption", "you choose")
_UNITS = {
    "ft", "m", "mi", "km", "cfs", "cms", "h", "hr", "hrs", "min", "s", "sec",
    "ac-ft", "acft", "acre-ft", "ft/s", "m/s", "gb", "deg", "in", "in/hr",
}


def _call(value):
    if callable(value):
        try:
            return value()
        except Exception:
            return ""
    return value


def _text(param, attr):
    value = _call(getattr(param, attr, ""))
    return "" if value is None else str(value)


def _name(param):
    return _text(param, "name")


def _description(param):
    return _text(param, "description")


def _existing_help(param):
    for attr in ("help", "helpString"):
        value = _call(getattr(param, attr, None))
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _is_optional(param):
    if getattr(param, "optional", False) is True:
        return True
    try:
        flags = param.flags()
    except Exception:
        return False
    try:
        from qgis.core import Qgis
        return bool(flags & Qgis.ProcessingParameterFlag.Optional)
    except Exception:
        return bool(flags & 8)


def _is_destination(param):
    try:
        if param.isDestination():
            return True
    except Exception:
        pass
    name = type(param).__name__
    return "Destination" in name or name.endswith("Sink") or name.startswith("QgsProcessingOutput")


def _advanced_flag():
    try:
        from qgis.core import Qgis
        return Qgis.ProcessingParameterFlag.Advanced
    except Exception:
        pass
    try:
        from qgis.core import QgsProcessingParameterDefinition as Defn
        flag = getattr(Defn, "FlagAdvanced", None)
        if flag is None and hasattr(Defn, "Flag"):
            flag = getattr(Defn.Flag, "FlagAdvanced", None)
        if flag is not None:
            return flag
    except Exception:
        pass
    return 2


def shorten_label(text):
    """(short label, full text). The full text is empty when the label stays whole.

    Labels stay at 48 characters or under. A long label is cut at a unit parenthesis,
    a sentence, or a comma. Past 90 characters with no cut, the label ends in an ellipsis.
    """
    text = "" if text is None else str(text)
    if len(text) <= 48:
        return text, ""
    cut = None
    for sep in (" (", ". ", ", "):
        i = text.find(sep)
        if 8 <= i <= 48:
            cut = i
            break
    if cut is None:
        return text[:45].rstrip() + "...", text
    short = text[:cut].rstrip()
    if text[cut:cut + 2] == " (":
        end = text.find(")", cut)
        if end != -1:
            inside = text[cut + 2:end].strip().lower().rstrip(".")
            if inside in _UNITS and end + 1 <= 48:
                short = text[:end + 1]
    if len(short) > 48:
        short = short[:45].rstrip() + "..."
    if not short or short == text:
        return text, ""
    return short, text


def _set_description(param, text):
    setter = getattr(param, "setDescription", None)
    if callable(setter):
        try:
            setter(text)
            return
        except Exception:
            pass
    current = getattr(param, "description", None)
    if not callable(current):
        try:
            param.description = text
        except Exception:
            pass


def _set_help(param, text):
    setter = getattr(param, "setHelp", None)
    if callable(setter):
        try:
            setter(text)
            return
        except Exception:
            pass
        try:
            from qgis.core import QgsProcessingParameterDefinition as Defn
            help_obj = Defn.Help()
            if hasattr(help_obj, "text"):
                help_obj.text = text
            setter(help_obj)
            return
        except Exception:
            pass
    current = getattr(param, "help", None)
    if not callable(current):
        try:
            param.help = text
        except Exception:
            pass


def _mark_advanced(param):
    try:
        param.setFlags(param.flags() | _advanced_flag())
    except Exception:
        pass


def _definitions(alg):
    listed = getattr(alg, "parameterDefinitions", None)
    if callable(listed):
        try:
            defs = list(listed())
            if defs:
                return defs
        except Exception:
            pass
    params = getattr(alg, "_params", None)
    if isinstance(params, dict):
        return list(params.values())
    return []


def face_parameters(alg):
    """Short labels, and Advanced for rarely used optional inputs. Tools with 20 or fewer stay as written.

    Required inputs, outputs, the everyday names, and a label that says the value is yours
    stay on the main list. A failure leaves the tool usable.
    """
    try:
        defs = _definitions(alg)
        if len(defs) <= 20:
            return alg
        for param in defs:
            full = _description(param)
            short, moved = shorten_label(full)
            if moved and short != full:
                if not _existing_help(param):
                    _set_help(param, full)
                _set_description(param, short)
            if _is_destination(param) or not _is_optional(param):
                continue
            if _name(param).upper() in _EVERYDAY:
                continue
            low = full.lower()
            if any(s in low for s in _YOURS):
                continue
            _mark_advanced(param)
    except Exception:
        pass
    return alg


def _faced(cls):
    """Subclass whose initAlgorithm then folds a fat parameter list. The id is unchanged."""
    if getattr(cls, "_nd_faced", False):
        return cls
    orig = cls.initAlgorithm

    def initAlgorithm(self, config=None):
        try:
            orig(self, config)
        except TypeError:
            orig(self)
        try:
            face_parameters(self)
        except Exception:
            pass

    sub = type(cls.__name__, (cls,), {"initAlgorithm": initAlgorithm, "_nd_faced": True})
    sub.__module__ = getattr(cls, "__module__", None)
    return sub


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
    """provider.addAlgorithm, with the guide Help button and the fat-tool fold.

    A class is constructed; an instance that was only just constructed is replaced by one of
    the guided subclass. Tests that call initAlgorithm on the raw class do not see the fold.
    """
    cls = alg_or_cls if isinstance(alg_or_cls, type) else type(alg_or_cls)
    provider.addAlgorithm(with_guide(_faced(cls), url)())
