"""QGIS side of ND Data Updater: menu, toolbar, background task, layer handling."""

import glob
import os
import time

from qgis.core import (
    QgsApplication, QgsFeedback, QgsMessageLog, QgsProject,
    QgsProviderRegistry, QgsTask, QgsVectorLayer,
)
from qgis.PyQt.QtCore import QTimer, QUrl
from qgis.PyQt.QtGui import QDesktopServices, QIcon

from . import core
from .http_qgis import QgisHttp, gdal_merger
from .qtcompat import MSG_INFO, MSG_WARNING, TASK_CAN_CANCEL, VECTOR_LAYER, QAction
from .settings import Settings, auto_check_blocked
from .settings_dialog import SettingsDialog
from .sources import SOURCE_INFO, build_sources

LOG_TAG = "DamSafety Data"
MENU = "&Dam safety"
GROUP_NAME = "North Dakota data"
PLUGIN_DIR = os.path.dirname(__file__)


def log(message, level=MSG_INFO):
    QgsMessageLog.logMessage(message, LOG_TAG, level)


class UpdateTask(QgsTask):
    def __init__(self, make_updater, force, only, on_done):
        super().__init__("Updating North Dakota data", TASK_CAN_CANCEL)
        self.qgs_feedback = QgsFeedback()
        self.updater = make_updater(QgisHttp(self.qgs_feedback))
        self.force = force
        self.only = only
        self.on_done = on_done
        self.results = []
        self.error = None

    def run(self):
        feedback = core.Feedback(progress=self.setProgress, is_cancelled=self.isCanceled,
                                 log=log)
        try:
            self.results = self.updater.check_and_update(feedback, self.force, self.only)
        except Exception as e:  # noqa: BLE001 - reported in finished()
            self.error = e
            return False
        return True

    def cancel(self):
        self.qgs_feedback.cancel()
        super().cancel()

    def finished(self, ok):
        self.on_done(self)


class NdDataUpdaterPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.settings = Settings()
        self.task = None
        self.task_quiet = True
        self.dialog = None
        self.pack_dialog = None
        self.imagery_dialog = None
        self.actions = []
        self.timer = None
        self.merger = gdal_merger()
        self._noticed = set()        # notices shown on the message bar this session
        self._logged = set()

    # ------------------------------------------------------------------ setup

    def initGui(self):  # noqa: N802 - QGIS API
        # suite 1.18.5: the suite's map services as Browser connections (WMS/WMTS, XYZ Tiles,
        # ArcGIS REST Servers), each added once (damsuite/connections.py)
        try:
            from .damsuite import connections as _conn, versions as _vs
            _conn.register_in_qgis(getattr(_vs, "CONNECTION_PREFIX", "Dam Suite"), self.iface)
        except Exception:  # noqa: BLE001 - never block the plugin's start-up
            pass
        try:                          # Core 1.0.0: the shared package's files vs its FILES.json
            from . import damsuite as _ds
            _ds.log_selfcheck(LOG_TAG)
        except Exception:  # noqa: BLE001
            pass
        icon = QIcon(os.path.join(PLUGIN_DIR, "icon.svg"))
        win = self.iface.mainWindow()
        self.action_check = QAction(icon, "Check for updates now", win)
        self.action_check.setToolTip("DamSafety Data: check North Dakota datasets for updates")
        self.action_check.triggered.connect(lambda: self.start_update(force=False, quiet=False))
        self.action_load = QAction("Add North Dakota layers to the project", win)
        self.action_load.triggered.connect(self.load_layers)
        self.action_folder = QAction("Open data folder", win)
        self.action_folder.triggered.connect(self.open_data_folder)
        self.action_settings = QAction("Settings and status\u2026", win)
        self.action_settings.triggered.connect(self.show_settings)
        self.action_pack = QAction("Build offline pack\u2026", win)
        self.action_pack.setToolTip(
            "Download every pack layer and write a new ND_Dam_Suite_Pack (and nd_offline_pack)")
        self.action_pack.triggered.connect(self.build_offline_pack)
        self.action_imagery = QAction("Download imagery for these dams\u2026", win)
        self.action_imagery.setToolTip(
            "NAIP aerial imagery around each dam of a layer, one GeoTIFF per dam")
        self.action_imagery.triggered.connect(self.download_imagery)
        self.actions = [self.action_check, self.action_load, self.action_folder,
                        self.action_settings, self.action_pack, self.action_imagery]
        try:
            from qgis.PyQt.QtWidgets import QMenu
        except ImportError:
            from qgis.PyQt.QtGui import QMenu
        self.data_menu = QMenu("Data", win)
        self.data_menu.menuAction().setObjectName("DamSafetyDataMenu")
        for action in self.actions:
            self.data_menu.addAction(action)
        self.iface.addPluginToMenu(MENU, self.data_menu.menuAction())
        try:
            from DamSafety_Core.ui import suite_home
            suite_home.order_menu(self.iface)
        except Exception:  # noqa: BLE001
            pass

        # Check shortly after start-up, then hourly; auto_check() applies the
        # "at most every N hours" setting so this never checks more than asked.
        self.timer = QTimer()
        self.timer.setInterval(60 * 60 * 1000)
        self.timer.timeout.connect(self.auto_check)
        self.timer.start()
        QTimer.singleShot(20 * 1000, self.auto_check)

    def unload(self):
        if self.timer:
            self.timer.stop()
            self.timer = None
        if self.task is not None:
            try:
                self.task.on_done = lambda task: None
                self.task.cancel()
            except RuntimeError:
                pass
            self.task = None
        if getattr(self, "data_menu", None) is not None:
            self.iface.removePluginMenu(MENU, self.data_menu.menuAction())
        if self.dialog:
            self.dialog.close()
        if self.pack_dialog is not None:
            try:
                self.pack_dialog.cancel()
                self.pack_dialog.close()
            except RuntimeError:
                pass
            self.pack_dialog = None
        if getattr(self, "imagery_dialog", None) is not None:
            try:
                self.imagery_dialog.cancel()
                self.imagery_dialog.close()
            except RuntimeError:
                pass
            self.imagery_dialog = None

    # --------------------------------------------------------------- engine

    def _config(self):
        return self.settings.source_config()

    def enabled_sources(self):
        return build_sources(self._config(), merger=self.merger)

    def all_sources(self):
        """Every dataset, enabled or not (for the status table)."""
        config = self._config()
        config["enabled"] = {sid: True for sid in SOURCE_INFO}
        config["usa_structures_url"] = (config["usa_structures_url"]
                                        or "https://example.invalid/usa_structures.zip")
        return build_sources(config, merger=self.merger)

    def make_updater(self, http=None):
        return core.Updater(self.data_dir(quiet=True), self.enabled_sources(), http)

    def data_dir(self, quiet=False):
        """The data folder (Settings.resolve). A guarded folder or old downloads that could be
        moved to the suite folder are logged, and shown once per session unless quiet."""
        folder, how, notice = self.settings.resolve()
        if notice and notice not in self._noticed:
            if notice not in self._logged:
                self._logged.add(notice)
                log(notice, MSG_WARNING if how != "legacy" else MSG_INFO)
            if not quiet:
                self._noticed.add(notice)
                try:
                    self.iface.messageBar().pushInfo(LOG_TAG, notice)
                except Exception:                                # noqa: BLE001
                    pass
        return folder

    def is_running(self):
        return self.task is not None

    # ---------------------------------------------------------------- update

    def auto_check(self):
        if not self.settings.auto_check or self.is_running():
            return
        if time.time() - self.settings.last_auto_check < self.settings.check_hours * 3600:
            return
        # 1.9.6: no automatic download until a folder is set (settings.auto_check_blocked)
        folder, how, _notice = self.settings.resolve()
        why = auto_check_blocked(how, folder)
        if why:
            if why not in self._logged:
                self._logged.add(why)
                log("Automatic update check skipped: " + why, MSG_INFO)
            return
        self.start_update(force=False, quiet=True)

    def start_update(self, force=False, quiet=False):
        bar = self.iface.messageBar()
        if self.is_running():
            if not quiet:
                bar.pushInfo(LOG_TAG, "An update check is already running (see the task bar "
                                      "at the bottom of the window).")
            return
        if not self.enabled_sources():
            if not quiet:
                bar.pushWarning(LOG_TAG, "No datasets are turned on. Choose some in "
                                         "Plugins > Dam safety > Data > Settings and status\u2026.")
            return
        data_dir = self.data_dir(quiet=quiet)
        try:
            os.makedirs(data_dir, exist_ok=True)
        except OSError as e:
            bar.pushCritical(LOG_TAG, f"Can't use data folder {data_dir}: {e}")
            return
        self.settings.last_auto_check = time.time()
        self.task_quiet = quiet
        self.task = UpdateTask(self.make_updater, force, None, self._on_task_done)
        QgsApplication.taskManager().addTask(self.task)
        self._refresh_dialog()
        if not quiet:
            bar.pushInfo(LOG_TAG, "Checking North Dakota datasets for updates in the "
                                  "background. Progress is shown in the task bar.")

    def _on_task_done(self, task):
        self.task = None
        quiet = self.task_quiet
        bar = self.iface.messageBar()
        if task.error is not None:
            log(f"Update failed: {task.error}", MSG_WARNING)
            if not quiet or not isinstance(task.error, core.UpdateError):
                bar.pushWarning(LOG_TAG, f"Update check failed: {task.error}")
            self._refresh_dialog()
            return

        results = task.results
        by_status = {}
        for r in results:
            by_status.setdefault(r.status, []).append(r)
        updated = by_status.get("updated", [])
        errors = by_status.get("error", [])
        offline = by_status.get("offline", [])
        missing = [r for r in offline if not r.message.startswith("using local copy")]

        if updated:
            self._reload_layers([r.folder for r in updated])
            bar.pushSuccess(LOG_TAG, "Downloaded new data: "
                            + ", ".join(r.name for r in updated) + ".")
        for r in errors:
            bar.pushWarning(LOG_TAG, f"{r.name}: {r.message}")
        if missing and (not quiet or not updated):
            bar.pushWarning(LOG_TAG, "No internet connection, and these datasets have not "
                                     "been downloaded yet: "
                            + ", ".join(r.name for r in missing) + ".")
        elif offline and not quiet:
            bar.pushInfo(LOG_TAG, "No internet connection. Using the local copies already "
                                  "on this computer.")
        if by_status.get("cancelled"):
            bar.pushInfo(LOG_TAG, "Update check cancelled. Local data was not changed.")
        if not quiet and not (updated or errors or offline or by_status.get("cancelled")):
            bar.pushSuccess(LOG_TAG, "All North Dakota datasets are up to date.")
        self._refresh_dialog()

    def _reload_layers(self, folders):
        """Point already-loaded layers at the freshly installed files."""
        roots = [os.path.realpath(os.path.join(self.settings.data_dir, f)) + os.sep
                 for f in folders]
        for layer in QgsProject.instance().mapLayers().values():
            path = layer.source().split("|")[0]
            if not path:
                continue
            real = os.path.realpath(path)
            if any(real.startswith(root) for root in roots):
                try:
                    layer.setDataSource(layer.source(), layer.name(), layer.providerType())
                except Exception:  # noqa: BLE001
                    layer.reload()
                layer.triggerRepaint()
                log(f"Reloaded layer {layer.name()}")

    # ---------------------------------------------------------------- layers

    def load_layers(self):
        bar = self.iface.messageBar()
        project = QgsProject.instance()
        existing_sources = {l.source() for l in project.mapLayers().values()}
        root = project.layerTreeRoot()
        added = 0
        for source in self.enabled_sources():
            folder = os.path.join(self.settings.data_dir, source.folder)
            if not os.path.isdir(folder):
                continue
            paths = []
            for pattern in source.layer_globs:
                paths.extend(sorted(glob.glob(os.path.join(folder, pattern), recursive=True)))
            for path in dict.fromkeys(paths):
                for uri, name, provider in self._sublayers(path, source.layer_filter):
                    if uri in existing_sources:
                        continue
                    layer = QgsVectorLayer(uri, f"{source.name}: {name}", provider)
                    if not layer.isValid():
                        log(f"Could not open {uri}", MSG_WARNING)
                        continue
                    group = root.findGroup(GROUP_NAME) or root.insertGroup(0, GROUP_NAME)
                    project.addMapLayer(layer, False)
                    group.addLayer(layer)
                    existing_sources.add(uri)
                    added += 1
        if added:
            bar.pushSuccess(LOG_TAG, f"Added {added} layer(s) to the '{GROUP_NAME}' group.")
        elif not os.path.isdir(self.settings.data_dir) or not any(
                os.path.isdir(os.path.join(self.settings.data_dir, s.folder))
                for s in self.enabled_sources()):
            bar.pushWarning(LOG_TAG, "Nothing has been downloaded yet. Use "
                                     "Check for Data Updates Now first.")
        else:
            bar.pushInfo(LOG_TAG, "All downloaded layers are already in the project.")

    @staticmethod
    def _sublayers(path, name_filter=()):
        """Vector layers inside a file or folder (a .gdb or .gpkg can hold several).

        name_filter: substrings; when given, only layers whose name contains one
        of them are returned (falls back to all layers if none match).
        """
        base = os.path.splitext(os.path.basename(path.rstrip(os.sep)))[0]
        if path.lower().endswith((".gdb", ".gdb" + os.sep, ".gpkg")):
            found = []
            for details in QgsProviderRegistry.instance().querySublayers(path):
                if details.type() == VECTOR_LAYER:
                    found.append((details.uri(), details.name() or base,
                                  details.providerKey()))
            if name_filter:
                wanted = [f for f in found
                          if any(s.lower() in f[1].lower() for s in name_filter)]
                if wanted:
                    return wanted
                log(f"No layer matching {', '.join(name_filter)} in {path}; adding all layers",
                    MSG_WARNING)
            if found:
                return found
        return [(path, base, "ogr")]

    # ------------------------------------------------------------------- misc

    def open_data_folder(self):
        os.makedirs(self.settings.data_dir, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.settings.data_dir))

    def run_plugin(self, *args):
        """What the Dam suite home (and every other plugin) calls to open a plugin's window:
        without it the home's data step did nothing. Opens the settings and status window."""
        self.show_settings()

    def show_settings(self):
        self.data_dir()
        if self.dialog is None:
            self.dialog = SettingsDialog(self.settings, self, self.iface.mainWindow())
            self.dialog.finished.connect(self._dialog_closed)
        self.dialog.refresh_status()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()

    def _dialog_closed(self, _result):
        self.dialog = None

    def _refresh_dialog(self):
        if self.dialog is not None:
            try:
                self.dialog.refresh_status()
            except RuntimeError:
                self.dialog = None

    def build_offline_pack(self):
        """1.5.0: the Build offline pack window (pack_dialog.py)."""
        from .pack_dialog import PackDialog
        if getattr(self, "pack_dialog", None) is None:
            self.pack_dialog = PackDialog(self.iface.mainWindow())
        self.pack_dialog.show()
        self.pack_dialog.raise_()

    def download_imagery(self):
        """1.5.0: the Download imagery for these dams window (imagery_dialog.py)."""
        from .imagery_dialog import ImageryDialog
        if getattr(self, "imagery_dialog", None) is None:
            self.imagery_dialog = ImageryDialog(self.iface.mainWindow())
        self.imagery_dialog.show()
        self.imagery_dialog.raise_()
