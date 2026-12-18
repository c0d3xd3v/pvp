import numpy as np

from PySide6.QtCore import Property, Signal, Slot
from PySide6.QtCore import QObject

from pvp.visualization.vtk import vtklib as vtk
from vtkmodules.util.numpy_support import numpy_to_vtk

from pvp.visualization.vtk.ResultActor import ResultActor
from pvp.visualization.vtk.FaceSelectionActor import FaceSelectionActor
from pvp.visualization.vtk.PartitionView import PartitionView
from pvp.model.partitions import Partitions
from pvp.visualization.vtk.ClipPlane import ClipPlane
from pvp.visualization.qtquick.render_queue import RenderQueue, on_render_thread


def _triangle_polydata(vertices, triangles) -> vtk.vtkPolyData:
    points = vtk.vtkPoints()
    points.SetData(numpy_to_vtk(np.asarray(vertices, dtype=np.float64), deep=True))
    tris = np.asarray(triangles, dtype=np.int64)
    conn = np.column_stack((np.full(len(tris), 3, dtype=np.int64), tris)).ravel()
    cells = vtk.vtkCellArray()
    cells.SetCells(len(tris), numpy_to_vtk(conn, deep=True, array_type=vtk.VTK_ID_TYPE))
    polydata = vtk.vtkPolyData()
    polydata.SetPoints(points)
    polydata.SetPolys(cells)
    return polydata


# Selected tets without quality coloring: the app's teal accent, which the
# red (bad) → green (good) quality scale never uses.
_HIGHLIGHT_COLOR = (0.50, 0.80, 0.77)


def _quality_lut(lo: float, hi: float, bad_is_low: bool):
    """Red (bad) → green (good) over [lo, hi]; QualityColorBar.qml draws the
    same ramp."""
    lut = vtk.vtkLookupTable()
    lut.SetNumberOfTableValues(256)
    # hue 0 = red, 1/3 = green
    lut.SetHueRange((0.0, 0.33) if bad_is_low else (0.33, 0.0))
    lut.SetSaturationRange(0.85, 0.85)
    lut.SetValueRange(0.95, 0.95)
    lut.SetTableRange(lo, hi)
    lut.Build()
    return lut


class SceneCtrl(QObject):
    """Owns the VTK actors of the scene (surface, volume/background roles,
    result) and decides which of them the clip plane applies to.

    The boundary partitions are shown through `self.__partition_view`, the
    clip plane and its widget live in `self.__clip`.

    Public methods are called on the GUI thread but run on the render thread
    (@on_render_thread, see render_queue.py); everything VTK in here belongs
    to the render thread.
    """

    # GUI thread; QML shows the clip-plane overlay panel while this is on
    clippingEnabledChanged = Signal(bool)
    volumeShownChanged = Signal()

    def __init__(self, partitions: Partitions):
        super().__init__()
        self.__vtkitem = None
        self.__polydata = None
        self.__actor = None            # FaceSelectionActor of the surface (pre-processing)
        self.__result_actor = None
        self.__role_actors: dict[str, vtk.vtkActor] = {}
        self.__volume_ug = None
        self.__volume_clip_filter = None
        self.__clip = ClipPlane()
        self.__wireframe = False
        self.__show_volume = False     # Meshing tab: the tet mesh instead of the input surface
        self.__volume_shown = False    # the same, for QML (GUI thread)
        self.__quality_colored = False # tets colored by element quality (QualityCtrl)
        self.__volume_opacity = 1.0    # tets + their boundary; < 1 while tets are highlighted
        self.__partitions = partitions
        self._render_queue = RenderQueue()
        self.__volume_face_map = None  # input triangle per volume boundary triangle
        self.__highlight_V = self.__highlight_T = None   # highlighted tets, for hover/double-click
        self.__unmeshed_faces = np.zeros(0, dtype=np.int64)   # drawn translucent, not meshed
        self.__show_unmeshed = False   # Input Data tab only; elsewhere they are just gone
        # hover events are on while a partition is current (region preview)
        # or on the Input Data tab (component preview)
        self.__hover_partition = False
        self.__hover_components = False
        partitions.subscribe(self.__on_partitions_changed)
        self.__partition_view = PartitionView(
            partitions, self._render_queue,
            set_hover_enabled=self.__set_hover_enabled,
        )

    def set_vtk_item(self, vtkitem):
        """GUI thread. Commands posted before this run with the first frame."""
        self.__vtkitem = vtkitem
        self.__clip.attach(vtkitem)
        vtkitem.set_render_queue(self._render_queue)
        self._render_queue.set_frame_requester(vtkitem.update)

    def __set_hover_enabled(self, enabled: bool):
        self.__hover_partition = bool(enabled)
        self.__apply_hover()

    @on_render_thread
    def set_component_hover(self, enabled: bool):
        """Hover events also while the Input Data tab previews components."""
        self.__hover_components = bool(enabled)
        self.__apply_hover()

    def __apply_hover(self):
        if self.__vtkitem is not None:
            self.__vtkitem.mouse_interactor.set_hover_enabled(
                self.__hover_partition or self.__hover_components)

    def __renderer(self) -> vtk.vtkRenderer:
        return self.__vtkitem.renderer.renderer

    # --- actors ----------------------------------------------------------

    def __remove_all_actors(self):
        for actor in [self.__actor, self.__result_actor, *self.__role_actors.values()]:
            if actor is not None:
                self.__renderer().RemoveActor(actor)
        if self.__actor is not None:
            self.__renderer().RemoveActor(self.__actor.preview_actor)
        self.__role_actors.clear()
        self.__drop_highlight_picking()
        self.__volume_ug = None
        self.__volume_clip_filter = None

    def __add_role_actor(self, role: str, polydata: vtk.vtkPolyData,
                         color=(0.7, 0.7, 0.7), opacity=0.3, wireframe=True):
        if role in self.__role_actors:
            self.__renderer().RemoveActor(self.__role_actors[role])
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(polydata)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetColor(*color)
        prop.SetOpacity(opacity)
        if wireframe:
            prop.SetRepresentationToWireframe()
        self.__role_actors[role] = actor
        if self.__clip.enabled:
            mapper.AddClippingPlane(self.__clip.plane)
        self.__renderer().AddActor(actor)

    @on_render_thread
    def clear_result_actor(self):
        if self.__result_actor is not None:
            self.__renderer().RemoveActor(self.__result_actor)
            self.__result_actor = None

    def __prepare_rendering(self):
        if self.__vtkitem and self.__vtkitem.renderer and self.__polydata:
            self.__remove_all_actors()
            self.__result_actor = None
            self.__actor = FaceSelectionActor()
            self.__actor.setPolyData(self.__polydata,
                                     np.zeros(self.__polydata.GetNumberOfCells(), dtype=np.int32))
            self.__partition_view.attach(self.__actor)     # pushes the model's ids and colors
            if self.__clip.enabled:
                self.__actor.mapper.AddClippingPlane(self.__clip.plane)
            if self.__wireframe:
                self.__actor.enableEdges()
            self.__renderer().AddActor(self.__actor)
            self.__renderer().AddActor(self.__actor.preview_actor)
            self.__renderer().ResetCamera()
            self.__clip.reposition()
            # Re-assert the widget's EnabledOn state: swapping the scene's
            # actors can leave the implicit-plane widget invisible even though
            # the clip plane itself is still bound to the new mapper.
            if self.__clip.enabled:
                self.__clip.set_enabled(True)
            self.__vtkitem.setSelectableActor(self.__actor)
            self.__apply_unmeshed()
            self.__apply_visibility()

    @on_render_thread
    def add_surface_geometry(self, vertices, triangles):
        self.__polydata = _triangle_polydata(vertices, triangles)
        self.__prepare_rendering()
        return self.__polydata

    @on_render_thread
    def add_volume_geometry(self, vertices, triangles):
        self.__add_role_actor("volume", _triangle_polydata(vertices, triangles),
                              color=(0.4, 0.6, 1.0), opacity=0.25, wireframe=True)
        self.__apply_visibility()

    @on_render_thread
    def add_volume_unstructured_mesh(self, vertices, tetrahedra):
        pts = vtk.vtkPoints()
        pts.SetData(numpy_to_vtk(np.array(vertices, dtype=np.float64), deep=True))

        ug = vtk.vtkUnstructuredGrid()
        ug.SetPoints(pts)

        tets = np.array(tetrahedra, dtype=np.int64)
        npts = np.full(len(tets), 4, dtype=np.int64)
        connectivity = np.column_stack((npts, tets)).ravel()
        ca = vtk.vtkCellArray()
        ca.SetCells(len(tets), numpy_to_vtk(connectivity, deep=True, array_type=vtk.VTK_ID_TYPE))
        ug.SetCells(vtk.VTK_TETRA, ca)

        self.__volume_ug = ug
        self.__volume_clip_filter = self.__clip.volume_filter(ug)
        self.__quality_colored = False   # QualityCtrl colors again once it has the metrics

        for role in ("volume", "highlight_tets"):
            self.__remove_role_now(role)

        mapper = vtk.vtkDataSetMapper()
        if self.__clip.enabled:
            mapper.SetInputConnection(self.__volume_clip_filter.GetOutputPort())
        else:
            mapper.SetInputData(ug)
        # Push volume slightly back to avoid z-fighting with the coincident surface mesh
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(2.0, 2.0)
        mapper.SetRelativeCoincidentTopologyLineOffsetParameters(2.0, 2.0)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetColor(0.4, 0.6, 1.0)
        prop.SetOpacity(1.0)
        prop.SetEdgeVisibility(self.__wireframe)
        prop.SetEdgeColor(0.15, 0.25, 0.4)
        self.__role_actors["volume"] = actor
        self.__renderer().AddActor(actor)
        self.__apply_visibility()

    @on_render_thread
    def add_volume_surface(self, vertices, triangles, face_map):
        """Boundary of the tet mesh, colored with the partitions carried over
        from the input surface through face_map."""
        if "volume_surface" in self.__role_actors:
            self.__renderer().RemoveActor(self.__role_actors.pop("volume_surface"))
        self.__volume_face_map = np.asarray(face_map, dtype=np.int64)
        actor = FaceSelectionActor()
        actor.SetPickable(False)
        actor.setPolyData(_triangle_polydata(vertices, triangles),
                          np.zeros(len(self.__volume_face_map), dtype=np.int32))
        actor.enableEdges()
        actor.GetProperty().SetEdgeColor(0.15, 0.15, 0.15)
        actor.GetProperty().SetEdgeVisibility(self.__wireframe)
        self.__role_actors["volume_surface"] = actor
        self.__update_volume_surface_colors()
        if self.__clip.enabled:
            actor.mapper.AddClippingPlane(self.__clip.plane)
        self.__renderer().AddActor(actor)
        self.__apply_visibility()

    @on_render_thread
    def set_volume_cell_scalars(self, values, lo: float = 0.0, hi: float = 1.0,
                                bad_is_low: bool = True):
        """Color the tets by one value per tet on a red (bad) → green (good)
        scale over [lo, hi]; None = plain volume color. While colored, the
        partition-colored boundary is hidden so the outer tets show too."""
        actor = self.__role_actors.get("volume")
        ug = self.__volume_ug
        if actor is None or ug is None:
            return
        mapper = actor.GetMapper()
        if values is None or len(values) != ug.GetNumberOfCells():
            ug.GetCellData().SetScalars(None)
            mapper.ScalarVisibilityOff()
            self.__quality_colored = False
        else:
            arr = numpy_to_vtk(np.ascontiguousarray(values, dtype=np.float64), deep=True)
            arr.SetName("quality")
            ug.GetCellData().SetScalars(arr)
            ug.Modified()
            lut = _quality_lut(lo, hi, bad_is_low)
            mapper.SetLookupTable(lut)
            mapper.SetScalarRange(lo, hi)
            mapper.SetScalarModeToUseCellData()
            mapper.ScalarVisibilityOn()
            self.__quality_colored = True
        self.__apply_visibility()

    @on_render_thread
    def highlight_tets(self, vertices, tetrahedra, values=None, lo: float = 0.0,
                       hi: float = 1.0, bad_is_low: bool = True, move_clip: bool = True):
        """Draw these tets (worst first); the camera stays. With move_clip and
        the clip plane on, the cut moves so the first one sits right at it.
        With values (one per tet) they get the red → green quality colors over
        [lo, hi], otherwise the neutral highlight color, which is not on that
        scale. Hovering one outlines it, double-clicking one makes it the
        rotation center. No tets: remove the highlight."""
        V = np.asarray(vertices, dtype=np.float64)
        T = np.asarray(tetrahedra, dtype=np.int64).reshape(-1, 4)
        if len(T) == 0:
            self.__remove_role_now("highlight_tets")
            return
        faces = T[:, [[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]]].reshape(-1, 3)
        self.__add_role_actor("highlight_tets", _triangle_polydata(V, faces),
                              color=_HIGHLIGHT_COLOR, opacity=1.0, wireframe=False)
        actor = self.__role_actors["highlight_tets"]
        actor.SetPickable(False)
        prop = actor.GetProperty()
        prop.EdgeVisibilityOn()
        prop.SetLineWidth(2.0)
        mapper = actor.GetMapper()
        if values is not None and len(values) == len(T):
            arr = numpy_to_vtk(np.repeat(np.asarray(values, dtype=np.float64), 4), deep=True)
            arr.SetName("quality")
            mapper.GetInput().GetCellData().SetScalars(arr)
            mapper.SetLookupTable(_quality_lut(lo, hi, bad_is_low))
            mapper.SetScalarRange(lo, hi)
            mapper.SetScalarModeToUseCellData()
            mapper.ScalarVisibilityOn()
            prop.SetEdgeColor(0.15, 0.15, 0.15)
        else:
            mapper.ScalarVisibilityOff()
            prop.SetEdgeColor(0.1, 0.3, 0.3)
        # keep the highlight out of the volume clipping: it is meant to be
        # seen right at the cut
        mapper.RemoveAllClippingPlanes()

        self.__highlight_V, self.__highlight_T = V, T
        if self.__vtkitem is not None:
            self.__vtkitem.mouse_interactor.set_highlight(
                mapper.GetInput(), self.__on_highlight_hover, self.__highlight_center)

        if move_clip and self.__clip.enabled:
            P = V[T[0]]
            size = max(float(np.linalg.norm(P.max(axis=0) - P.min(axis=0))), 1e-12)
            # whole-tet clipping keeps cells fully on the +normal side
            n = np.asarray(self.__clip.plane.GetNormal(), dtype=np.float64)
            self.__clip.move_to(P.mean(axis=0) - n * size)
        self.__apply_visibility()

    def __highlight_center(self, tet: int):
        return self.__highlight_V[self.__highlight_T[tet]].mean(axis=0)

    def __on_highlight_hover(self, tet: int):
        """Render thread (from the interactor): outline the hovered tet."""
        self.__remove_role_now("hover_tet")
        if tet < 0 or self.__highlight_T is None or tet >= len(self.__highlight_T):
            return
        t = self.__highlight_T[tet]
        faces = t[[[0, 1, 2], [0, 1, 3], [0, 2, 3], [1, 2, 3]]]
        self.__add_role_actor("hover_tet", _triangle_polydata(self.__highlight_V, faces),
                              color=(1.0, 1.0, 1.0), opacity=1.0, wireframe=False)
        actor = self.__role_actors["hover_tet"]
        actor.SetPickable(False)
        prop = actor.GetProperty()
        prop.EdgeVisibilityOn()
        prop.SetEdgeColor(0.0, 0.0, 0.0)
        prop.SetLineWidth(3.0)
        mapper = actor.GetMapper()
        mapper.RemoveAllClippingPlanes()
        # drawn over the coincident faces of the highlight
        mapper.SetResolveCoincidentTopologyToPolygonOffset()
        mapper.SetRelativeCoincidentTopologyPolygonOffsetParameters(-4.0, -4.0)
        mapper.SetRelativeCoincidentTopologyLineOffsetParameters(-4.0, -4.0)
        actor.SetVisibility(self.__show_volume)

    def __update_volume_surface_colors(self):
        actor = self.__role_actors.get("volume_surface")
        if actor is None:
            return
        ids = self.__partitions.ids_per_cell()
        if ids is not None and len(self.__volume_face_map) and self.__volume_face_map.max() < len(ids):
            actor.set_partition_ids(ids[self.__volume_face_map])
        actor.set_partition_colors(self.__partitions.colors())

    @on_render_thread
    def __on_partitions_changed(self, _ids_changed: bool, _list_changed: bool):
        if "volume_surface" in self.__role_actors:
            self.__update_volume_surface_colors()

    @on_render_thread
    def add_background_geometry(self, mesh):
        self.__add_role_actor("background", _triangle_polydata(mesh.vertices, mesh.triangles), color=(0.2, 0.9, 0.3), opacity=0.4, wireframe=True)

    @on_render_thread
    def remove_role(self, role: str):
        self.__remove_role_now(role)

    @on_render_thread
    def set_point_mode(self, enabled: bool):
        """Left click places a point (point_picked) instead of picking a face."""
        if self.__vtkitem is not None:
            self.__vtkitem.mouse_interactor.point_mode = bool(enabled)

    @on_render_thread
    def show_sizing_points(self, points, sizes, min_radius: float):
        """A sphere per local-size point, diameter = its target edge length
        (at least 2 * min_radius so small sizes stay visible)."""
        from vtkmodules.vtkFiltersSources import vtkSphereSource   # only needed here
        P = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        if len(P) == 0:
            self.__remove_role_now("sizing_points")
            return
        pts = vtk.vtkPoints()
        pts.SetData(numpy_to_vtk(P, deep=True))
        pd = vtk.vtkPolyData()
        pd.SetPoints(pts)
        radius = np.maximum(np.asarray(sizes, dtype=np.float64) / 2, min_radius)
        scale = numpy_to_vtk(radius, deep=True)
        scale.SetName("radius")
        pd.GetPointData().SetScalars(scale)
        sphere = vtkSphereSource()
        sphere.SetRadius(1.0)
        sphere.SetThetaResolution(16)
        sphere.SetPhiResolution(12)
        glyph = vtk.vtkGlyph3D()
        glyph.SetSourceConnection(sphere.GetOutputPort())
        glyph.SetInputData(pd)
        glyph.SetScaleModeToScaleByScalar()
        glyph.SetScaleFactor(1.0)
        glyph.SetColorModeToColorByScale()
        glyph.Update()
        out = vtk.vtkPolyData()
        out.DeepCopy(glyph.GetOutput())
        out.GetPointData().SetScalars(None)
        self.__add_role_actor("sizing_points", out, color=(1.0, 0.55, 0.1),
                              opacity=0.9, wireframe=False)
        self.__role_actors["sizing_points"].SetPickable(False)

    def __remove_role_now(self, role: str):
        if role in self.__role_actors:
            self.__renderer().RemoveActor(self.__role_actors.pop(role))
        if role == "highlight_tets":
            self.__drop_highlight_picking()

    def __drop_highlight_picking(self):
        self.__highlight_V = self.__highlight_T = None
        if self.__vtkitem is not None:
            self.__vtkitem.mouse_interactor.set_highlight(None)
        if "hover_tet" in self.__role_actors:
            self.__renderer().RemoveActor(self.__role_actors.pop("hover_tet"))

    @on_render_thread
    def set_unmeshed_faces(self, face_ids):
        """Surface triangles of components that are not meshed: not drawn by
        the surface actor but as a translucent grey overlay instead, and only
        while show_unmeshed is on."""
        self.__unmeshed_faces = np.asarray(face_ids, dtype=np.int64)
        self.__apply_unmeshed()

    def __apply_unmeshed(self):
        if self.__actor is None or self.__actor.full_polydata is None:
            return
        pd = self.__actor.full_polydata
        self.__actor.set_hidden_cells(self.__unmeshed_faces)

        if "unmeshed" in self.__role_actors:
            self.__renderer().RemoveActor(self.__role_actors.pop("unmeshed"))
        if len(self.__unmeshed_faces):
            overlay = vtk.vtkPolyData()
            overlay.SetPoints(pd.GetPoints())
            tris = self.__actor._face_connectivity[self.__unmeshed_faces]
            conn = np.column_stack((np.full(len(tris), 3, dtype=np.int64), tris)).ravel()
            cells = vtk.vtkCellArray()
            cells.SetCells(len(tris), numpy_to_vtk(conn, deep=True, array_type=vtk.VTK_ID_TYPE))
            overlay.SetPolys(cells)
            self.__add_role_actor("unmeshed", overlay, color=(0.6, 0.6, 0.6),
                                  opacity=0.25, wireframe=False)
            self.__role_actors["unmeshed"].SetPickable(False)
            self.__role_actors["unmeshed"].SetVisibility(self.__show_unmeshed)

    @on_render_thread
    def show_unmeshed(self, show: bool):
        """Draw the unmeshed components' translucent overlay (Input Data tab,
        where they can be clicked back on); otherwise they are not drawn at all."""
        self.__show_unmeshed = bool(show)
        if "unmeshed" in self.__role_actors:
            self.__role_actors["unmeshed"].SetVisibility(self.__show_unmeshed)

    def __apply_visibility(self):
        """Either the input surface or, when requested and present, the volume
        with its boundary surface."""
        volume = self.__role_actors.get("volume")
        show_volume = self.__show_volume and volume is not None
        for role in ("volume", "volume_surface", "highlight_tets", "hover_tet"):
            if role in self.__role_actors:
                self.__role_actors[role].SetVisibility(show_volume)
        hidden = self.__volume_opacity <= 0.0
        for role in ("volume", "volume_surface"):
            actor = self.__role_actors.get(role)
            if actor is not None:
                actor.GetProperty().SetOpacity(self.__volume_opacity)
                if hidden:
                    actor.SetVisibility(False)
        if self.__quality_colored and "volume_surface" in self.__role_actors:
            self.__role_actors["volume_surface"].SetVisibility(False)
        if self.__actor is not None:
            self.__actor.SetVisibility(not show_volume)
            self.__actor.preview_actor.SetVisibility(not show_volume)

    @on_render_thread
    def set_volume_opacity(self, opacity: float):
        """Opacity of the tets and their boundary (0 = hidden), so the
        highlighted tets inside can be seen."""
        self.__volume_opacity = min(max(float(opacity), 0.0), 1.0)
        self.__apply_visibility()

    @Slot(bool)
    def showVolume(self, show: bool):
        """Meshing tab: show the tet mesh instead of the input surface."""
        show = bool(show)
        self.__set_show_volume(show)
        if show != self.__volume_shown:
            self.__volume_shown = show
            self.volumeShownChanged.emit()

    # The tet mesh is shown (Meshing tab), so overlays about it apply
    @Property(bool, notify=volumeShownChanged)
    def volumeShown(self) -> bool:
        return self.__volume_shown

    @on_render_thread
    def __set_show_volume(self, show: bool):
        self.__show_volume = show
        self.__apply_visibility()

    def reset_view_toggles(self):
        """Fresh file = fresh view: wireframe off, clipping off. QML recreates
        the rendering-controls Switches on every file load, so we have to
        match their default state here or the two drift apart."""
        self.__reset_view_toggles()
        self.clippingEnabledChanged.emit(False)

    @on_render_thread
    def __reset_view_toggles(self):
        self.__wireframe = False
        self.__volume_opacity = 1.0
        if self.__clip.enabled:
            self.__clip.set_enabled(False)

    def preview_faces(self, face_ids):
        self.__partition_view.preview_faces(face_ids)

    def clear_preview(self):
        self.__partition_view.clear_preview()

    @Slot(bool)
    @on_render_thread
    def toggleWireframe(self, toggle):
        """Edges of every mesh shown: input surface, tets, tet mesh boundary,
        result. Not the red tet highlight or the wireframe-only helpers
        (bounding box, sizing background)."""
        self.__wireframe = bool(toggle)
        for actor in (self.__actor, self.__result_actor):
            if actor is not None:
                actor.enableEdges() if self.__wireframe else actor.disableEdges()
        for role in ("volume", "volume_surface"):
            actor = self.__role_actors.get(role)
            # "volume" without tets is a wireframe-only actor (add_volume_geometry)
            if actor is not None and actor.GetProperty().GetRepresentationAsString() != "Wireframe":
                actor.GetProperty().SetEdgeVisibility(self.__wireframe)

    # --- results ---------------------------------------------------------

    def __prepare_result_rendering(self):
        if self.__vtkitem and self.__vtkitem.renderer and self.__polydata:
            self.__remove_all_actors()
            self.__actor = None
            self.__partition_view.detach()
            self.__result_actor = ResultActor()
            self.__result_actor.setDataset(self.__polydata)
            if self.__wireframe:
                self.__result_actor.enableEdges()
            if self.__clip.enabled:
                self.__result_actor.GetMapper().AddClippingPlane(self.__clip.plane)
            self.__renderer().AddActor(self.__result_actor)
            self.__renderer().ResetCamera()
            self.__clip.reposition()
            if self.__clip.enabled:
                self.__clip.set_enabled(True)

    @on_render_thread
    def add_result_geometry(self, data):
        self.__polydata = _triangle_polydata(data.vertices, data.triangles)
        for name, values in data.fields.items():
            vtk_array = numpy_to_vtk(np.ascontiguousarray(values), deep=True)
            vtk_array.SetName(name)
            self.__polydata.GetPointData().AddArray(vtk_array)
        self.__prepare_result_rendering()

    @on_render_thread
    def select_function(self, name):
        if self.__result_actor is not None:
            self.__result_actor.select_function(name)

    @on_render_thread
    def set_animation_time(self, t):
        if self.__result_actor is not None:
            self.__result_actor.setAnimationTime(t)
            self.__result_actor.updateAnimation()

    @on_render_thread
    def apply_vector_field_on_position(self, should_apply, scale):
        if self.__result_actor is not None:
            self.__result_actor.apply_vector_field_on_position(should_apply, scale)

    # --- clipping --------------------------------------------------------

    def __apply_clip_planes(self):
        if self.__actor:
            self.__actor.mapper.AddClippingPlane(self.__clip.plane)
        for role, actor in self.__role_actors.items():
            if role == "volume" and self.__volume_clip_filter is not None:
                # Whole-tet clipping via cell filter, not planar mapper clip
                actor.GetMapper().SetInputConnection(self.__volume_clip_filter.GetOutputPort())
            elif role not in ("highlight_tets", "hover_tet"):   # the highlight stays visible at the cut
                actor.GetMapper().AddClippingPlane(self.__clip.plane)
        if self.__result_actor:
            self.__result_actor.GetMapper().AddClippingPlane(self.__clip.plane)

    def __remove_clip_planes(self):
        if self.__actor:
            self.__actor.mapper.RemoveAllClippingPlanes()
        for role, actor in self.__role_actors.items():
            if role == "volume" and self.__volume_ug is not None:
                actor.GetMapper().SetInputData(self.__volume_ug)
            else:
                actor.GetMapper().RemoveAllClippingPlanes()
        if self.__result_actor:
            self.__result_actor.GetMapper().RemoveAllClippingPlanes()

    @Slot(bool)
    def setClippingEnabled(self, enabled: bool):
        self.__set_clipping_enabled(enabled)
        self.clippingEnabledChanged.emit(bool(enabled))

    @on_render_thread
    def __set_clipping_enabled(self, enabled: bool):
        self.__clip.set_enabled(enabled)
        if enabled:
            self.__apply_clip_planes()
        else:
            self.__remove_clip_planes()

    @Slot(str)
    @on_render_thread
    def setClipAxis(self, axis: str):
        self.__clip.set_axis(axis)
