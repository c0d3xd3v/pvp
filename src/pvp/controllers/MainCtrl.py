from pathlib import Path

from PySide6.QtCore import Slot
from PySide6.QtCore import QUrl
from PySide6.QtCore import Signal
from PySide6.QtCore import QObject
from PySide6.QtCore import QTimer
from PySide6.QtQml import qmlRegisterSingletonInstance

from pvp.controllers.Jobs import Jobs
from pvp.controllers.SelectionCtrl import SelectionCtrl
from pvp.controllers.SceneCtrl import SceneCtrl
from pvp.controllers.PreProcCtrl import PreProcCtrl
from pvp.controllers.ResultCtrl import ResultCtrl
from pvp.controllers.MeshingCtrl import MeshingCtrl
from pvp.controllers.QualityCtrl import QualityCtrl
from pvp.fileio.readers import read_result
from pvp.model.project import Project
from pvp.fileio.formats import file_kind
from pvp.visualization.qtquick.VTKItem import VTKItem

QML_MODULE = "Pvp"   # `import Pvp` gives the controllers below and VTKItem


class MainCtrl(QObject):
    meshLoaded = Signal(str)     # "geometry" or "results": QML rebuilds its side panel

    def __init__(self):
        super().__init__()
        self.__project        = Project()
        self.__jobs           = Jobs(self)
        self.__scene_ctrl     = SceneCtrl(self.__project.partitions)
        self.__selection_ctrl = SelectionCtrl(self.__project, self.__scene_ctrl)
        self.__preproc_ctrl   = PreProcCtrl(self.__project, self.__scene_ctrl,
                                            self.__selection_ctrl, self.__jobs)
        self.__result_ctrl    = ResultCtrl(self.__scene_ctrl)
        self.__meshing_ctrl   = MeshingCtrl(self.__project, self.__preproc_ctrl,
                                            self.__scene_ctrl)
        self.__quality_ctrl   = QualityCtrl(self.__project, self.__preproc_ctrl,
                                            self.__scene_ctrl)
        self.__startup_file: str | None = None

    def set_cmd_args(self, args):
        # Loaded once the window is up (setupInternal), so QML gets meshLoaded.
        if len(args) > 1:
            self.__startup_file = QUrl.fromLocalFile(str(Path(args[1]).resolve())).toString()

    def register_qml_singletons(self):
        """Make the controllers QML singletons of the Pvp module. Call once,
        before any QML that imports Pvp is loaded."""
        for name, obj in [("MainCtrl", self), ("Jobs", self.__jobs),
                          ("SceneCtrl", self.__scene_ctrl),
                          ("SelectionCtrl", self.__selection_ctrl),
                          ("PreProcCtrl", self.__preproc_ctrl),
                          ("ResultCtrl", self.__result_ctrl),
                          ("MeshingCtrl", self.__meshing_ctrl),
                          ("QualityCtrl", self.__quality_ctrl)]:
            qmlRegisterSingletonInstance(type(obj), QML_MODULE, 1, 0, name, obj)

    def setupInternal(self, item: VTKItem):
        self.__scene_ctrl.set_vtk_item(item)
        item.mouse_interactor.qt_signals.cell_picked.connect(self.__selection_ctrl.face_selected)
        item.mouse_interactor.qt_signals.cell_right_picked.connect(self.__selection_ctrl.face_deselected)
        item.mouse_interactor.qt_signals.cell_hovered.connect(self.__selection_ctrl.face_hovered)
        item.mouse_interactor.qt_signals.point_picked.connect(self.__meshing_ctrl.point_picked)
        item.mouse_interactor.qt_signals.cell_clicked.connect(self.__preproc_ctrl.face_clicked)
        item.mouse_interactor.qt_signals.cell_hovered.connect(self.__preproc_ctrl.face_hovered)
        # Scene commands wait for the renderer by themselves (render_queue.py).
        QTimer.singleShot(0, self.__load_startup_file)

    def __load_startup_file(self):
        # Go through loadMesh so QML gets meshLoaded like for a file dialog/drop.
        if self.__startup_file:
            path, self.__startup_file = self.__startup_file, None
            self.loadMesh(path)

    @Slot(str, float, result=bool)
    @Slot(str, result=bool)
    def loadMesh(self, file_path: str, surface_scale: float = 1.0) -> bool:
        """Open a file in the background; meshLoaded follows when it is shown,
        Jobs.failed when it can't be read. `surface_scale` applies to STL/OBJ
        only; the QML side picks it from the units dialog so the vertices land
        in mm regardless of the original file's convention. Returns whether
        loading started."""
        return self.__open(file_path, surface_scale=surface_scale)

    @Slot(str, float, result=bool)
    def loadCad(self, file_path: str, curvature_safety: float) -> bool:
        """Open a STEP/IGES file like loadMesh; curvature_safety sets how
        closely curved faces are followed (QML's surface accuracy dialog)."""
        return self.__open(file_path, curvature_safety=curvature_safety)

    def __open(self, file_path: str, surface_scale: float = 1.0,
               curvature_safety: float | None = None) -> bool:
        file_path = QUrl(file_path).toLocalFile()
        kind = file_kind(file_path)

        if kind == "result":
            return self.__jobs.run(f"Loading {Path(file_path).name} …",
                                   lambda: read_result(file_path), self.__show_result,
                                   error_title="Opening failed")
        if kind in ("surface", "cad", "volume", "project"):
            def shown():
                # result mode ends only once the new file is read and shown
                self.__exit_result_mode()
                self.meshLoaded.emit("geometry")
            return self.__preproc_ctrl.open_file(kind, file_path, surface_scale, on_loaded=shown,
                                                 curvature_safety=curvature_safety)
        self.__jobs.failed.emit("Opening failed", f"Unsupported file type: {Path(file_path).name}")
        return False

    def __show_result(self, data):
        self.__selection_ctrl.set_picking_enabled(False)
        self.__scene_ctrl.reset_view_toggles()
        self.__scene_ctrl.add_result_geometry(data)
        self.__result_ctrl.load_result(data)
        self.meshLoaded.emit("results")

    @Slot(str, result=str)
    def fileKind(self, url: str) -> str:
        """QML asks before loading: surfaces need a unit, results a type."""
        return file_kind(QUrl(url).toLocalFile() or url)

    def __exit_result_mode(self):
        self.__scene_ctrl.clear_result_actor()
        self.__result_ctrl.clear()
