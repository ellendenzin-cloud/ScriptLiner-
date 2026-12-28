import sys
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from app.window import MainWindow, LOGO_SQUARE_PATH, LOGO_LONG_PATH, PROGRAM_FILES_DIR, BETA_TERMS_PATH
from app.studio_link import register_app
from app.tabs import ProjectTabsWindow
from app.terms_dialog import TermsDialog
from app.version import APP_VERSION
from app.theme import load_fonts, enable_dpi_awareness

if "--check-update" in sys.argv:
    # Headless self-test of the in-app updater's network path - the Mac
    # build workflow runs the packaged app with this flag, so a build
    # whose certificates can't reach GitHub never gets published.
    from app import updater

    try:
        latest = updater.fetch_latest_release()
    except updater.UpdateError as exc:
        if "limiting requests" in str(exc) or "answered with an error" in str(exc):
            # GitHub replied, so the secure connection itself worked -
            # which is all this self-test is checking. (Build machines
            # share addresses and can briefly hit GitHub's anonymous
            # rate limit.)
            print(f"update-check ok: connected to GitHub securely, but it declined the request ({exc})")
            sys.exit(0)
        print(f"update-check failed: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"update-check ok: latest={latest.version if latest else 'none'}")
    sys.exit(0)

# Must happen before QApplication is constructed - see theme.py docstring
# for why this can't just be left to Qt's own high-DPI scaling.
enable_dpi_awareness()


def _register_with_studio_hub():
    # A packaged one-file build's __file__ lives in a temporary unpack
    # folder that's deleted on exit, so register the exe's own folder.
    if getattr(sys, "frozen", False):
        root_dir = Path(sys.executable).resolve().parent
    else:
        root_dir = Path(__file__).resolve().parent
    kwargs = dict(
        slug="scriptliner",
        display_name="ScriptLiner",
        version=APP_VERSION,
        root_dir=root_dir,
        project_extensions=(".slproj",),
        icon_path=LOGO_SQUARE_PATH if LOGO_SQUARE_PATH.exists() else None,
        logo_path=LOGO_LONG_PATH if LOGO_LONG_PATH.exists() else None,
        program_files_dir=PROGRAM_FILES_DIR,
    )
    if getattr(sys, "frozen", False):
        kwargs["exe_path"] = sys.executable
    else:
        kwargs["python_path"] = sys.executable
        kwargs["main_py_path"] = Path(__file__).resolve()
    register_app(**kwargs)


app = QApplication(sys.argv)
load_fonts()
if LOGO_SQUARE_PATH.exists():
    app.setWindowIcon(QIcon(str(LOGO_SQUARE_PATH)))

_register_with_studio_hub()

if len(sys.argv) > 3 and sys.argv[1] == "--export-pdf":
    # Headless export mode for Script Studio Hub's "Export Production
    # Docs" feature: `main.py --export-pdf <project.slproj> <output_dir>`.
    # No window shown, no event loop entered - this exits on its own.
    # Note: a corrupt/unreadable project file will surface as a blocking
    # QMessageBox from _open_project_path here since that's shared with
    # the interactive path; the Hub's subprocess timeout is the backstop
    # for that edge case rather than a special-cased headless load.
    project_path = Path(sys.argv[2])
    output_dir = Path(sys.argv[3])
    output_dir.mkdir(parents=True, exist_ok=True)
    window = MainWindow()
    if not window._open_project_path(str(project_path)):
        sys.exit(1)
    out_path = output_dir / f"{project_path.stem}.pdf"
    try:
        window._write_lined_pdf(str(out_path))
    except Exception as exc:
        print(f"Export failed: {exc}", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)

# Gates interactive use (never the headless --export-pdf path above,
# which must run unattended) behind reading and accepting the beta
# Terms & Conditions - shown once, persisted in QSettings.
settings = QSettings("ScriptLiner", "ScriptLiner")
if not settings.value("beta_terms_accepted", False, type=bool):
    terms_dialog = TermsDialog(BETA_TERMS_PATH)
    if terms_dialog.exec() != TermsDialog.DialogCode.Accepted or not terms_dialog.accepted_terms:
        sys.exit(0)
    settings.setValue("beta_terms_accepted", True)

# One window with a tab per open project; the tabs open last time come back.
window = ProjectTabsWindow()
window.restore_session()
window.show()

if len(sys.argv) > 1 and Path(sys.argv[1]).exists():
    # Launched with a project path (e.g. from Script Studio Hub) - open it
    # in its own tab (or switch to it if it's already open).
    window.open_path(sys.argv[1])

sys.exit(app.exec())