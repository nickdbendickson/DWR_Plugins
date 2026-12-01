"""Parse untrusted XML without the standard library's XXE / entity expansion.

QGIS does not ship defusedxml, and the plugins cannot assume it is installed. When it is
present, parse and fromstring use it. Otherwise they refuse a document that contains a
DOCTYPE or ENTITY declaration and then call the standard library parser. Building XML
(Element, SubElement, tostring, indent, write) always uses the standard library.

Results for ordinary documents (no DTD) are unchanged. Existing `except ET.ParseError`
handlers still catch a refused document: defusedxml's forbidden-entity errors are turned
into ParseError.

    from damsuite.safe_xml import ET
    root = ET.fromstring(text)
    tree = ET.parse(path)
"""
import io
import os
import re
import types

import xml.etree.ElementTree as _STDLIB_ET

ParseError = _STDLIB_ET.ParseError

_BAD = re.compile(br"<!DOCTYPE\b|<!ENTITY\b", re.IGNORECASE)


def _utf16_pattern():
    parts = []
    for order in ("utf-16-le", "utf-16-be"):
        parts.append("<!DOCTYPE".encode(order))
        parts.append("<!ENTITY".encode(order))
    return re.compile(b"|".join(re.escape(p) for p in parts), re.IGNORECASE)


_BAD16 = _utf16_pattern()


def _as_bytes(data):
    if isinstance(data, bytes):
        return data
    if isinstance(data, bytearray):
        return bytes(data)
    if isinstance(data, str):
        return data.encode("utf-8", "surrogatepass")
    return str(data).encode("utf-8", "surrogatepass")


def reject_dtd(data):
    """Raise ParseError when `data` (text or bytes) contains a DOCTYPE or ENTITY declaration."""
    blob = _as_bytes(data)
    if _BAD.search(blob) or _BAD16.search(blob):
        raise ParseError("XML with a DOCTYPE or ENTITY declaration is not allowed")


def _read_source(source):
    """Read a parse() source (path, path-like, or file object) into a BytesIO after the DTD check."""
    if hasattr(source, "read"):
        data = source.read()
        reject_dtd(data)
        return io.BytesIO(_as_bytes(data))
    with open(os.fspath(source), "rb") as f:
        data = f.read()
    reject_dtd(data)
    return io.BytesIO(data)


def _join_sequence(sequence):
    if not sequence:
        return b""
    if isinstance(sequence[0], (bytes, bytearray)):
        return b"".join(_as_bytes(p) for p in sequence)
    return "".join(p if isinstance(p, str) else p.decode("utf-8", "replace") for p in sequence)


def _stdlib_parse(source, parser=None):
    buf = _read_source(source)
    if parser is None:
        return _STDLIB_ET.parse(buf)
    return _STDLIB_ET.parse(buf, parser=parser)


def _stdlib_fromstring(text, parser=None):
    reject_dtd(text)
    if parser is None:
        return _STDLIB_ET.fromstring(text)
    return _STDLIB_ET.fromstring(text, parser=parser)


def _stdlib_fromstringlist(sequence, parser=None):
    return _stdlib_fromstring(_join_sequence(sequence), parser=parser)


def _wrap_defused(fn):
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            if "defusedxml" in (type(e).__module__ or ""):
                raise ParseError(str(e)) from e
            raise
    wrapped.__name__ = getattr(fn, "__name__", "wrapped")
    wrapped.__doc__ = getattr(fn, "__doc__", None)
    return wrapped


def _copy_stdlib(namespace, parse, fromstring, fromstringlist):
    for name in dir(_STDLIB_ET):
        if name.startswith("_"):
            continue
        setattr(namespace, name, getattr(_STDLIB_ET, name))
    namespace.parse = parse
    namespace.fromstring = fromstring
    namespace.XML = fromstring
    namespace.fromstringlist = fromstringlist
    namespace.ParseError = ParseError
    return namespace


USED_DEFUSEDXML = False
ET = types.ModuleType("damsuite.safe_xml.ET")

try:
    from defusedxml import ElementTree as _DEFUSED_ET
except ImportError:
    _copy_stdlib(ET, _stdlib_parse, _stdlib_fromstring, _stdlib_fromstringlist)
else:
    USED_DEFUSEDXML = True
    _copy_stdlib(
        ET,
        _wrap_defused(_DEFUSED_ET.parse),
        _wrap_defused(_DEFUSED_ET.fromstring),
        _wrap_defused(getattr(_DEFUSED_ET, "fromstringlist", _stdlib_fromstringlist)),
    )

# The stdlib fallback, so tests can cover it even when defusedxml is installed.
stdlib_ET = types.ModuleType("damsuite.safe_xml.stdlib_ET")
_copy_stdlib(stdlib_ET, _stdlib_parse, _stdlib_fromstring, _stdlib_fromstringlist)
