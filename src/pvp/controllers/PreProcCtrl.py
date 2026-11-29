from pathlib import Path

import numpy as np
from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot

from pvp.controllers.Jobs import Jobs
from pvp.controllers.list_models import RowListModel
from pvp.fileio.formats import EXPORT_FORMATS
from pvp.geometry.surface_check import component_stats, surface_stats
from pvp.geometry.TriangleMeshGraph import TriangleMeshGraph
from pvp.model.project import Project
from pvp.services import export, project_ops
from pvp.fileio import project_h5


def _local_path(path: str) -> str:
    # QML passes file URLs ("file:///...") from its dialogs
    return QUrl(path).toLocalFile() if path.startswith("file:") else path


def _color_hex(color) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(int(c * 255) for c in color))


def _input_stats(project: Project):
    """(surface, SurfaceStats, per-component stats) — pure, any thread."""
    mesh = project.surface
    return (mesh, surface_stats(mesh.vertices, mesh.triangles),
            component_stats(mesh.triangles, project.surface_components))


class PreProcCtrl(QObject):
    """QML-facing side of the pre-processing project: runs the project
    operations and shows the result in the scene.

    State goes to QML as properties (notified by the signals below) and two
    list models; loading, saving and exporting run as background jobs."""
    sessionChanged = Signal()        # another project / volume: everything may differ
    componentsChanged = Signal()     # which input components get meshed
    exportSummaryChanged = Signal()
    projectSaved = Signal(str)       # path written
    exported = Signal(str)           # path written

    PARTITION_ROLES = ["partitionId", "name", "swatch", "selected"]
    COMPONENT_ROLES = ["part", "triangles", "closed", "openEdges", "meshed"]

    def __init__(self, project: Project, scene_ctrl, selection_ctrl, jobs: Jobs):
        super().__init__()
        self.__project = project
        self.__scene_ctrl = scene_ctrl
        self.__selection_ctrl = selection_ctrl
        self.__jobs = jobs
        self.__input_stats = (None, None, None)   # (input mesh, SurfaceStats, per component)
        self.__component_picking = False          # Input Data tab: a click toggles a component
        self.__hover_part = -1                    # component previewed under the cursor
        self.__partition_model = RowListModel(self.PARTITION_ROLES, key="partitionId", parent=self)
        self.__component_model = RowListModel(self.COMPONENT_ROLES, key="part", parent=self)
        project.partitions.subscribe(self.__on_partitions_changed)
        self.sessionChanged.connect(self.componentsChanged)
        self.sessionChanged.connect(self.exportSummaryChanged)
        self.componentsChanged.connect(self.__update_component_model)

    # --- properties ----------------------------------------------------------

    @Property(bool, notify=sessionChanged)
    def canSaveProject(self) -> bool:
        return self.__project.surface is not None

    @Property(bool, notify=sessionChanged)
    def canExportVolume(self) -> bool:
        return self.__project.can_export_volume()

    @Property(QObject, constant=True)
    def partitionModel(self):
        """Rows: partitionId, name, swatch ("#rrggbb"), selected."""
        return self.__partition_model

    @Property(QObject, constant=True)
    def componentModel(self):
        """Connected components of the input surface. Rows: part (0-based),
        triangles, closed, openEdges, meshed."""
        return self.__component_model

    @Property("QVariantMap", notify=sessionChanged)
    def inputSummary(self) -> dict:
        """Size and closedness of the input data (what gets meshed)."""
        p = self.__project
        if p.surface is None:
            return {"loaded": False}
        _, s, _ = self.__stats()
        return {"loaded": True, "name": p.source_name,
                "vertices": s.vertices, "triangles": s.triangles, "closed": s.closed,
                "openEdges": s.open_edges, "nonManifoldEdges": s.nonmanifold_edges}

    @Property(int, notify=componentsChanged)
    def meshedComponentCount(self) -> int:
        return int(self.__project.meshed_components.sum())

    @Property("QVariantList", constant=True)
    def exportFormats(self) -> list:
        """List exposed in the export dialog; QML drives the picker from it."""
        return [{"key": f.key, "label": f.label, "ext": f.ext, "quadratic": f.quadratic}
                for f in EXPORT_FORMATS.values()]

    @Property("QVariantMap", notify=exportSummaryChanged)
    def exportSummary(self) -> dict:
        return export.export_summary(self.__project)

    # --- reacting to the model -----------------------------------------------

    def __on_partitions_changed(self, ids_changed: bool, list_changed: bool):
        if list_changed:
            parts = self.__project.partitions
            current = parts.current_id()
            self.__partition_model.set_rows([
                {"partitionId": p.id, "name": p.name, "swatch": _color_hex(p.color),
                 "selected": p.id == current} for p in parts.all()])
        self.exportSummaryChanged.emit()

    def __update_component_model(self):
        p = self.__project
        if p.surface is None:
            self.__component_model.set_rows([])
            return
        _, _, parts = self.__stats()
        self.__component_model.set_rows([
            {"part": i, "triangles": c.triangles, "closed": c.closed,
             "openEdges": c.open_edges, "meshed": bool(p.meshed_components[i])}
            for i, c in enumerate(parts)])

    def __stats(self):
        if self.__input_stats[0] is not self.__project.surface:
            self.__input_stats = _input_stats(self.__project)
        return self.__input_stats

    def __show_project(self, graph=None, reset_view: bool = True):
        """Rebuild the scene from the project. reset_view: a new file was
        opened (QML recreates its view toggles then)."""
        p = self.__project
        if reset_view:
            self.__scene_ctrl.reset_view_toggles()
        self.__scene_ctrl.add_surface_geometry(p.surface.vertices, p.surface.triangles)
        self.__selection_ctrl.set_picking_enabled(True)
        if graph is None:
            graph = TriangleMeshGraph(p.surface.vertices, p.surface.triangles, p.normal_angle,
                                      p.surface_cad_faces)
        self.__selection_ctrl.load_geometry(graph)
        self.__show_unmeshed()
        if p.volume is not None:
            if p.volume.has_tetrahedra:
                self.__scene_ctrl.add_volume_unstructured_mesh(p.volume.vertices, p.volume.tetrahedra)
                self.__scene_ctrl.add_volume_surface(p.volume.vertices, p.volume.triangles,
                                                     p.volume_face_map)
            else:
                self.__scene_ctrl.add_volume_geometry(p.volume.vertices, p.volume.triangles)
        self.sessionChanged.emit()

    # --- opening files / meshing result ------------------------------------

    def open_file(self, kind: str, file_path: str, scale: float = 1.0, on_loaded=None,
                  curvature_safety: float | None = None) -> bool:
        """Load a surface/CAD/volume/project file in the background; on success
        it replaces the project and on_loaded() runs (GUI thread). The
        current project stays untouched if reading fails. scale: STL/OBJ unit
        to mm; curvature_safety: STEP/IGES accuracy (None = default)."""
        readers = {
            "surface": lambda: project_ops.read_surface_project(file_path, scale),
            "cad":     lambda: project_ops.read_cad_project(file_path, *(
                [curvature_safety] if curvature_safety else [])),
            "volume":  lambda: project_ops.read_volume_project(file_path),
            "project": lambda: project_ops.read_project_file(file_path),
        }
        read = readers[kind]

        def work():
            project = read()
            s = project.surface
            # the slow parts of showing it, done here as well
            return project, TriangleMeshGraph(s.vertices, s.triangles, project.normal_angle,
                                              project.surface_cad_faces), \
                _input_stats(project)

        def done(result):
            project, graph, stats = result
            self.__project.take_over(project)
            self.__input_stats = stats
            self.__show_project(graph)
            print(f"Loaded {file_path}")
            if on_loaded is not None:
                on_loaded()

        return self.__jobs.run(f"Loading {Path(file_path).name} …", work, done,
                               error_title="Opening failed")

    def take_mesh_result(self, result, face_map, regions=None):
        """Called by MeshingCtrl when a mesher finished: the input surface and
        the view stay, only the volume is replaced."""
        project_ops.take_mesh_result(self.__project, result.vertices, result.triangles,
                                     result.tetrahedra, face_map, regions)
        v = self.__project.volume
        self.__scene_ctrl.add_volume_unstructured_mesh(v.vertices, v.tetrahedra)
        self.__scene_ctrl.add_volume_surface(v.vertices, v.triangles, self.__project.volume_face_map)
        self.sessionChanged.emit()

    @Slot()
    def createBackgroundMesh(self):
        if self.__project.surface is None:
            return
        project_ops.add_bounding_box(self.__project)
        self.__scene_ctrl.add_background_geometry(self.__project.background)
        self.sessionChanged.emit()

    # --- project file ------------------------------------------------------

    @Slot(str, result=bool)
    def saveProject(self, file_path: str) -> bool:
        """Write the whole project to a .pvp file in the background. Returns
        whether it started; errors are reported through Jobs.failed."""
        if not self.canSaveProject:
            self.__jobs.failed.emit("Saving failed", "Nothing to save: no geometry loaded.")
            return False
        path = project_ops.project_file_path(_local_path(file_path))
        state = project_ops.project_state(self.__project)

        def done(_):
            print(f"Saved project {path}")
            self.projectSaved.emit(path)

        return self.__jobs.run(f"Saving {Path(path).name} …",
                               lambda: project_h5.save_project(path, state), done,
                               error_title="Saving failed")

    # --- partitions --------------------------------------------------------

    @Slot()
    def undo(self):
        self.__project.partitions.undo()

    @Slot()
    def redo(self):
        self.__project.partitions.redo()

    @Slot(bool)
    def setPickingEnabled(self, enabled: bool):
        self.__selection_ctrl.set_picking_enabled(enabled)

    @Slot(str, result=int)
    def createPartition(self, name: str) -> int:
        if self.__project.surface is None or not name.strip():
            return -1
        return self.__project.partitions.add(name.strip())

    @Slot(int)
    def deletePartition(self, pid: int):
        self.__project.partitions.delete(pid)

    @Slot(int)
    def selectPartition(self, pid: int):
        self.__project.partitions.set_current(pid if pid > 0 else None)

    # --- export ------------------------------------------------------------

    @Slot(str, str, bool, result=bool)
    def exportVolume(self, file_path: str, format_key: str, quadratic: bool) -> bool:
        """Write the volume mesh incl. boundary-condition labels in the chosen
        format, in the background. Returns whether it started; errors are
        reported through Jobs.failed."""
        try:
            job = export.prepare_export(self.__project, _local_path(file_path),
                                        format_key, quadratic)
        except Exception as e:
            print(f"exportVolume failed: {e}")
            self.__jobs.failed.emit("Export failed", str(e))
            return False

        def done(job):
            print(f"Exported {job.path} ({job.format_key}, quadratic={job.quadratic}): "
                  + ", ".join(f"{g.name} ({len(g.triangles)})" for g in job.mesh.bc_groups))
            self.exported.emit(job.path)

        return self.__jobs.run(f"Exporting {Path(job.path).name} …",
                               lambda: export.write_export(job), done,
                               error_title="Export failed")

    # --- input components --------------------------------------------------

    @Slot(int, bool)
    def setComponentMeshed(self, index: int, meshed: bool):
        flags = self.__project.meshed_components
        if 0 <= index < len(flags) and flags[index] != meshed:
            flags[index] = meshed
            self.__components_changed()

    @Slot(bool)
    def setAllComponentsMeshed(self, meshed: bool):
        self.__project.meshed_components[:] = meshed
        self.__components_changed()

    @Slot(bool)
    def setComponentPickingEnabled(self, enabled: bool):
        """While on, clicking the surface in the view toggles whether the
        clicked component gets meshed (the Input Data tab's check boxes)."""
        enabled = bool(enabled)
        if enabled == self.__component_picking:
            return
        self.__component_picking = enabled
        self.__scene_ctrl.set_component_hover(enabled)
        if not enabled and self.__hover_part >= 0:
            self.__hover_part = -1
            self.__scene_ctrl.clear_preview()

    def face_hovered(self, face_id: int):
        """Cursor onto another surface cell (-1: off the surface): while
        component picking is on, preview the component a click would toggle."""
        if not self.__component_picking:
            return
        labels = self.__project.surface_components
        part = int(labels[face_id]) if labels is not None and 0 <= face_id < len(labels) else -1
        if part != self.__hover_part:
            self.__hover_part = part
            self.previewComponent(part)

    def face_clicked(self, face_id: int):
        """A click (not a drag) on surface cell face_id."""
        labels = self.__project.surface_components
        if not self.__component_picking or labels is None or not 0 <= face_id < len(labels):
            return
        part = int(labels[face_id])
        self.setComponentMeshed(part, not bool(self.__project.meshed_components[part]))

    @Slot(int)
    def previewComponent(self, index: int):
        """Highlight one component in the view (-1: none)."""
        labels = self.__project.surface_components
        if index < 0 or labels is None:
            self.__scene_ctrl.clear_preview()
        else:
            self.__scene_ctrl.preview_faces(np.flatnonzero(labels == index))

    def __components_changed(self):
        self.__show_unmeshed()
        self.componentsChanged.emit()

    def __show_unmeshed(self):
        p = self.__project
        self.__scene_ctrl.set_unmeshed_faces(np.flatnonzero(~p.meshed_components[p.surface_components]))
