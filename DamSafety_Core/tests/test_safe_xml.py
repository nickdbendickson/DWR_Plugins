"""DamSafety Core 1.18.13: damsuite.safe_xml parses ordinary XML the same as the standard
library, and refuses a document with a DOCTYPE or ENTITY declaration (the fallback used when
QGIS has no defusedxml).

    python3 DamSafety_Core/tests/test_safe_xml.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from DamSafety_Core.damsuite import safe_xml
from DamSafety_Core.damsuite.safe_xml import ET, ParseError, stdlib_ET
import xml.etree.ElementTree as stdlib

SIMPLE = '<root id="1"><child>hello</child></root>'
VRT = (
    '<VRTDataset rasterXSize="10" rasterYSize="10">'
    '<VRTRasterBand dataType="Float32" band="1">'
    '<SimpleSource><SourceFilename relativeToVRT="1">a.tif</SourceFilename></SimpleSource>'
    '</VRTRasterBand></VRTDataset>'
)
DOCTYPE = '<?xml version="1.0"?><!DOCTYPE root [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><root>&xxe;</root>'
ENTITY = '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;">]><lolz>&lol2;</lolz>'
BAD_XML = "<root></unclosed>"

fails = []


def check(label, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + label + ("" if ok else " - " + str(detail)))
    if not ok:
        fails.append(label)


def _equal_tree(a, b):
    return stdlib.tostring(a, encoding="unicode") == stdlib.tostring(b, encoding="unicode")


def test_ordinary_xml_matches_stdlib():
    for parser, name in ((ET, "ET"), (stdlib_ET, "stdlib_ET")):
        got = parser.fromstring(SIMPLE)
        want = stdlib.fromstring(SIMPLE)
        check("{} fromstring matches stdlib".format(name), _equal_tree(got, want),
              stdlib.tostring(got, encoding="unicode"))
        got = parser.fromstring(VRT)
        check("{} VRT SourceFilename".format(name),
              got.find("VRTRasterBand/SimpleSource/SourceFilename").text == "a.tif")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "t.xml")
            with open(path, "w", encoding="utf-8") as f:
                f.write(SIMPLE)
            tree = parser.parse(path)
            check("{} parse(path) matches stdlib".format(name),
                  _equal_tree(tree.getroot(), want))
            with open(path, "rb") as f:
                tree = parser.parse(f)
            check("{} parse(file) matches stdlib".format(name),
                  _equal_tree(tree.getroot(), want))


def test_build_api():
    el = ET.Element("plugins")
    child = ET.SubElement(el, "pyqgis_plugin", {"name": "x", "version": "1"})
    child.text = "ok"
    xml = ET.tostring(el, encoding="unicode")
    check("Element/SubElement/tostring", "<pyqgis_plugin" in xml and "ok" in xml, xml)
    ET.indent(el)
    tree = ET.ElementTree(el)
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "out.xml")
        tree.write(path, encoding="utf-8", xml_declaration=True)
        check("ElementTree.write", os.path.isfile(path) and os.path.getsize(path) > 0)


def test_rejects_dtd():
    for parser, name in ((ET, "ET"), (stdlib_ET, "stdlib_ET")):
        for payload, kind in ((DOCTYPE, "DOCTYPE/XXE"), (ENTITY, "ENTITY/bomb")):
            try:
                parser.fromstring(payload)
            except ParseError:
                check("{} fromstring refuses {}".format(name, kind), True)
            else:
                check("{} fromstring refuses {}".format(name, kind), False, "no error")
            with tempfile.TemporaryDirectory() as d:
                path = os.path.join(d, "bad.xml")
                with open(path, "w", encoding="utf-8") as f:
                    f.write(payload)
                try:
                    parser.parse(path)
                except ParseError:
                    check("{} parse refuses {}".format(name, kind), True)
                else:
                    check("{} parse refuses {}".format(name, kind), False, "no error")


def test_malformed_still_parseerror():
    for parser, name in ((ET, "ET"), (stdlib_ET, "stdlib_ET")):
        try:
            parser.fromstring(BAD_XML)
        except ParseError:
            check("{} malformed XML is ParseError".format(name), True)
        else:
            check("{} malformed XML is ParseError".format(name), False, "no error")


def test_bytes_and_xml_alias():
    got = ET.fromstring(SIMPLE.encode("utf-8"))
    check("fromstring(bytes)", got.find("child").text == "hello")
    got = ET.XML(SIMPLE)
    check("XML alias", got.get("id") == "1")
    payload = DOCTYPE.encode("utf-16-le")
    try:
        stdlib_ET.fromstring(payload)
    except ParseError:
        check("stdlib_ET refuses UTF-16-LE DOCTYPE", True)
    else:
        check("stdlib_ET refuses UTF-16-LE DOCTYPE", False, "no error")


def test_import_fallback_hides_defusedxml():
    """Force the stdlib fallback even if this machine has defusedxml (QGIS usually does not)."""
    hidden = os.path.join(HERE, "_safe_xml_fallback_probe.py")
    body = """
import builtins
import sys
real = builtins.__import__

def hook(name, *a, **k):
    if name == "defusedxml" or name.startswith("defusedxml."):
        raise ImportError("hidden")
    return real(name, *a, **k)

builtins.__import__ = hook
sys.path.insert(0, %r)
from DamSafety_Core.damsuite.safe_xml import USED_DEFUSEDXML, ET, ParseError
assert USED_DEFUSEDXML is False, USED_DEFUSEDXML
root = ET.fromstring('<root id="1"><child>hello</child></root>')
assert root.find("child").text == "hello"
try:
    ET.fromstring('<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>')
except ParseError:
    pass
else:
    raise SystemExit("DOCTYPE was not refused")
print("fallback ok")
""" % ROOT
    try:
        with open(hidden, "w", encoding="utf-8") as f:
            f.write(body)
        r = subprocess.run([sys.executable, hidden], capture_output=True, text=True)
        check("subprocess fallback without defusedxml",
              r.returncode == 0 and "fallback ok" in r.stdout,
              "rc={} stdout={!r} stderr={!r}".format(r.returncode, r.stdout, r.stderr))
    finally:
        if os.path.isfile(hidden):
            os.remove(hidden)


def main():
    print("safe_xml.USED_DEFUSEDXML = {}".format(safe_xml.USED_DEFUSEDXML))
    test_ordinary_xml_matches_stdlib()
    test_build_api()
    test_rejects_dtd()
    test_malformed_still_parseerror()
    test_bytes_and_xml_alias()
    test_import_fallback_hides_defusedxml()
    if fails:
        print("test_safe_xml: {} failed".format(len(fails)))
        return 1
    print("test_safe_xml: all tests passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
