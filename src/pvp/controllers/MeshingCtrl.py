import itertools
import traceback

import numpy as np
from PySide6.QtCore import Property, Slot, Signal, QObject, QThread

from pvp.controllers.list_models import RowListModel
from pvp.fileio.formats import CAD_EXTS
from pvp.meshing.FTetWildMesher import FTetWildMesher, MeshingCancelled
from pvp.meshing import netgen_stop
from pvp.meshing.NetgenCadMesher import NetgenCadMesher
from pvp.model.project import Project
from pvp.services import cad_input, multibody
from pvp.services.sizing import MIN_GROWTH, SizingPoint

# Default size of a new local-size point, relative to the global edge length
_NEW_POINT_SIZE_FRAC = 0.25


class _SizingJob:
    """What the worker needs for the local sizes: the points, the box, and
    the cached background mesh if it still fits (key)."""
    def __init__(self, points, growth, box, background, key):
        self.points, self.growth, self.box = points, growth, box
        self.background, self.key = background, key


class _MeshingWorker(QObject):
    """Runs on a background QThread. Owns no VTK/GUI state."""
    finished = Signal(bool, object)   # success, (MeshingResult, face map, regions) or None
    # stage label, fraction (NaN = indeterminate), max_energy (NaN outside the
    # optimization loop), v_num, t_num (-1 outside the optimization loop)
    progress = Signal(str, float, float, int, int)
    backgroundBuilt = Signal(object, object)   # BackgroundMesh, its cache key

    def __init__(self, mesher, surface, bodies, params, mode, sizing_job=None, cad=None):
        """surface: the input surface; bodies: [(component label, its
        triangles)] that get meshed; mode: see services/multibody.py;
        sizing_job: local sizes (_SizingJob) or None; cad: STEP/IGES input,
        (file name, file bytes, component per triangle, CAD face per
        triangle): a CAD mesher meshes the file, a surface mesher a fine
        surface mesh of it (services/cad_input.py)."""
        super().__init__()
        self.__cad = cad
        self.__mesher = mesher
        self.__surface = surface
        self.__bodies = bodies
        self.__params = params
        self.__mode = mode
        self.__sizing_job = sizing_job
        self.cancel_requested = False   # set from the GUI thread, polled between runs

    def __sizing_field(self):
        """(vertices, tets, sizes) of the background mesh, or None."""
        from pvp.services import sizing
        job = self.__sizing_job
        if job is None or not job.points:
            return None
        nan = float("nan")
        bg = job.background
        if bg is None:
            self.progress.emit("Background mesh…", nan, nan, -1, -1)
            SV, SF = self.__surface.vertices, self.__surface.triangles
            faces = np.concatenate([f for _, f in self.__bodies])
            bg = sizing.build_background_mesh(self.__mesher, SV, SF[faces], job.box)
            self.backgroundBuilt.emit(bg, job.key)
        if self.cancel_requested:
            raise MeshingCancelled()
        self.progress.emit("Sizing field…", nan, nan, -1, -1)
        h_global = float(self.__params.get("ideal_edge_length", 0.0))
        if h_global <= 0:
            return None
        h = sizing.sizing_field(bg, job.points, h_global, job.growth)
        return bg.vertices, bg.tetrahedra, h

    def __mesh_cad(self):
        name, data, components, cad_faces = self.__cad
        job = self.__sizing_job
        points = [(p.position, p.size) for p in job.points] if job is not None else []
        return self.__mesher.mesh_cad(
            name, data, self.__surface.vertices, self.__surface.triangles, components,
            cad_faces, self.__bodies, self.__params, self.__mode,
            progress=self.progress.emit, sizing_points=points)

    @Slot()
    def run(self):
        try:
            if getattr(self.__mesher, "needs_cad", False):
                self.finished.emit(True, self.__mesh_cad())
                return
            field = self.__sizing_field()
            if self.__cad is not None:
                name, data, components, cad_faces = self.__cad
                self.finished.emit(True, cad_input.mesh_fine(
                    self.__mesher, name, data, self.__surface.vertices,
                    self.__surface.triangles, components, cad_faces, self.__bodies,
                    self.__params, self.__mode,
                    self.__params.get(cad_input.ACCURACY.name, cad_input.ACCURACY.default),
                    progress=self.progress.emit, cancelled=lambda: self.cancel_requested,
                    sizing=field))
                return
            result = multibody.mesh_bodies(
                self.__mesher, self.__surface.vertices, self.__surface.triangles,
                self.__bodies, self.__params, self.__mode,
                progress=self.progress.emit, cancelled=lambda: self.cancel_requested,
                sizing=field)
            self.finished.emit(True, result)
        except MeshingCancelled:
            print("Meshing cancelled by user")
            self.finished.emit(False, None)
        except Exception as e:
            if self.cancel_requested:
                # a stopped Netgen run fails with its own error (e.g. no
                # surface triangles); that is the cancel, not a failure
                print(f"Meshing cancelled by user ({e})")
                self.finished.emit(False, None)
                return
            print(f"Meshing failed: {e}")
            traceback.print_exc()
            self.finished.emit(False, None)


class MeshingCtrl(QObject):
    meshingStarted  = Signal()
    meshingFinished = Signal(bool)        # True = success, False = failure
    # stage label, fraction (NaN = indeterminate), max_energy (NaN outside
    # optimization), v_num, t_num (-1 outside optimization)
    progressChanged = Signal(str, float, float, int, int)
    runningChanged  = Signal()
    mesherChanged   = Signal()
    schemaChanged   = Signal()
    meshModeChanged = Signal()
    sizingGrowthChanged = Signal()
    sizingSizeChanged = Signal()
    pointPlacingChanged = Signal()
    runSummaryChanged = Signal()

    def __init__(self, project: Project, preproc_ctrl, scene_ctrl=None):
        super().__init__()
        self.__scene_ctrl = scene_ctrl
        self.__point_placing = False
        self.__point_keys = itertools.count(1)
        self.__keys: list[int] = []     # model key per sizing point (stable rows)
        self.__sizing_model = RowListModel(["key", "x", "y", "z", "size"], key="key", parent=self)
        self.__meshers = {m.name: m for m in [FTetWildMesher(), NetgenCadMesher()]}
        self.__mesher = next(iter(self.__meshers))
        self.__project = project
        self.__preproc_ctrl = preproc_ctrl
        self.__thread: QThread | None = None
        self.__worker: _MeshingWorker | None = None
        self.__meshed_surface = None    # input surface of the running job
        self.__run_summary = ""
        # Absolute-unit defaults depend on the surface, the mode on the project
        preproc_ctrl.sessionChanged.connect(self.schemaChanged)
        preproc_ctrl.sessionChanged.connect(self.meshModeChanged)
        preproc_ctrl.sessionChanged.connect(self.__on_session_changed)
        self.mesherChanged.connect(self.schemaChanged)
        self.__available = self.__available_meshers()
        self.__mesher_surface = None    # input the mesher was chosen for

    @Slot(float, float, float)
    def point_picked(self, x: float, y: float, z: float):
        """A click on the surface while placing points (VTK interactor)."""
        if self.__point_placing:
            self.addSizingPoint(x, y, z, 0.0)

    # --- properties ----------------------------------------------------------

    def __has_cad(self) -> bool:
        p = self.__project
        return (p.surface is not None and p.surface_cad_faces is not None
                and p.source_bytes is not None
                and p.source_name.lower().endswith(CAD_EXTS))

    def __available_meshers(self) -> list:
        """Meshers that can mesh the current input: the CAD ones only when
        the source file is a STEP/IGES file."""
        return [name for name, m in self.__meshers.items()
                if not getattr(m, "needs_cad", False) or self.__has_cad()]

    @Property('QVariantList', notify=mesherChanged)
    def meshers(self) -> list:
        return list(self.__available)

    def __get_mesher(self) -> str:
        return self.__mesher

    def __set_mesher(self, name: str):
        if name in self.__available and name != self.__mesher:
            self.__mesher = name
            self.mesherChanged.emit()

    mesher = Property(str, __get_mesher, __set_mesher, notify=mesherChanged)

    @Property(bool, notify=mesherChanged)
    def usesSizingGrowth(self) -> bool:
        """Whether the current mesher uses sizingGrowth (Netgen grades the
        local sizes with its own grading parameter)."""
        return not getattr(self.__meshers.get(self.__mesher), "needs_cad", False)

    @Property('QVariantList', notify=schemaChanged)
    def schema(self) -> list:
        """Parameters of the current mesher: name, label, default (the last
        run's value on this project, else relative to the model size), min,
        max, step, tooltip."""
        return self.__schema(self.__mesher)

    def __get_mesh_mode(self) -> str:
        return self.__project.mesh_mode

    def __set_mesh_mode(self, mode: str):
        if mode in multibody.MESH_MODES and mode != self.__project.mesh_mode:
            self.__project.mesh_mode = mode
            self.meshModeChanged.emit()

    # How several checked components are meshed (services/multibody.py)
    meshMode = Property(str, __get_mesh_mode, __set_mesh_mode, notify=meshModeChanged)

    @Property(bool, notify=runningChanged)
    def running(self) -> bool:
        return self.__thread is not None

    # --- local sizes -----------------------------------------------------------

    @Property(QObject, constant=True)
    def sizingPoints(self):
        """Rows: key, x, y, z, size (mm)."""
        return self.__sizing_model

    def __get_sizing_growth(self) -> float:
        return self.__project.sizing_growth

    def __set_sizing_growth(self, g: float):
        g = max(float(g), MIN_GROWTH)
        if g != self.__project.sizing_growth:
            self.__project.sizing_growth = g
            self.sizingGrowthChanged.emit()

    # How fast the size grows away from a point: h = h_point + (g - 1) * distance
    sizingGrowth = Property(float, __get_sizing_growth, __set_sizing_growth,
                            notify=sizingGrowthChanged)

    def __get_point_placing(self) -> bool:
        return self.__point_placing

    def __set_point_placing(self, on: bool):
        on = bool(on)
        if on != self.__point_placing:
            self.__point_placing = on
            if self.__scene_ctrl is not None:
                self.__scene_ctrl.set_point_mode(on)
            self.pointPlacingChanged.emit()

    # While on, a left click on the surface adds a local-size point
    pointPlacing = Property(bool, __get_point_placing, __set_point_placing,
                            notify=pointPlacingChanged)

    def __global_edge_length(self) -> float:
        for p in self.__schema(self.__mesher):
            if p["name"] == "ideal_edge_length":
                return float(p["default"])
        return 1.0

    @Slot(float, float, float, float)
    def addSizingPoint(self, x: float, y: float, z: float, size: float):
        """size <= 0: the size of the last point (one size for all is the
        common case), for the first a quarter of the global edge length."""
        if self.__project.surface is None:
            return
        pts = self.__project.sizing_points
        if size <= 0:
            size = pts[-1].size if pts else self.__global_edge_length() * _NEW_POINT_SIZE_FRAC
        self.__project.sizing_points.append(SizingPoint(np.array([x, y, z], dtype=np.float64),
                                                        float(size)))
        self.__keys.append(next(self.__point_keys))
        self.__sizing_changed()

    @Slot(int, float)
    def setSizingPointSize(self, row: int, size: float):
        pts = self.__project.sizing_points
        if 0 <= row < len(pts) and size > 0 and size != pts[row].size:
            pts[row].size = float(size)
            self.__sizing_changed()

    @Slot(float)
    def setAllSizingPointSizes(self, size: float):
        pts = self.__project.sizing_points
        if size > 0 and any(p.size != size for p in pts):
            for p in pts:
                p.size = float(size)
            self.__sizing_changed()

    @Property(float, notify=sizingSizeChanged)
    def sizingPointsSize(self) -> float:
        """The size of all points (the smallest while they differ), 0 without points."""
        return min((p.size for p in self.__project.sizing_points), default=0.0)

    @Property(bool, notify=sizingSizeChanged)
    def sizingPointsUniform(self) -> bool:
        return len({p.size for p in self.__project.sizing_points}) <= 1

    @Slot(int)
    def removeSizingPoint(self, row: int):
        pts = self.__project.sizing_points
        if 0 <= row < len(pts):
            del pts[row]
            del self.__keys[row]
            self.__sizing_changed()

    @Slot()
    def clearSizingPoints(self):
        self.__project.sizing_points.clear()
        self.__keys.clear()
        self.__sizing_changed()

    def __on_session_changed(self):
        # Mesher for the new input: the one of the last run on it (project
        # file), else Netgen on CAD input and fTetWild on triangles
        # (only for new input: other session changes keep the user's choice)
        available = self.__available_meshers()
        name = self.__mesher
        if self.__project.surface is not self.__mesher_surface or name not in available:
            self.__mesher_surface = self.__project.surface
            last = self.__project.mesher_name
            cad = [n for n in available if getattr(self.__meshers[n], "needs_cad", False)]
            name = last if last in available else cad[0] if cad else available[0]
        if name != self.__mesher or available != self.__available:
            self.__available, self.__mesher = available, name
            self.mesherChanged.emit()
        # New input or loaded project: other points (keys restart per session)
        if len(self.__keys) != len(self.__project.sizing_points):
            self.__keys = [next(self.__point_keys) for _ in self.__project.sizing_points]
        self.__sizing_changed()

    def __sizing_changed(self):
        pts = self.__project.sizing_points
        self.__sizing_model.set_rows([
            {"key": k, "x": float(p.position[0]), "y": float(p.position[1]),
             "z": float(p.position[2]), "size": float(p.size)}
            for k, p in zip(self.__keys, pts)])
        self.sizingSizeChanged.emit()
        if self.__scene_ctrl is not None:
            surface = self.__project.surface
            diag = surface.bbox_diagonal() if surface is not None else 1.0
            self.__scene_ctrl.show_sizing_points(
                np.array([p.position for p in pts]).reshape(-1, 3),
                np.array([p.size for p in pts]), 0.01 * diag)

    def __sizing_job(self, project, bodies):
        if not project.sizing_points:
            return None
        from pvp.geometry.bounding_box import bounding_box_mesh
        if project.background is None:
            project.background = bounding_box_mesh(project.surface.vertices)
        faces = np.concatenate([f for _, f in bodies])
        key = (id(project.surface), hash(faces.tobytes()),
               hash(np.asarray(project.background.vertices).tobytes()))
        cached = project.sizing_background if project.sizing_background_key == key else None
        points = [SizingPoint(p.position.copy(), p.size) for p in project.sizing_points]
        return _SizingJob(points, project.sizing_growth, project.background, cached, key)

    @Slot(object, object)
    def __on_background_built(self, background, key):
        # GUI thread; only cache it if the input is still the same
        if key[0] == id(self.__project.surface):
            self.__project.sizing_background = background
            self.__project.sizing_background_key = key

    def __schema(self, mesher_name: str) -> list:
        m = self.__meshers.get(mesher_name)
        if not m:
            return []
        project = self.__project
        # Absolute-unit parameters get defaults relative to the model size
        bbox_diag = project.surface.bbox_diagonal() if project.surface is not None else 0.0
        # Prefill with the parameters of the last run on this geometry (also
        # restored from a project file), else the mesher's defaults.
        last = project.mesher_params if project.mesher_name == mesher_name else {}
        specs = m.param_schema(bbox_diag or None)
        if not getattr(m, "needs_cad", False) and self.__has_cad():
            specs = specs + [cad_input.ACCURACY]     # fine surface of the STEP/IGES input
        return [{
            "name":    p.name,
            "label":   p.label,
            "default": last.get(p.name, p.default),
            "min":     p.min_value,
            "max":     p.max_value,
            "step":    p.step,
            "relative": p.relative_steps,
            "tooltip": p.tooltip,
        } for p in specs]

    @Property('QVariantList', notify=schemaChanged)
    def presets(self) -> list:
        """[{key, label, values}] of the current mesher, scaled to the input
        surface; empty if the mesher has none."""
        m = self.__meshers.get(self.__mesher)
        if not hasattr(m, "presets"):
            return []
        surface = self.__project.surface
        bbox_diag = surface.bbox_diagonal() if surface is not None else 0.0
        return [{"key": k, "label": label, "values": values}
                for k, label, values in m.presets(bbox_diag or None)]

    # --- running ---------------------------------------------------------------

    @Slot('QVariantMap', result=bool)
    def runMesher(self, params) -> bool:
        """Mesh the checked components with the current mesher and meshMode."""
        if self.__thread is not None:
            print("Meshing: already running")
            return False

        mesher_name, mode = self.__mesher, self.__project.mesh_mode
        m = self.__meshers.get(mesher_name)
        if m is None:
            return False
        # Always the input surface (its checked components); a previous
        # result is replaced
        surface = self.__project.surface
        if surface is None:
            print("Meshing: no input data loaded")
            return False
        project = self.__project
        bodies = multibody.body_faces(project.surface_components, project.meshed_components)
        if not bodies:
            print("Meshing: no component selected")
            return False
        if mode not in multibody.MESH_MODES:
            mode = multibody.CONFORMING

        cad = None
        if self.__has_cad():
            cad = (project.source_name, project.source_bytes,
                   project.surface_components.copy(), project.surface_cad_faces.copy())
        if getattr(m, "needs_cad", False):
            if cad is None:
                print("Meshing: no CAD geometry for this input")
                return False
            sizing_job = None
            if project.sizing_points:
                sizing_job = _SizingJob([SizingPoint(p.position.copy(), p.size)
                                         for p in project.sizing_points],
                                        project.sizing_growth, None, None, None)
        else:
            sizing_job = self.__sizing_job(project, bodies)

        param_dict = {k: float(v) for k, v in dict(params).items()}
        print(f"Meshing: {mesher_name} params={param_dict} bodies={len(bodies)} mode={mode}")
        project.mesher_name = mesher_name
        project.mesher_params = dict(param_dict)
        project.mesh_mode = mode
        self.__meshed_surface = surface

        # a cancel of the previous job must not abort this one; only now, so
        # that one clicked while this job starts up is not lost
        for other in self.__meshers.values():
            if hasattr(other, "reset_cancel"):
                other.reset_cancel()
        netgen_stop.set_terminate(False)
        self.__thread = QThread()
        self.__worker = _MeshingWorker(m, surface, bodies, param_dict, mode, sizing_job, cad)
        self.__worker.backgroundBuilt.connect(self.__on_background_built)
        self.__worker.moveToThread(self.__thread)

        # Wiring — Qt manages cleanup via deleteLater so we never block GUI thread.
        self.__thread.started.connect(self.__worker.run)
        self.__worker.finished.connect(self.__on_worker_finished)          # GUI-thread
        self.__worker.finished.connect(self.__thread.quit)                 # bg-thread
        self.__worker.finished.connect(self.__worker.deleteLater)
        self.__worker.progress.connect(self.progressChanged)               # auto-queued → GUI
        self.__thread.finished.connect(self.__thread.deleteLater)
        # When the C++ QThread object is destroyed, forget our reference
        self.__thread.destroyed.connect(self.__on_thread_destroyed)

        self.meshingStarted.emit()
        self.runningChanged.emit()
        self.__thread.start()
        return True

    @Property(str, notify=runSummaryChanged)
    def runSummary(self) -> str:
        """How the last successful run ended (why the optimization stopped),
        empty if the mesher doesn't tell."""
        return self.__run_summary

    @Slot(bool, object)
    def __on_worker_finished(self, success: bool, result):
        # Runs on GUI thread (worker.finished → auto-queued).
        netgen_stop.set_terminate(False)   # a cancel must not stop later Netgen calls
        summary = ""
        if success and result is not None:
            m = self.__meshers.get(self.__mesher)
            if hasattr(m, "run_summary"):
                summary = m.run_summary(result[0].runs)
            if summary:
                print(f"Meshing: {summary}")
            if self.__project.surface is self.__meshed_surface:
                self.__preproc_ctrl.take_mesh_result(*result)
            else:   # another file was opened meanwhile
                print("Meshing: input changed while meshing, result discarded")
                success = False
        self.__meshed_surface = None
        if summary != self.__run_summary:
            self.__run_summary = summary
            self.runSummaryChanged.emit()
        self.meshingFinished.emit(success)
        # No explicit cleanup — Qt handles it via the deleteLater chain above.

    @Slot()
    def __on_thread_destroyed(self):
        self.__thread = None
        self.__worker = None
        self.runningChanged.emit()

    @Slot(result=bool)
    def cancelMesher(self) -> bool:
        """Cooperative cancel of the currently running mesher: the mesher
        raises MeshingCancelled at its next checkpoint and the worker's
        exception path drives the normal cleanup via the finished signal.

        fTetWild checks between single collapses/splits/swaps/insertions, so
        it stops within a fraction of a second (the Delaunay step and the
        final inside/outside filter run uninterrupted); Netgen through its
        terminate flag (meshing/netgen_stop.py), as fast. Older
        implementations used QThread.terminate(), which crashed the process
        when it fired while fTetWild / TBB held locks.
        """
        if self.__thread is None:
            return False
        if self.__worker is not None:
            self.__worker.cancel_requested = True
        # Netgen (CAD mesher, the CAD surface mesh before fTetWild, Netgen
        # Steps) stops through its own flag
        netgen_stop.set_terminate(True)
        for m in self.__meshers.values():
            # Each mesher ignores the request when it isn't the one running.
            try:
                m.request_cancel()
            except AttributeError:
                pass
        return True
