# -*- coding: utf-8 -*-
"""The suite settings grid - one table of every engineer-chosen value, HEC-RAS style.

One copy, in the DamSafety Core plugin (DamSafety_Core/ui/suite_settings.py); Hazard, Runner and
Screening carry a three-line shim onto it (Core 1.0.0). Each plugin's popup
shows it on its Settings tab: one sub-tab per family of parameters, rows = the parameters with
their Value, Unit and Starting value, a Find box, "show only YOUR values" (the engineer-chosen
thresholds), "show only changed", the description of the selected row, and Reset / Load / Save.
The values live in a damsuite.settings.Settings object that the plugin saves as the shared
`damsuite_settings.xlsx` (or .csv) - the file the tools read as their defaults.

Logic is damsuite.settings (pure Python, tested); this file holds only the widgets. Nothing here
has been shown in a real QGIS (Qt test doubles only).
"""
import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QCheckBox, QTabWidget,
    QTableWidget, QTableWidgetItem, QComboBox, QFileDialog, QMessageBox,
)

from ..damsuite import settings as DS
from ..damsuite import display_units as DU
from .tokens import TOKENS

COLUMNS = ("#", "Parameter", "Value", "Unit", "Starting value")
C_NUM, C_LABEL, C_VALUE, C_UNIT, C_DEFAULT = range(5)
FILE_FILTER = "Settings workbook (*.xlsx);;Settings table (*.csv)"
YOUR_MARK = "  [YOUR value]"
MAX_VALUE_WIDTH = 260          # px; the full choice shows when the drop-down opens


def _qt(name, member):
    """Qt.<name>.<member> (Qt6 / scoped) or Qt.<member> (Qt5 legacy); None when neither exists."""
    for get in (lambda: getattr(getattr(Qt, name), member), lambda: getattr(Qt, member)):
        try:
            return get()
        except AttributeError:
            continue
    return None


def _flags(*names):
    out = None
    for n in names:
        f = _qt("ItemFlag", n)
        if f is None:
            continue
        out = f if out is None else (out | f)
    return out


USER_ROLE = _qt("ItemDataRole", "UserRole")
CHECKED, UNCHECKED = _qt("CheckState", "Checked"), _qt("CheckState", "Unchecked")
FLAGS_FIXED = _flags("ItemIsSelectable", "ItemIsEnabled")
FLAGS_EDIT = _flags("ItemIsSelectable", "ItemIsEnabled", "ItemIsEditable")
FLAGS_CHECK = _flags("ItemIsSelectable", "ItemIsEnabled", "ItemIsUserCheckable")


def tab_title(text):
    """A tab title as Qt must be given it: a lone '&' marks a keyboard shortcut and is drawn as
    an underline ("Review & QA" showed as "Review _QA"), so it is doubled."""
    return str(text).replace("&&", "&").replace("&", "&&")


def fit_label_column(table):
    """The Parameter column takes the width the other columns leave (its long labels elide, the
    full text is in the tooltip), so Value, Unit and Starting value are always in view; sized to
    its contents, one long label pushed them off the right edge."""
    header = table.horizontalHeader()
    for c in (C_VALUE, C_UNIT, C_DEFAULT):          # a long drop-down list stays a sane width
        if table.columnWidth(c) > MAX_VALUE_WIDTH:
            table.setColumnWidth(c, MAX_VALUE_WIDTH)
    mode = getattr(getattr(header, "ResizeMode", header), "Stretch", None)
    if mode is None:
        return
    header.setSectionResizeMode(C_LABEL, mode)
    elide = _qt("TextElideMode", "ElideRight")
    if elide is not None:
        table.setTextElideMode(elide)


def _set_flags(item, flags):
    if flags is not None:
        try:
            item.setFlags(flags)
        except Exception:                                        # noqa
            pass


def _bold(item, on):
    try:
        f = QFont()
        f.setBold(bool(on))
        item.setFont(f)
    except Exception:                                            # noqa
        pass


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float):
        return "{:g}".format(v)
    return str(v)


def _conv(s):
    """True when setting `s` is a number in a unit the display system converts (Core 1.1.0)."""
    return s is not None and s.kind == "number" and DU.factor(s.unit) != 1.0


def _show(v, s):
    """A stored value as the grid shows it (SI: converted; the file keeps the stored unit)."""
    if not _conv(s) or v is None or isinstance(v, bool):
        return v
    try:
        return float("{:.6g}".format(DU.to_display(float(v), s.unit)))
    except (TypeError, ValueError):
        return v


def _back(raw, s):
    """Typed grid text back to the stored unit (non-numbers pass through for coerce to refuse)."""
    if not _conv(s) or raw is None or isinstance(raw, bool):
        return raw
    try:
        return DU.from_display(float(str(raw).strip().replace(",", "")), s.unit)
    except (TypeError, ValueError):
        return raw


def units_note():
    if DU.system() == DU.SI:
        return ("Shown in SI (m, ha, m\u00b3, m\u00b3/s); the settings file and the tools keep feet, "
                "acres, acre-feet and cfs. Cell sizes are in metres either way.")
    return ("Cell sizes stay in metres (the DEM's unit); every other distance is in feet, areas in "
            "acres, volumes in acre-feet.")


def file_label_text(path, n_changed):
    """The settings-window line. No file yet says so, instead of a blank name."""
    if path:
        return "{} ({} changed)".format(os.path.basename(path), n_changed)
    return ("No settings file yet. The tools use their built-in starting values. "
            "New writes a file you can edit. ({} changed)".format(n_changed))


def _narrow_enum_combo(combo, chars=28):
    """Core 1.17.10: an enum cell sized to its longest option (one reads 1,579 px) made the whole settings window
    1,400 px wide. It is sized to `chars` characters; the open list and the tooltip show the whole option."""
    try:
        combo.setSizeAdjustPolicy(getattr(QComboBox, "SizeAdjustPolicy", QComboBox).AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(chars)
        # Qt 5 still reports the longest item as the minimum size hint; an explicit minimum is what the layout uses
        combo.setMinimumWidth(combo.sizeHint().width())
        combo.setToolTip(combo.currentText())
        combo.currentTextChanged.connect(lambda t, _c=combo: _c.setToolTip(t))
    except Exception:                                            # noqa - a test double has no such combo
        pass


class SettingsGrid(QWidget):
    """The grid. `catalog` = [damsuite.settings.Setting] of this plugin's tools (in tab order),
    `settings` = the damsuite.settings.Settings object edited in place. `on_change(settings)` is
    called after every edit or reset; `on_file(path)` after a load / save. A load does not call
    on_change: the windows save the file on it, and a load has nothing to save."""

    def __init__(self, plugin, catalog, settings=None, parent=None, on_change=None, on_file=None,
                 versions=None, tab_order=None, extra_tabs=()):
        super().__init__(parent)
        self.extra_tabs = list(extra_tabs or [])          # [(title, widget)] shown before the grid's tabs
        self.plugin = plugin
        self.catalog = list(catalog or [])
        self.settings = settings if settings is not None else DS.Settings()
        self.on_change, self.on_file = on_change, on_file
        self.loading = False                     # True while on_file is called for a load
        self.versions = dict(versions or {})
        self.by_id = DS.index_catalog(self.catalog)
        self.groups = []
        for s in self.catalog:
            if s.group not in self.groups:
                self.groups.append(s.group)
        if tab_order:
            self.groups.sort(key=lambda g: (tab_order.index(g) if g in tab_order else 99))
        self.tables = {}                  # group -> QTableWidget
        self.items = {}                   # setting id -> (table, row)
        self.combos = {}                  # setting id -> QComboBox (enums)
        self._filling = False
        self._build()
        self.fill()

    # ------------------------------------------------------------------ build --
    def _build(self):
        lay = QVBoxLayout()
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Find:"))
        self.find_edit = QLineEdit()
        self.find_edit.setToolTip("Part of a parameter name or of its help text; empty = all rows.")
        self.find_edit.textChanged.connect(lambda _t: self.apply_filter())
        bar.addWidget(self.find_edit)
        self.only_your = QCheckBox("show only YOUR values")
        self.only_your.setToolTip("The thresholds the engineer chooses - the suite has no standard for them.")
        # simplification change 2: open on the engineer's own values, not every parameter
        self.only_your.setChecked(True)
        self.only_your.toggled.connect(lambda _c: self.apply_filter())
        self.only_changed = QCheckBox("show only changed")
        self.only_changed.toggled.connect(lambda _c: self.apply_filter())
        bar.addWidget(self.only_your)
        bar.addWidget(self.only_changed)
        bar.addStretch(1)
        self.file_label = QLabel("")
        self.file_label.setWordWrap(True)      # Core 1.17.10: "No settings file yet ..." was 832 px on one line
        bar.addWidget(self.file_label, 2)
        lay.addLayout(bar)
        self.tabs = QTabWidget()
        for title, widget in self.extra_tabs:
            self.tabs.addTab(widget, tab_title(title))
        for g in self.groups:
            t = QTableWidget()
            t.setColumnCount(len(COLUMNS))
            try:
                t.setHorizontalHeaderLabels(list(COLUMNS))
                t.verticalHeader().setVisible(False)
                t.setAlternatingRowColors(True)
            except Exception:                                    # noqa
                pass
            t.itemChanged.connect(self._item_changed)
            t.currentCellChanged.connect(lambda r, c, pr, pc, tbl=t: self._show_help(tbl, r))
            t.cellClicked.connect(lambda r, c, tbl=t: self._show_help(tbl, r))
            self.tables[g] = t
            self.tabs.addTab(t, tab_title(g))
        lay.addWidget(self.tabs, 1)
        # the legend explains the table's notation; the units line under it is a quieter footnote
        legend = QLabel("bold = changed from the starting value.  [YOUR value] = an engineer-chosen threshold, "
                        "not a standard.")
        legend.setWordWrap(True)
        lay.addWidget(legend)
        units = QLabel(units_note())
        units.setWordWrap(True)
        units.setStyleSheet("color: {};".format(TOKENS["muted"]))
        lay.addWidget(units)
        self.legend_label, self.units_label = legend, units
        self.help_label = QLabel("")
        self.help_label.setWordWrap(True)
        self.help_label.setVisible(False)
        lay.addWidget(self.help_label)
        # a rejected value is reported here (no message box per entry)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        try:
            self.status_label.setStyleSheet("color: {};".format(TOKENS["error"]))
        except Exception:                                        # noqa
            pass
        self.status_label.setVisible(False)
        lay.addWidget(self.status_label)
        row = QHBoxLayout()
        self.reset_tab_btn = QPushButton("Reset this tab")
        self.reset_tab_btn.clicked.connect(lambda _c=False: self.reset_tab())
        self.reset_all_btn = QPushButton("Reset all")
        self.reset_all_btn.clicked.connect(lambda _c=False: self.reset_all())
        self.load_btn = QPushButton("Load\u2026")
        self.load_btn.clicked.connect(lambda _c=False: self.load())
        self.save_btn = QPushButton("Save")
        self.save_btn.clicked.connect(lambda _c=False: self.save())
        self.save_as_btn = QPushButton("Save as\u2026")
        self.save_as_btn.clicked.connect(lambda _c=False: self.save_as())
        for b in (self.reset_tab_btn, self.reset_all_btn, self.load_btn, self.save_btn, self.save_as_btn):
            row.addWidget(b)
        row.addStretch(1)
        # Core 1.2.0: the suite-wide starting values every plugin shares (one file, one window)
        self.shared_btn = QPushButton("Shared defaults\u2026")
        self.shared_btn.setToolTip("Starting pool, failure mode, breach equation, Manning's n and "
                                   "the PMF volume rule: one file every DamSafety tool and Crest "
                                   "start from.")
        self.shared_btn.clicked.connect(lambda _c=False: self.open_shared_defaults())
        row.addWidget(self.shared_btn)
        lay.addLayout(row)
        self.setLayout(lay)

    def open_shared_defaults(self):
        """The Shared defaults window (ui/shared_defaults_dialog.py)."""
        from . import shared_defaults_dialog
        if shared_defaults_dialog.show(self):
            self._status("Shared defaults saved: reopen a tool to start from the new values.")

    # ------------------------------------------------------------------- fill --
    def fill(self):
        """(Re)build every table from the catalog and the current values."""
        self._filling = True
        try:
            self.items, self.combos = {}, {}
            for g, t in self.tables.items():
                rows = [s for s in self.catalog if s.group == g]
                t.blockSignals(True)
                t.setRowCount(len(rows))
                for i, s in enumerate(rows):
                    stored = self.settings.values.get(s.id)
                    typed, _problem = DS.coerce(stored, s)
                    changed = typed is not None and not DS._same(typed, s.default, s)
                    num = QTableWidgetItem(str(i + 1))
                    _set_flags(num, FLAGS_FIXED)
                    # 11/03/2026 (QGIS Dev): one parameter in several tools read as duplicate rows -
                    # each such row says which tool it belongs to
                    same = [o for o in rows if o.label == s.label]
                    text = s.label
                    if len(same) > 1:
                        text = "{} \u2014 {}".format(s.label, s.tool_title or s.tool)
                    label = QTableWidgetItem(text + (YOUR_MARK if s.your else ""))
                    label.setToolTip("{}\n{} - {} ({})".format(s.label, s.tool_title or s.tool, s.key,
                                                             s.help or "").strip())
                    _set_flags(label, FLAGS_FIXED)
                    unit = QTableWidgetItem(DU.display_unit(s.unit) if _conv(s) else s.unit)
                    _set_flags(unit, FLAGS_FIXED)
                    default = QTableWidgetItem(_fmt(_show(DS.display_value(s.default, s), s)))
                    _set_flags(default, FLAGS_FIXED)
                    t.setItem(i, C_NUM, num)
                    t.setItem(i, C_LABEL, label)
                    t.setItem(i, C_UNIT, unit)
                    t.setItem(i, C_DEFAULT, default)
                    value = QTableWidgetItem("")
                    value.setData(USER_ROLE if USER_ROLE is not None else 256, "|".join(s.id))
                    shown = s.default if typed is None else typed
                    if s.kind == "enum":
                        combo = QComboBox()
                        for j, opt in enumerate(s.options):
                            combo.addItem(str(opt), j)
                        idx = DS.enum_index(shown, s.options)
                        if idx is not None and 0 <= idx < max(len(s.options), 1):
                            combo.setCurrentIndex(idx)
                        combo.currentIndexChanged.connect(lambda j, sid=s.id: self._combo_changed(sid, j))
                        _narrow_enum_combo(combo)
                        _set_flags(value, FLAGS_FIXED)
                        t.setItem(i, C_VALUE, value)
                        t.setCellWidget(i, C_VALUE, combo)
                        self.combos[s.id] = combo
                    elif s.kind == "bool":
                        _set_flags(value, FLAGS_CHECK)
                        value.setText("TRUE" if shown else "FALSE")
                        if CHECKED is not None:
                            value.setCheckState(CHECKED if shown else UNCHECKED)
                        t.setItem(i, C_VALUE, value)
                    else:
                        _set_flags(value, FLAGS_EDIT)
                        value.setText(_fmt(_show(shown, s)))
                        t.setItem(i, C_VALUE, value)
                    _bold(value, changed)
                    _bold(label, changed)
                    self.items[s.id] = (t, i)
                t.blockSignals(False)
                try:
                    t.resizeColumnsToContents()
                    fit_label_column(t)
                except Exception:                                # noqa
                    pass
        finally:
            self._filling = False
        self.apply_filter()
        self._update_file_label()

    def _update_file_label(self):
        n = len(self.settings.changed(self.catalog))
        path = self.settings.path or ""
        self.file_label.setText(file_label_text(path, n))

    # ------------------------------------------------------------------ edits --
    def _setting_of(self, item):
        sid = item.data(USER_ROLE if USER_ROLE is not None else 256)
        if not sid:
            return None
        return self.by_id.get(tuple(str(sid).split("|")))

    def _item_changed(self, item):
        if self._filling:
            return
        s = self._setting_of(item)
        if s is None or s.kind == "enum":
            return
        if s.kind == "bool":
            st = item.checkState()
            if st is None:
                raw = item.text()
            else:
                raw = (st == CHECKED)
        else:
            raw = _back(item.text(), s)           # SI: typed in m ... -> stored ft ...
        self.set_value(s.id, raw, from_widget=True)

    def _combo_changed(self, sid, index):
        if self._filling:
            return
        self.set_value(sid, index, from_widget=True)

    def _status(self, text):
        lbl = getattr(self, "status_label", None)
        if lbl is not None:
            lbl.setText(text or "")
            lbl.setVisible(bool(text))        # an empty line leaves no gap under the legend

    def set_value(self, sid, raw, from_widget=False):
        """Store a value (text as typed, an enum index, or a bool); empty = back to the default.
        Returns the problem text ('' when accepted)."""
        s = self.by_id.get(tuple(sid))
        if s is None:
            return "unknown setting"
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            self.settings.set(*s.id, value=None)
            problem = ""
        else:
            typed, problem = DS.coerce(raw, s)
            if problem:
                if from_widget:
                    self._status("Not accepted - {}: {} (the previous value is kept)".format(
                        s.label, problem))
                self._refresh_row(s)
                return problem
            if s.kind == "enum":
                self.settings.set(*s.id, value=str(s.options[typed]) if s.options else typed)
            else:
                self.settings.set(*s.id, value=typed)
        self._refresh_row(s)
        if from_widget:
            self._status("")
        self._update_file_label()
        if self.on_change:
            self.on_change(self.settings)
        return problem

    def value(self, sid):
        """The typed value in effect for a setting (stored, else its default)."""
        s = self.by_id.get(tuple(sid))
        if s is None:
            return None
        v, _p = DS.coerce(self.settings.values.get(s.id), s)
        return s.default if v is None else v

    def _refresh_row(self, s):
        t, i = self.items.get(s.id, (None, None))
        if t is None:
            return
        typed, _p = DS.coerce(self.settings.values.get(s.id), s)
        shown = s.default if typed is None else typed
        changed = typed is not None and not DS._same(typed, s.default, s)
        self._filling = True
        try:
            t.blockSignals(True)
            item = t.item(i, C_VALUE)
            if s.kind == "enum":
                combo = self.combos.get(s.id)
                idx = DS.enum_index(shown, s.options)
                if combo is not None and idx is not None:
                    combo.setCurrentIndex(idx)
            elif s.kind == "bool":
                if item is not None:
                    item.setText("TRUE" if shown else "FALSE")
                    if CHECKED is not None:
                        item.setCheckState(CHECKED if shown else UNCHECKED)
            elif item is not None:
                item.setText(_fmt(_show(shown, s)))
            if item is not None:
                _bold(item, changed)
            lab = t.item(i, C_LABEL)
            if lab is not None:
                _bold(lab, changed)
            t.blockSignals(False)
        finally:
            self._filling = False

    # ------------------------------------------------------------------ filter --
    def apply_filter(self):
        text = (self.find_edit.text() or "").strip().lower()
        your, changed_only = self.only_your.isChecked(), self.only_changed.isChecked()
        changed = {s.id for s, _v in self.settings.changed(self.catalog)}
        for s in self.catalog:
            t, i = self.items.get(s.id, (None, None))
            if t is None:
                continue
            hide = False
            if text and text not in (s.label + " " + (s.help or "") + " " + s.key + " " + (s.tool_title or "")).lower():
                hide = True
            if your and not s.your:
                hide = True
            if changed_only and s.id not in changed:
                hide = True
            try:
                t.setRowHidden(i, hide)
            except Exception:                                    # noqa
                pass
            try:                 # a combo of a hidden row is not hidden with it before the
                w = t.cellWidget(i, C_VALUE)      # table is first shown: it drew over row 1
                if w is not None:
                    w.setVisible(not hide)
            except Exception:                                    # noqa
                pass

    def visible_ids(self):
        """[setting id] of the rows the filter shows (for tests)."""
        out = []
        for s in self.catalog:
            t, i = self.items.get(s.id, (None, None))
            if t is not None and not t.isRowHidden(i):
                out.append(s.id)
        return out

    # -------------------------------------------------------------------- help --
    def _show_help(self, table, row):
        for s in self.catalog:
            t, i = self.items.get(s.id, (None, None))
            if t is table and i == row:
                self.help_label.setText("Row {} - {} - {}: {}{}".format(
                    i + 1, s.tool_title or s.tool, s.key, s.help or s.label,
                    "" if not s.your else "  YOUR value: the starting value is a working guess, not a standard."))
                self.help_label.setVisible(True)
                return
        self.help_label.setText("")
        self.help_label.setVisible(False)

    # ------------------------------------------------------------------- reset --
    def current_group(self):
        try:
            i = self.tabs.currentIndex()
        except Exception:                                        # noqa
            i = 0
        if not isinstance(i, int):
            i = 0
        i -= len(self.extra_tabs)
        if i < 0 or i >= len(self.groups):
            i = 0
        return self.groups[i] if self.groups else None

    def reset_tab(self, group=None):
        group = group or self.current_group()
        for s in self.catalog:
            if s.group == group:
                self.settings.set(*s.id, value=None)
        self.fill()
        if self.on_change:
            self.on_change(self.settings)

    def reset_all(self):
        for s in self.catalog:
            self.settings.set(*s.id, value=None)
        self.fill()
        if self.on_change:
            self.on_change(self.settings)

    # ------------------------------------------------------------- load / save --
    def load(self, path=None, quiet=False):
        if path is None:
            start = os.path.dirname(self.settings.path) if self.settings.path else ""
            path, _f = QFileDialog.getOpenFileName(self, "Settings file", start, FILE_FILTER)
        if not path:
            return False
        try:
            loaded = DS.Settings.load(path)
        except DS.SettingsError as e:
            QMessageBox.warning(self, "Settings", str(e))
            return False
        # keep the other plugins' rows that this grid does not show
        self.settings.values = loaded.values
        self.settings.meta = loaded.meta
        self.settings.path = path
        self.settings._base = loaded._base       # the next save merges against this file, not the last one
        unknown = self.settings.unknown(self.catalog, self.plugin)
        bad = []
        for s in self.catalog:
            v, problem = DS.coerce(self.settings.values.get(s.id), s)
            if problem:
                bad.append("{}: {}".format(s.label, problem))
        self.fill()
        if (unknown or bad) and not quiet:
            QMessageBox.information(self, "Settings", "Loaded {}.\n{}{}".format(
                path, ("{} row(s) this version does not know (kept as they are): {}\n".format(
                    len(unknown), ", ".join("{}/{}".format(t, k) for _p, t, k in unknown[:8]))) if unknown else "",
                ("Values not usable (the starting value is used): " + "; ".join(bad[:8])) if bad else ""))
        # 1.30.3: not on_change - it is the windows' autosave, and their file box still names the file that was
        # open, so that file got this one's values. `loading` tells on_file a load from a save: the same file
        # read again may hold other values
        if self.on_file:
            self.loading = True
            try:
                self.on_file(path)
            finally:
                self.loading = False
        return True

    def save(self, path=None, name=None, replace=False):
        path = path or self.settings.path
        if not path:
            return self.save_as()
        try:
            self.settings.save(path, catalog=self.catalog, name=name, versions=self.versions or None,
                               replace=replace)
        except DS.SettingsError as e:
            QMessageBox.warning(self, "Settings", str(e))
            return ""
        self._update_file_label()
        if self.on_file:
            self.on_file(path)
        return path

    def save_as(self, path=None):
        if path is None:
            start = self.settings.path or DS.DEFAULT_NAME
            path, _f = QFileDialog.getSaveFileName(self, "Save the settings as", start, FILE_FILTER)
        if not path:
            return ""
        if not os.path.splitext(path)[1]:
            path += ".xlsx"
        return self.save(path, replace=True)          # the engineer chose to replace that file
