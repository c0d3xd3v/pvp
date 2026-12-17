"""Element quality of the current tet mesh for the Meshing tab: summary,
histogram, coloring by quality, jump to the worst tets.

The metrics are computed on a worker thread whenever the volume changes
(services/quality.py, ~1 s per million tets); a result that arrives for a
volume that has been replaced meanwhile is dropped.
"""
import threading

import numpy as np
from PySide6.QtCore import Property, QObject, Qt, Signal, Slot

from pvp.model.project import Project
from pvp.services import quality

_BINS = 20
_WORST_COUNT = 10


class QualityCtrl(QObject):
    metricsChanged = Signal()              # available / computing / values
    measureChanged = Signal()
    colorChanged = Signal()
    summaryChanged = Signal()              # summary / histogram (metrics or measure)
    worstOpacityChanged = Signal()
    __computed = Signal(object, object)    # worker -> GUI thread: volume, metrics

    def __init__(self, project: Project, preproc_ctrl, scene_ctrl=None):
        super().__init__()
        self.__project = project
        self.__scene_ctrl = scene_ctrl
        self.__volume = None        # volume the metrics belong to (or are computed for)
        self.__metrics = None
        self.__summary = None
        self.__computing = False
        self.__measure = "min_dihedral"
        self.__color = False
        self.__showing_worst = False
        # mesh opacity while the worst tets are shown, so the inner ones are seen
        self.__worst_opacity = 0.15
        self.__computed.connect(self.__on_computed, Qt.QueuedConnection)
        self.metricsChanged.connect(self.summaryChanged)
        self.measureChanged.connect(self.summaryChanged)
        preproc_ctrl.sessionChanged.connect(self.__on_session_changed)

    # --- properties ----------------------------------------------------------

    @Property(bool, notify=metricsChanged)
    def available(self) -> bool:
        return self.__metrics is not None

    @Property(bool, notify=metricsChanged)
    def computing(self) -> bool:
        return self.__computing

    @Property('QVariantList', constant=True)
    def measures(self) -> list:
        """[{name, label}] in display order."""
        return [{"name": k, "label": v["label"]} for k, v in quality.MEASURES.items()]

    def __get_measure(self) -> str:
        return self.__measure

    def __set_measure(self, name: str):
        if name in quality.MEASURES and name != self.__measure:
            self.__measure = name
            self.__apply_coloring()
            self.measureChanged.emit()

    measure = Property(str, __get_measure, __set_measure, notify=measureChanged)

    @Property('QVariantMap', notify=summaryChanged)
    def summary(self) -> dict:
        """tets, inverted, and for the current measure: min, max, mean,
        median, p01 (1 % worst), worst, poor, poorLimit ("< 5" etc.)."""
        if self.__summary is None:
            return {}
        s = dict(self.__summary.get(self.__measure) or {})
        op, limit = quality.POOR[self.__measure]
        s.update(tets=self.__summary["tets"], inverted=self.__summary["inverted"],
                 poorLimit=f"{op} {limit:g}")
        return s

    @Property('QVariantList', notify=summaryChanged)
    def histogram(self) -> list:
        """[{lo, hi, count, fraction (of the largest bin), poor}] per bin."""
        if self.__metrics is None:
            return []
        counts, edges = quality.histogram(self.__measure, self.__metrics[self.__measure], _BINS)
        top = max(int(counts.max()), 1)
        mids = (edges[:-1] + edges[1:]) / 2
        poor = quality.poor_mask(self.__measure, mids)
        return [{"lo": float(edges[i]), "hi": float(edges[i + 1]), "count": int(counts[i]),
                 "fraction": float(counts[i] / top), "poor": bool(poor[i])}
                for i in range(len(counts))]

    def __get_color(self) -> bool:
        return self.__color

    def __set_color(self, on: bool):
        on = bool(on)
        if on != self.__color:
            self.__color = on
            self.__apply_coloring()
            self.colorChanged.emit()

    # Color the tets by the current measure instead of the plain volume color
    colorByQuality = Property(bool, __get_color, __set_color, notify=colorChanged)

    def __get_worst_opacity(self) -> float:
        return self.__worst_opacity

    def __set_worst_opacity(self, value: float):
        value = min(max(float(value), 0.0), 1.0)
        if value != self.__worst_opacity:
            self.__worst_opacity = value
            if self.__showing_worst and self.__scene_ctrl is not None:
                self.__scene_ctrl.set_volume_opacity(value)
            self.worstOpacityChanged.emit()

    # Opacity of the mesh around the highlighted worst tets (0 = hidden)
    worstOpacity = Property(float, __get_worst_opacity, __set_worst_opacity,
                            notify=worstOpacityChanged)

    @Slot()
    def showWorst(self):
        """Highlight the worst tets of the current measure and move the clip
        plane so the worst one sits right at the cut."""
        if self.__metrics is None or self.__scene_ctrl is None:
            return
        v = self.__project.volume
        order = quality.worst_order(self.__measure, self.__metrics[self.__measure])
        worst = np.asarray(v.tetrahedra)[order[:_WORST_COUNT]]
        self.__scene_ctrl.show_worst_tets(np.asarray(v.vertices), worst)
        self.__showing_worst = True
        self.__scene_ctrl.set_volume_opacity(self.__worst_opacity)

    @Slot()
    def clearWorst(self):
        self.__showing_worst = False
        if self.__scene_ctrl is not None:
            self.__scene_ctrl.remove_role("worst_tets")
            self.__scene_ctrl.set_volume_opacity(1.0)

    # --- internals ---------------------------------------------------------------

    def __on_session_changed(self):
        v = self.__project.volume
        if v is self.__volume:
            return
        self.__volume = v
        self.__metrics = self.__summary = None
        if v is None or not v.has_tetrahedra:
            self.__computing = False
            self.metricsChanged.emit()
            return
        self.__computing = True
        self.metricsChanged.emit()
        V, T = np.asarray(v.vertices), np.asarray(v.tetrahedra)

        def work():
            try:
                m = quality.tet_metrics(V, T)
            except Exception as e:   # never leave "computing" hanging
                print(f"Mesh quality failed: {e}")
                m = None
            try:
                self.__computed.emit(v, m)
            except RuntimeError:
                pass   # app quit meanwhile

        threading.Thread(target=work, name="mesh quality", daemon=True).start()

    @Slot(object, object)
    def __on_computed(self, volume, metrics):
        if volume is not self.__volume:
            return   # stale: the volume was replaced while computing
        self.__computing = False
        self.__metrics = metrics
        self.__summary = quality.summary(metrics) if metrics is not None else None
        self.__apply_coloring()
        self.metricsChanged.emit()

    def __apply_coloring(self):
        if self.__scene_ctrl is None:
            return
        if self.__color and self.__metrics is not None:
            spec = quality.MEASURES[self.__measure]
            lo, hi = spec["range"]
            self.__scene_ctrl.set_volume_cell_scalars(
                np.asarray(self.__metrics[self.__measure], dtype=np.float64), lo, hi,
                bad_is_low=spec["worst"] == "asc")
        else:
            self.__scene_ctrl.set_volume_cell_scalars(None)

    def wait_idle(self, timeout: float = 30.0):
        """Tests: process events until the metrics are in."""
        import time
        from PySide6.QtCore import QCoreApplication
        end = time.monotonic() + timeout
        while self.__computing and time.monotonic() < end:
            QCoreApplication.processEvents()
            time.sleep(0.005)
