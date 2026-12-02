"""Fat tools: long labels move to help, optional values go under Advanced.

Required inputs, outputs, and the everyday names stay on the main list.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "qgis_mock"))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
ROOT = os.path.dirname(os.path.dirname(HERE))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from DamSafety_Core.damsuite.help_link import (  # noqa: E402
    face_parameters, shorten_label)
from DamSafety_Core.damsuite import help_link as hl  # noqa: E402


class P(object):
    def __init__(self, name, description, optional=False, dest=False):
        self.name = name
        self.description = description
        self.optional = optional
        self._dest = dest
        self._flags = 0
        self.help = ""

    def flags(self):
        return self._flags

    def setFlags(self, flags):
        self._flags = flags

    def isDestination(self):
        return self._dest


class Alg(object):
    def __init__(self, params):
        self._params = {p.name: p for p in params}


short, full = shorten_label("Breach formation time (min). How long the breach takes to open, YOUR value")
assert short.startswith("Breach formation time") and full
assert shorten_label("Dam layer") == ("Dam layer", "")

params = [P("DAMS", "Dams to flood, the tool 1 layer, required")]
params += [P("ENGINE", "Flood engine. Boann is the fresh-run default and this stays visible", optional=True)]
params += [P("OUT", "Result layer", dest=True)]
params += [P("YOUR_FT", "Crest freeboard above the toe (ft). YOUR value for this screen, left visible", optional=True)]
params += [P("NOTE_{}".format(i),
             "Rare switch {} (ft). A long explanation of a value you almost never change, left under Advanced".format(i),
             optional=True) for i in range(20)]
face_parameters(Alg(params))
by = {p.name: p for p in params}
assert by["DAMS"]._flags == 0
assert by["ENGINE"]._flags == 0 and by["ENGINE"].name in hl._EVERYDAY
assert by["OUT"]._flags == 0
assert by["YOUR_FT"]._flags == 0
assert by["NOTE_0"]._flags != 0
assert by["NOTE_0"].help.startswith("Rare switch")
assert len(by["NOTE_0"].description) < len(by["NOTE_0"].help)

# twenty parameters or fewer: leave them alone
small = [P("X{}".format(i), "A long label that would otherwise be shortened, with more words here", optional=True)
         for i in range(20)]
face_parameters(Alg(small))
assert small[0]._flags == 0 and small[0].help == ""
print("face parameters ok", len(params), "params")
