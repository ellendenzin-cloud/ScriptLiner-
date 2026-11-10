"""Several projects open at once, as tabs in one window.

Each tab is a complete MainWindow (its own script, shots, undo history and
autosave) embedded as a child widget, so nothing about how a single project
works had to change. ProjectTabsWindow owns the tab bar and the menu bar:
the active tab's menus are shown in the window's own menu bar (which is also
what makes the macOS global menu and the keyboard shortcuts work), and the
list of open projects is remembered between launches.
"""

import uuid
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QMainWindow, QMessageBox, QTabWidget, QToolButton

from app.window import DEFAULT_AUTOSAVE_PATH, LOGO_SQUARE_PATH, MainWindow

SESSION_TABS_KEY = "session/tabs"
SESSION_CURRENT_KEY = "session/current"
TITLE_REFRESH_MS = 1500
MAX_TAB_TITLE = 28


class ProjectTabsWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ScriptLiner")
        if LOGO_SQUARE_PATH.exists():
            self.setWindowIcon(QIcon(str(LOGO_SQUARE_PATH)))
        self.resize(1400, 900)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(True)
        self.tabs.setTabsClosable(True)
        self.setCentralWidget(self.tabs)

        new_tab_button = QToolButton()
        new_tab_button.setText("+")
        new_tab_button.setToolTip("New project tab")
        new_tab_button.setAutoRaise(True)
        new_tab_button.clicked.connect(self.new_tab)
        self.tabs.setCornerWidget(new_tab_button, Qt.TopRightCorner)

        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._on_current_changed)
        self.tabs.tabBar().tabMoved.connect(lambda *_: self.save_session())

        self._shortcuts = [
            QShortcut(QKeySequence(QKeySequence.StandardKey.AddTab), self, activated=self.new_tab),
            QShortcut(QKeySequence(QKeySequence.StandardKey.Close), self, activated=self.close_current_tab),
            QShortcut(QKeySequence(QKeySequence.StandardKey.NextChild), self, activated=lambda: self._step_tab(1)),
            QShortcut(QKeySequence(QKeySequence.StandardKey.PreviousChild), self, activated=lambda: self._step_tab(-1)),
        ]

        self._title_timer = QTimer(self)
        self._title_timer.timeout.connect(self.refresh_titles)
        self._title_timer.start(TITLE_REFRESH_MS)

    # ---- tabs ---------------------------------------------------------

    def tab_windows(self):
        return [self.tabs.widget(i) for i in range(self.tabs.count())]

    def current_tab(self):
        return self.tabs.currentWidget()

    def add_tab(self):
        """A fresh, empty project window as the last tab (not yet shown)."""
        tab = MainWindow(tab_host=self)
        tab.setWindowFlags(Qt.Widget)
        # The first untitled project keeps the long-standing autosave file;
        # any other untitled one needs its own so they never overwrite each other.
        in_use = {str(w.autosave_path) for w in self.tab_windows()}
        if str(DEFAULT_AUTOSAVE_PATH) in in_use:
            tab.autosave_path = DEFAULT_AUTOSAVE_PATH.with_name(f"autosave-{uuid.uuid4().hex[:8]}.slproj")
        tab.menuBar().hide()
        index = self.tabs.addTab(tab, "Untitled")
        tab._initial_text = tab.script_view.toPlainText()
        return tab, index

    def new_tab(self):
        tab, index = self.add_tab()
        tab._start_blank_project()
        tab._initial_text = tab.script_view.toPlainText()
        self.tabs.setCurrentIndex(index)
        self.refresh_titles()
        self.save_session()
        return tab

    def _is_replaceable(self, tab):
        """An untouched tab (nothing saved, no shots, script unchanged since
        it was created) is reused by Open instead of piling up beside it."""
        return (
            not tab.has_user_path()
            and not tab.shots
            and tab.script_view.toPlainText() == getattr(tab, "_initial_text", None)
        )

    def open_path(self, path):
        """Opens a project in a tab (the one already showing it, an
        untouched current tab, or a new one). True if it opened."""
        path = str(path)
        try:
            wanted = Path(path).resolve()
        except OSError:
            wanted = Path(path)
        for i, tab in enumerate(self.tab_windows()):
            if tab.current_project_path:
                try:
                    if Path(tab.current_project_path).resolve() == wanted:
                        self.tabs.setCurrentIndex(i)
                        return True
                except OSError:
                    pass

        current = self.current_tab()
        if current is not None and self._is_replaceable(current):
            if not current._open_project_path(path):
                return False
            current._initial_text = None
            self._adopt_autosave_path(current, path)
            current.statusBar().showMessage(f"Opened project {path}", 3000)
        else:
            tab, index = self.add_tab()
            if not tab._open_project_path(path):
                self._discard_tab(index)
                return False
            tab._initial_text = None
            self._adopt_autosave_path(tab, path)
            self.tabs.setCurrentIndex(index)
            tab.statusBar().showMessage(f"Opened project {path}", 3000)
        self.refresh_titles()
        self.save_session()
        return True

    @staticmethod
    def _adopt_autosave_path(tab, path):
        # Reopening an untitled project from its autosave file: keep using that file.
        if MainWindow._is_autosave_path(path):
            tab.autosave_path = Path(path)

    def _discard_tab(self, index):
        tab = self.tabs.widget(index)
        self.tabs.removeTab(index)
        tab.deleteLater()

    def close_current_tab(self):
        if self.tabs.count():
            self.close_tab(self.tabs.currentIndex())

    def close_tab(self, index):
        tab = self.tabs.widget(index)
        if tab is None:
            return
        untitled = not tab.has_user_path()
        has_content = bool(tab.shots) or tab.script_view.toPlainText() != getattr(tab, "_initial_text", None)
        if untitled and tab._dirty and has_content:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Question)
            box.setWindowTitle("Save this project?")
            box.setText(f"\"{self._title_for(tab)}\" hasn't been saved anywhere yet.")
            save = box.addButton("Save...", QMessageBox.AcceptRole)
            discard = box.addButton("Don't Save", QMessageBox.DestructiveRole)
            box.addButton("Cancel", QMessageBox.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked is save:
                tab.save_project_as()
                if not tab.has_user_path():
                    return  # the Save dialog was cancelled
            elif clicked is not discard:
                return
            else:
                self._forget_autosave(tab)
        elif tab._dirty:
            tab._autosave()
        if untitled and not tab._dirty and not has_content:
            self._forget_autosave(tab)

        was_last = self.tabs.count() == 1
        self._discard_tab(index)
        if was_last:
            self.new_tab()
        else:
            self.refresh_titles()
            self.save_session()

    @staticmethod
    def _forget_autosave(tab):
        # The autosave file is only the safety net for an untitled project -
        # once it's deliberately discarded it must not come back next launch.
        try:
            if MainWindow._is_autosave_path(tab.autosave_path):
                Path(tab.autosave_path).unlink(missing_ok=True)
        except OSError:
            pass

    def _step_tab(self, delta):
        if self.tabs.count() > 1:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + delta) % self.tabs.count())

    # ---- menus & titles -------------------------------------------------

    def _on_current_changed(self, index):
        tab = self.tabs.widget(index)
        bar = self.menuBar()
        # removeAction, never clear(): clear() deletes menus a tab still owns.
        for action in bar.actions():
            bar.removeAction(action)
        if tab is not None:
            # Keep our own references to the tab's menu entries: PySide
            # otherwise treats a removed action as Python-owned and
            # deletes the whole menu out from under the tab.
            if not hasattr(tab, "_menu_actions"):
                tab._menu_actions = list(tab.menuBar().actions())
            for action in tab._menu_actions:
                bar.addAction(action)
            tab.sync_with_app_settings()
        self.refresh_titles()
        self.save_session()

    @staticmethod
    def _title_for(tab):
        if tab.has_user_path():
            name = Path(tab.current_project_path).stem
        else:
            name = "Untitled"
        return name if len(name) <= MAX_TAB_TITLE else name[: MAX_TAB_TITLE - 1] + "…"

    def refresh_titles(self):
        for i, tab in enumerate(self.tab_windows()):
            title = self._title_for(tab)
            if self.tabs.tabText(i) != title:
                self.tabs.setTabText(i, title)
            tooltip = tab.current_project_path if tab.has_user_path() else "Not saved yet"
            self.tabs.setTabToolTip(i, tooltip)
        current = self.current_tab()
        if current is not None:
            self.setWindowTitle(f"{self._title_for(current)} — ScriptLiner")

    # ---- session --------------------------------------------------------

    def save_session(self):
        """Saves every unsaved change and remembers which projects are open
        (in tab order) so the next launch reopens them all."""
        paths = []
        for tab in self.tab_windows():
            if tab._dirty:
                tab._autosave()
            if tab.current_project_path:
                paths.append(str(tab.current_project_path))
        settings = QSettings("ScriptLiner", "ScriptLiner")
        settings.setValue(SESSION_TABS_KEY, paths)
        settings.setValue(SESSION_CURRENT_KEY, self.tabs.currentIndex())

    def restore_session(self):
        settings = QSettings("ScriptLiner", "ScriptLiner")
        geometry = settings.value("window_geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

        saved = settings.value(SESSION_TABS_KEY, [])
        if isinstance(saved, str):
            saved = [saved]
        paths = [p for p in (saved or []) if p and Path(p).exists()]

        self.tabs.blockSignals(True)
        for path in paths:
            tab, index = self.add_tab()
            if tab._open_project_path(path):
                tab._initial_text = None
                self._adopt_autosave_path(tab, path)
            else:
                self._discard_tab(index)
        if self.tabs.count() == 0:
            # First launch with tabs (or nothing saved): the old single-project
            # behavior - the last project, or the guide.
            tab, _ = self.add_tab()
            tab._restore_last_content()
            tab._initial_text = tab.script_view.toPlainText()
        self.tabs.blockSignals(False)

        current = settings.value(SESSION_CURRENT_KEY, 0, type=int)
        self.tabs.setCurrentIndex(min(max(0, current), self.tabs.count() - 1))
        self._on_current_changed(self.tabs.currentIndex())
        QTimer.singleShot(4000, self._check_for_updates_once)

    def _check_for_updates_once(self):
        tab = self.current_tab()
        if tab is not None:
            tab._auto_check_for_updates()

    def closeEvent(self, event):
        self.save_session()
        QSettings("ScriptLiner", "ScriptLiner").setValue("window_geometry", self.saveGeometry())
        super().closeEvent(event)
