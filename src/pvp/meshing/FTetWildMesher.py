import math
import threading

import numpy as np

from pvp.meshing.TetMesher import ParamSpec, MeshingResult, ProgressFn


class MeshingCancelled(Exception):
    """Raised by FTetWildMesher.mesh when a cancel request is honored."""


# fTetWild expresses edge length and surface tolerance relative to the input
# bbox diagonal. We expose both to the user as absolute values in model units
# (mm — the project assumes STL input is in mm) and convert here. Defaults are
# the usual relative fractions, so a fresh surface produces the same mesh as
# before this unit change.
_EDGE_DEFAULT_FRAC = 0.05
_EPS_DEFAULT_FRAC = 0.0002
_DEFAULT_STOP_ENERGY = 14.0

# Presets: (key, label, edge length and epsilon as fractions of the bbox
# diagonal, stop energy, max iterations, Netgen steps). Medium = the defaults
# of param_schema. Coarse uses fTetWild's own epsilon (0.1 %) and a looser
# quality target; Fine halves the edge length and epsilon and adds Netgen's
# optimizer, which mostly helps the worst percent of the tets.
_PRESETS = [
    ("coarse", "Coarse", 0.10,  0.001,  20.0, 80, 0),
    ("medium", "Medium", _EDGE_DEFAULT_FRAC, _EPS_DEFAULT_FRAC, _DEFAULT_STOP_ENERGY, 80, 0),
    ("fine",   "Fine",   0.025, 0.0001, _DEFAULT_STOP_ENERGY, 80, 2),
]


class FTetWildMesher:
    name = "FloatTetwild"

    def __init__(self):
        # Guards the reference to the wrapper currently running inside mesh().
        # request_cancel runs on the GUI thread; mesh() runs on the worker.
        self._cancel_lock = threading.Lock()
        self._current_wrapper = None
        # A request that came while no wrapper was running (between runs,
        # before the first one): the next _run of this job aborts at once.
        self._cancel_pending = False

    _STAGE_LABEL = {
        "preprocessing":      "Preprocessing…",
        "tetrahedralizing":   "Tetrahedralizing…",
        "inserting":          "Inserting triangles…",
        "optimizing":         "Optimizing",
        "correcting surface": "Correcting surface…",
        "smoothing boundary": "Smoothing boundary…",
        "filtering outside":  "Filtering outside…",
        "sizing field":       "Applying local sizes",
        "polishing":          "Improving tets",
        "done":               "Finishing…",
    }

    def param_schema(self, bbox_diagonal: float | None = None) -> list[ParamSpec]:
        # Fallback diagonal when no surface is loaded yet — keeps the UI
        # usable with reasonable defaults. 1000 mm matches fTetWild's internal
        # target scale.
        d = float(bbox_diagonal) if bbox_diagonal and bbox_diagonal > 0 else 1000.0
        edge_default = d * _EDGE_DEFAULT_FRAC
        eps_default = d * _EPS_DEFAULT_FRAC
        return [
            # Default 14 (user's choice, 2026-11-29). The earlier 7 was measured
            # while a fTetWild bug froze the refinement threshold at the first
            # run's value; with the fix, low targets refine heavily (4 turned a
            # unit cube into 1.4 M tets) and can drown out local sizes.
            ParamSpec("stop_energy", "Stop Energy",
                      default=_DEFAULT_STOP_ENERGY, min_value=4.0, max_value=100.0, step=1.0,
                      tooltip="Quality target of the tet optimization (worst AMIPS energy, "
                              "3 = regular tet). Lower = better tets, slower; the optimization "
                              "also stops at Max. Iterations."),
            ParamSpec("max_its", "Max. Iterations",
                      default=80, min_value=10, max_value=500, step=10,
                      tooltip="Iteration limit of the tet optimization. More iterations help "
                              "when the stop energy is not reached (see the max energy while "
                              "meshing)."),
            ParamSpec("ideal_edge_length", "Edge Length (mm)",
                      default=edge_default,
                      min_value=1e-6,
                      max_value=d,
                      step=self._nice_step(edge_default), relative_steps=True,
                      tooltip="Target edge length in model units (mm). Default = 5% of the "
                              "bbox diagonal. Mainly controls the interior; at the surface, "
                              "epsilon and geometry dominate."),
            ParamSpec("eps", "Epsilon (mm)",
                      default=eps_default,
                      min_value=1e-9,
                      max_value=d * 0.05,
                      step=self._nice_step(eps_default), relative_steps=True,
                      tooltip="Max. deviation of the new surface from the input, in mm. "
                              "Default = 0.02% of the bbox diagonal. Smaller = surface "
                              "detail is kept, but many more tets."),
            ParamSpec("netgen_steps", "Netgen Steps",
                      default=0, min_value=0, max_value=10, step=1,
                      tooltip="Afterwards, Netgen's optimizer smooths the interior nodes "
                              "and swaps faces (boundary, node count and element size stay). "
                              "Takes about a second per 100k tets. 0 = off."),
        ]

    def presets(self, bbox_diagonal: float | None = None) -> list[tuple[str, str, dict]]:
        """Complete parameter sets for the preset dropdown, scaled to the model."""
        d = float(bbox_diagonal) if bbox_diagonal and bbox_diagonal > 0 else 1000.0
        return [(key, label, {"stop_energy": stop, "max_its": its,
                              "ideal_edge_length": d * edge, "eps": d * eps,
                              "netgen_steps": netgen})
                for key, label, edge, eps, stop, its, netgen in _PRESETS]

    def mesh(self, vertices, triangles, params, progress: ProgressFn | None = None,
             sizing=None):
        """sizing: optional (vertices, tetrahedra, sizes) background mesh in
        model units — local target edge lengths (services/sizing.py)."""
        V = np.asarray(vertices, dtype=np.float64)
        F = np.asarray(triangles, dtype=np.int32)
        bbox_diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
        if bbox_diag <= 0.0:
            raise ValueError("input surface has zero extent")
        V_scaled, scale, translation = self._scale_to_box(V)

        edge_mm = float(params.get("ideal_edge_length", bbox_diag * _EDGE_DEFAULT_FRAC))
        eps_mm = float(params.get("eps", bbox_diag * _EPS_DEFAULT_FRAC))
        w = self._wrapper(float(params.get("stop_energy", _DEFAULT_STOP_ENERGY)),
                          edge_mm / bbox_diag, eps_mm / bbox_diag, progress)
        if hasattr(w, "setMaxIterations"):   # older wrapper builds lack these
            w.setMaxIterations(int(round(params.get("max_its", 80))))
            # Post-filter passes: no measurable gain in tests, so not in the UI
            w.setPostPasses(int(round(params.get("post_passes", 0))))
        if sizing is not None:
            BV, BT, sizes = sizing
            # Same transform as the input
            w.setSizingField((np.asarray(BV, dtype=np.float64) - translation) * scale,
                             np.asarray(BT, dtype=np.int32),
                             np.asarray(sizes, dtype=np.float64) * scale)

        tris, tets, nods = self._run(w, lambda: w.loadMeshGeometry(V_scaled, F))
        nods_out = np.asarray(nods, dtype=np.float64) / scale + translation
        stats = dict(w.getRunStats()) if hasattr(w, "getRunStats") else {}
        return MeshingResult(
            vertices=nods_out,
            triangles=np.asarray(tris, dtype=np.int32),
            tetrahedra=np.asarray(tets, dtype=np.int32),
            runs=[stats] if stats else [],
        )

    @staticmethod
    def run_summary(runs: list) -> str:
        """Why the optimization stopped, per run, for the status line.
        fTetWild ends at the stop energy, at max iterations, or earlier when
        the worst and mean energy stopped improving — then the settings
        seem ignored, so say which one it was."""
        lines = []
        for i, s in enumerate(runs):
            reason = s.get("stop_reason")
            if not reason:
                continue
            its, target = int(s.get("iterations", 0)), float(s.get("stop_energy", 0))
            energy = float(s.get("max_energy", math.nan))
            if reason == "stop_energy":
                text = f"quality target {target:g} reached after {its} iterations"
            elif reason == "stalled":
                text = (f"stopped after {its} iterations, no further improvement "
                        f"(max energy {energy:.3g}, target {target:g})")
            elif reason == "max_its":
                text = (f"iteration limit {int(s.get('max_iterations', its))} reached "
                        f"(max energy {energy:.3g}, target {target:g})")
            else:
                text = f"stopped after {its} iterations ({reason})"
            kept = float(s.get("kept_max_energy", math.nan))
            if math.isfinite(kept) and kept > 0:
                text += f"; worst tet of the result {kept:.3g}"
            lines.append((f"Part {i + 1}: " if len(runs) > 1 else "") + text)
        return "\n".join(lines)

    def mesh_embedded(self, vertices, triangles, tags, edge_length: float,
                      progress: ProgressFn | None = None):
        """Tetrahedralize everything inside fTetWild's box around the input
        (no inside/outside filtering), with the input surfaces embedded.
        tags: int >= 1 per triangle. Returns (nodes, tets, {tag: faces}) in
        model units, faces as indices into nodes."""
        V = np.asarray(vertices, dtype=np.float64)
        F = np.asarray(triangles, dtype=np.int32)
        tags = np.asarray(tags, dtype=np.int32)
        bbox_diag = float(np.linalg.norm(V.max(axis=0) - V.min(axis=0)))
        if bbox_diag <= 0.0:
            raise ValueError("input surface has zero extent")
        V_scaled, scale, translation = self._scale_to_box(V)
        # Surface accuracy only needs to carry the field: a fraction of the
        # edge length, not the fine default epsilon
        w = self._wrapper(10.0, edge_length / bbox_diag, 0.1 * edge_length / bbox_diag, progress)
        w.setDisableFiltering(True)
        w.setSkipSimplify(True)
        _, tets, nods = self._run(w, lambda: w.loadMeshGeometry(V_scaled, F, tags))
        faces = {int(t): np.asarray(w.getTaggedFaces(int(t)), dtype=np.int64)
                 for t in np.unique(tags)}
        nods_out = np.asarray(nods, dtype=np.float64) / scale + translation
        return nods_out, np.asarray(tets, dtype=np.int64), faces

    def _wrapper(self, stop_energy, edge_rel, eps_rel, progress):
        # Import here so the app runs even if the wrapper isn't built yet
        import pyFloatTetwildWrapper as pyftw
        w = pyftw.FTetWildWrapper(stop_energy=stop_energy, ideal_edge_length_rel=edge_rel,
                                  eps_rel=eps_rel)
        if progress is not None:
            def _bridge(stage: str, it: int, total: int,
                        max_energy: float, v_num: int, t_num: int):
                label = self._STAGE_LABEL.get(stage, stage)
                if stage in ("optimizing", "polishing") and total > 0:
                    label = f"{label} ({it}/{total})"
                    frac = it / total
                else:
                    frac = math.nan
                try:
                    progress(label, frac, max_energy, v_num, t_num)
                except Exception:
                    pass
            # setProgressCallback exists on patched wrappers only; fall back
            # silently if someone runs an older build.
            if hasattr(w, "setProgressCallback"):
                w.setProgressCallback(_bridge)
        return w

    def _run(self, w, load):
        """load(), tetrahedralize, return (tris, tets, nodes); cancellable."""
        import pyFloatTetwildWrapper as pyftw
        with self._cancel_lock:
            if self._cancel_pending:
                raise MeshingCancelled()
            self._current_wrapper = w
        try:
            load()
            w.tetrahedralize()
            return w.getSurfaceIndices()
        except pyftw.Cancelled:
            # fTetWild/TBB stacks are not exception-safe, so the wrapper may
            # hold half-built state. Dropping our only reference lets Python
            # tear it down after we unwind.
            raise MeshingCancelled()
        finally:
            with self._cancel_lock:
                self._current_wrapper = None

    def reset_cancel(self):
        """Forget an earlier request; call before starting a job."""
        with self._cancel_lock:
            self._cancel_pending = False

    def request_cancel(self) -> bool:
        """Abort the running mesh() call at its next cancel checkpoint (inside
        fTetWild's loops, well under a second), or the next one this job
        starts. Safe to call from any thread."""
        with self._cancel_lock:
            self._cancel_pending = True
            w = self._current_wrapper
        if w is None:
            return False
        try:
            w.requestCancel()
        except Exception:
            return False
        return True

    @staticmethod
    def _nice_step(x: float) -> float:
        """Round-ish step size one order of magnitude below x, so the UI
        spinner moves in sensible increments regardless of mesh scale."""
        if x <= 0:
            return 0.001
        return 10 ** math.floor(math.log10(x) - 1)

    @staticmethod
    def _scale_to_box(V, target_size: float = 1000.0):
        """FTetWild's tolerances behave best when the mesh sits in a well-scaled
        bounding box (~1000 units). Scale before, invert after."""
        bb_min = V.min(axis=0)
        bb_max = V.max(axis=0)
        max_extent = float((bb_max - bb_min).max())
        scale = target_size / max_extent
        return (V - bb_min) * scale, scale, bb_min
