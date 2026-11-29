from PySide6.QtCore import Property, QObject, Signal

from pvp.geometry.TriangleMeshGraph import TriangleMeshGraph
from pvp.model.project import Project


class SelectionCtrl(QObject):
    """Turns clicks/hovers on surface cells into face regions: a left click
    paints the region into the current partition, a right click clears it,
    hovering previews it."""
    normalAngleChanged = Signal()

    def __init__(self, project: Project, scene_ctrl):
        super().__init__()
        self.__project = project
        self.__scene_ctrl = scene_ctrl
        self.__graph = None
        self.__picking_enabled = True
        self.__hover_cell = -1
        self.__hover_label = -1

    def set_picking_enabled(self, enabled: bool):
        self.__picking_enabled = enabled
        if not enabled:
            self.__forget_hover()
            self.__scene_ctrl.clear_preview()

    def load_geometry(self, graph: TriangleMeshGraph):
        """The region graph of a newly shown surface (built with the
        project's normal angle, which a loaded project brings along)."""
        self.__graph = graph
        self.__forget_hover()
        self.normalAngleChanged.emit()

    def __get_normal_angle(self) -> float:
        return self.__project.normal_angle

    def __set_normal_angle(self, angle: float):
        angle = float(angle)
        if angle == self.__project.normal_angle:
            return
        self.__project.normal_angle = angle
        if self.__graph is not None:
            self.__graph.set_normal_compare_angle(angle)
        self.__forget_hover()   # the region under the cursor depends on the angle
        self.normalAngleChanged.emit()

    # Pick angle (degrees): a click selects faces connected across edges whose
    # normals differ by less than this
    normalAngle = Property(float, __get_normal_angle, __set_normal_angle, notify=normalAngleChanged)

    def __get_cad_faces(self) -> bool:
        return self.__graph is not None and self.__graph.fixed_regions

    # A click selects whole CAD faces (STEP/IGES input); the angle is unused
    cadFaces = Property(bool, __get_cad_faces, notify=normalAngleChanged)

    def __forget_hover(self):
        self.__hover_cell = -1
        self.__hover_label = -1

    def __active(self) -> bool:
        return self.__picking_enabled and self.__graph is not None

    def __meshed(self, face_id) -> bool:
        """Faces of components that are not meshed can't take boundaries."""
        p = self.__project
        return p.surface_components is None or bool(p.meshed_components[p.surface_components[face_id]])

    def face_selected(self, face_id):
        pid = self.__project.partitions.current_id()
        if self.__active() and pid is not None and self.__meshed(face_id):
            self.__project.partitions.assign_faces(self.__graph.region(face_id), pid)

    def face_deselected(self, face_id):
        """Right-click: clear the picked region from whatever partition it
        currently belongs to. Independent of which partition is selected."""
        if self.__active() and self.__meshed(face_id):
            self.__project.partitions.clear_faces(self.__graph.region(face_id))

    def face_hovered(self, face_id):
        """Cursor moved onto another surface cell (-1: left the surface).
        Previews the same region a click would paint."""
        if face_id == self.__hover_cell:
            return
        self.__hover_cell = face_id
        if not self.__active():
            # another tab owns the preview (e.g. Input Data: components);
            # ours was cleared when picking got disabled
            self.__hover_label = -1
            return
        if face_id < 0 or not self.__meshed(face_id):
            self.__hover_label = -1
            self.__scene_ctrl.clear_preview()
            return
        label = self.__graph.region_label(face_id)
        if label == self.__hover_label:
            return
        self.__hover_label = label
        self.__scene_ctrl.preview_faces(self.__graph.region(face_id))
