"""The suite settings file as the defaults of the Screening tools (0.13): the shared adapter
(suite_settings_tools.py, the same in the three plugins) with this plugin's key, settings tabs
(core/settings_groups.FAMILIES) and toolbox groups (Screening steps / Advanced)."""
from ..core import settings_groups as SG
from .. import suite_settings_tools as T

PLUGIN = SG.PLUGIN

# the shared functions, unchanged
definitions = T.definitions
param_defs = T.param_defs
tool_name = T.tool_name
set_default = T.set_default
original = T.original
fresh = T.fresh


def catalog_of(alg, tool=None, plugin=PLUGIN):
    return T.catalog_of(alg, plugin, SG.family, tool)


def apply_file_defaults(alg, tool=None, settings=None):
    return T.apply_file_defaults(alg, PLUGIN, SG.family, tool, settings)


def settings_aware(cls, step=None, hidden=False):
    """A Screening tool class that takes its defaults from the settings file and sits in the
    'Screening steps' or 'Advanced' toolbox group; `hidden` takes it out of the toolbox list
    (FlagHideFromToolbox; still runnable from the window, models and qgis_process).

    0.71.0: the toolbox sorts names as text, so '10' came before '2'. A step-id prefix
    (07, 07b, 08) makes that text sort match step order. The algorithm id is unchanged."""
    wrapped = T.settings_aware(cls, PLUGIN, SG.family, SG.group_for(step) if step else None, step,
                               hidden=hidden)
    if not step:
        return wrapped
    from ..core import workflow as wf
    try:
        wf.RUN_ORDER.index(step)
    except ValueError:
        return wrapped
    # The prefix is the step id (07, 07b, 08), not the position in the list. "07 " sorts before
    # "07b " (a space before a letter) and "07b " sorts before "08 ".
    text = str(step)
    prefix = "{:02d}b ".format(int(text[:-1])) if text.endswith("b") else "{:02d} ".format(int(text))

    def displayName(self):
        base = cls.displayName(self)
        return base if str(base).startswith(prefix) else prefix + base

    return type(cls.__name__, (wrapped,), {"displayName": displayName})


def full_catalog(classes, plugin=PLUGIN):
    return T.full_catalog(classes, plugin, SG.family, SG.TAB_ORDER, SG.NOT_IN_GRID)
