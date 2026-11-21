import os
import sys

# Packaged builds ignore PYTHONUNBUFFERED; flush log lines as they come.
sys.stdout.reconfigure(line_buffering=True)

os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "1"
os.environ["QT_SCALE_FACTOR_ROUNDING_POLICY"] = "PassThrough"
os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "1"

# Material Dark theme for all QtQuick.Controls widgets
os.environ["QT_QUICK_CONTROLS_MATERIAL_THEME"]   = "Dark"
os.environ["QT_QUICK_CONTROLS_MATERIAL_ACCENT"]  = "Teal"
os.environ["QT_QUICK_CONTROLS_MATERIAL_PRIMARY"] = "BlueGrey"
# Dense = desktop-sized controls (default Material sizing is touch-oriented)
os.environ["QT_QUICK_CONTROLS_MATERIAL_VARIANT"] = "Dense"

from PySide6.QtCore            import Qt
from PySide6.QtGui             import QGuiApplication, QIcon
from PySide6.QtQml             import QQmlApplicationEngine
from PySide6.QtQuick           import QQuickWindow, QSGRendererInterface
from PySide6.QtQuickControls2  import QQuickStyle

# VTK renders into a QOpenGLFramebufferObject — only compatible with Qt Quick's
# OpenGL RHI backend. On Windows Qt 6 defaults to Direct3D 11, leaving the
# VTKItem blank; force OpenGL before any QGuiApplication/QQuickWindow exists.
QQuickWindow.setGraphicsApi(QSGRendererInterface.OpenGLRhi)


def _compile_resources():
    """Regenerate resources_rc.py with pyside6-rcc when it is missing or
    older than the .qrc or any file it lists (QML, icons, ...). The generated
    file is not tracked in git."""
    import re
    import subprocess
    from pathlib import Path

    pkg_dir = Path(__file__).resolve().parent
    res_dir = pkg_dir / "resources"
    qrc, out = res_dir / "resources.qrc", pkg_dir / "resources_rc.py"
    sources = [qrc] + [res_dir / f for f in re.findall(r"<file[^>]*>([^<]+)</file>", qrc.read_text())]
    newest = max(s.stat().st_mtime for s in sources if s.exists())
    if not out.exists() or out.stat().st_mtime < newest:
        print("Compiling Qt resources ...")
        subprocess.check_call(["pyside6-rcc", str(qrc), "-o", str(out)])


# In a packaged build (PyInstaller) resources_rc.py is bundled and pyside6-rcc absent.
if not getattr(sys, "frozen", False):
    _compile_resources()

if "--smoke-test" in sys.argv:
    from PySide6.QtQuickControls2 import QQuickStyle as _style
    from pvp import smoke_test
    _style.setStyle("Material")
    sys.exit(smoke_test.run())

# VTK loads its OpenGL functions via GLX; with Qt's native Wayland backend the
# packaged app hangs in VTK's context init. Use X11 (XWayland on Wayland
# desktops) unless the user picked a platform explicitly.
if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

from pvp.controllers.MainCtrl         import MainCtrl
from pvp.visualization.qtquick.VTKItem import VTKItem
from pvp                           import resources_rc  # noqa: F401  qrc:/ data


if __name__ == "__main__":
    QHPT = Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(QHPT)

    app = QGuiApplication()
    app.setWindowIcon(QIcon(":/icons/pvp.svg"))
    QQuickStyle.setStyle("Material")
    mainctrl = MainCtrl()
    mainctrl.set_cmd_args(sys.argv)
    # Before the engine exists: registered after it, QML failed to load
    # Material's Dialog ("Type Dialog unavailable", PySide 6.10).
    mainctrl.register_qml_singletons()

    engine = QQmlApplicationEngine()
    engine.addImportPath(':/qml/')
    engine.load('qrc:/qml/main.qml')

    toplevel = engine.rootObjects()[0]
    mainctrl.setupInternal(toplevel.findChild(VTKItem, "vtkitem"))

    app.exec()
