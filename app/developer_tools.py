"""Developer tools: a small window of overrides and diagnostics, opened with
Cmd+Shift+C (Ctrl+Shift+C on Windows). Not in any menu on purpose - it's for
the people building and testing ScriptLiner, not everyday use.

Switches here last until ScriptLiner is closed; nothing is saved to projects.
"""

import platform
import sys
from pathlib import Path

from PySide6 import __version__ as PYSIDE_VERSION
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from app.version import APP_VERSION


class DeveloperToolsDialog(QDialog):
    def __init__(self, window, parent=None):
        super().__init__(parent or window)
        self.window_ = window
        self.setWindowTitle("Developer Tools")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "For testing ScriptLiner. These switches last until you quit the app "
            "and are never saved into a project."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        layout.addWidget(QLabel("<b>Overrides</b>"))
        self.same_script_check = QCheckBox(
            "Allow Update Script with a script identical to the current one"
        )
        self.same_script_check.setChecked(type(window).allow_same_script_update)
        self.same_script_check.toggled.connect(self._set_same_script_override)
        layout.addWidget(self.same_script_check)

        layout.addWidget(QLabel("<b>Layout</b>"))
        relayout = QPushButton("Re-run page layout and lane packing")
        relayout.setToolTip("Rebuilds the page breaks and recomputes every shot's lane for this project.")
        relayout.clicked.connect(self._relayout)
        layout.addWidget(relayout)

        reset_lanes = QPushButton("Forget manual lane positions (this project)")
        reset_lanes.setToolTip("Clears every dragged-to lane so shots pack automatically again. Undoable.")
        reset_lanes.clicked.connect(self._forget_manual_lanes)
        layout.addWidget(reset_lanes)

        layout.addWidget(QLabel("<b>Diagnostics</b>"))
        copy_button = QPushButton("Copy diagnostics to clipboard")
        copy_button.clicked.connect(self._copy_diagnostics)
        layout.addWidget(copy_button)

        folder_button = QPushButton("Open ScriptLiner's data folder")
        folder_button.setToolTip("Where autosaves live (~/.scriptliner).")
        folder_button.clicked.connect(self._open_data_folder)
        layout.addWidget(folder_button)

        update_button = QPushButton("Check for updates now")
        update_button.clicked.connect(self._check_updates)
        layout.addWidget(update_button)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

    # ---- overrides ---------------------------------------------------------

    def _set_same_script_override(self, on):
        type(self.window_).allow_same_script_update = bool(on)
        self.window_.statusBar().showMessage(
            "Developer override ON: Update Script accepts an identical script." if on
            else "Developer override off.", 4000,
        )

    # ---- layout ------------------------------------------------------------

    def _relayout(self):
        w = self.window_
        w.script_view.apply_page_gaps()
        w._recompute_lanes()
        w.update_highlights()
        w.statusBar().showMessage("Page layout and lanes recomputed.", 3000)

    def _forget_manual_lanes(self):
        w = self.window_
        if not w.shots:
            return
        w._push_undo()
        w.pinned_lanes = set()
        w.manual_lanes = {}
        w._recompute_lanes()
        w.update_highlights()
        w._dirty = True
        w.statusBar().showMessage("Manual lane positions cleared.", 3000)

    # ---- diagnostics ---------------------------------------------------------

    def diagnostics_text(self):
        w = self.window_
        view = w.script_view
        host = getattr(w, "tab_host", None)
        lines = [
            f"ScriptLiner {APP_VERSION}",
            f"Python {sys.version.split()[0]} | PySide6 {PYSIDE_VERSION} | {platform.platform()}",
            f"Frozen app: {bool(getattr(sys, 'frozen', False))}",
            f"Open tabs: {host.tabs.count() if host is not None else 1}",
            f"Project path: {w.current_project_path or '(untitled)'}",
            f"Autosave file: {getattr(w, 'autosave_path', '')}",
            f"Shots: {len(w.shots)} | lane_count {w.lane_count} | lanes that fit {view.max_lanes} "
            f"| lane width {view.base_lane_width}",
            f"Auto-sort: alphabetical={w.auto_sort_shots} length={w.length_sort_shots} | "
            f"lines over text={w.lines_over_text}",
            f"Zoom {view.scale:.2f} | theme {w.theme} | pages {len(view.page_content_starts)}",
            f"Shot lanes: {dict(sorted(w.shot_lanes.items()))}",
            f"Same-script override: {type(w).allow_same_script_update}",
        ]
        return "\n".join(lines)

    def _copy_diagnostics(self):
        QApplication.clipboard().setText(self.diagnostics_text())
        QMessageBox.information(self, "Copied", "Diagnostics copied to the clipboard.")

    def _open_data_folder(self):
        folder = Path.home() / ".scriptliner"
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _check_updates(self):
        self.window_.check_for_updates(manual=True)
