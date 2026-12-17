"""Netgen on the CAD geometry (STEP/IGES input).

Unlike fTetWild, which rebuilds a mesh from the imported triangles within a
tolerance, Netgen meshes the B-rep itself: CAD edges first, then the faces,
then the volume. Feature edges stay exact and the element size follows the
curvature and small details of the CAD.

Bodies: solid i of the file is component i of the imported surface
(fileio/readers.read_cad). Only the solids of the checked components are
meshed. "conforming" glues them first (one mesh, shared nodes on contact
faces), "per_body" meshes each solid on its own (duplicated nodes there).

Local sizes become Netgen's RestrictH points; the grading spreads them. Like
fTetWild's sizing field they only refine: the max. edge length stays an upper
bound everywhere.
"""
import math
import threading
import time
from contextlib import contextmanager

import numpy as np

from pvp.meshing.TetMesher import MeshingResult, ParamSpec

_EDGE_DEFAULT_FRAC = 0.05

# (key, label, max. edge length as fraction of the bbox diagonal, grading,
# curvature safety, segments per edge, optimization steps): Netgen's own
# "coarse", "moderate" and "fine" mesh sizes, with our edge lengths
_PRESETS = [
    ("coarse", "Coarse", 0.10, 0.5, 1.5, 0.5, 3),
    ("medium", "Medium", _EDGE_DEFAULT_FRAC, 0.3, 2.0, 1.0, 3),
    ("fine",   "Fine",   0.025, 0.2, 3.0, 2.0, 5),
]

_POLL_SECONDS = 0.25


@contextmanager
def netgen_progress(progress, prefix=""):
    """Report Netgen's status (stage, percent) while the block runs; Netgen
    releases the GIL while meshing, so a thread can poll it."""
    if progress is None:
        yield
        return
    import netgen.libngpy._meshing as lm
    done = threading.Event()

    def poll():
        while not done.wait(_POLL_SECONDS):
            try:
                stage, pct = lm._GetStatus()
            except Exception:
                return
            if stage:
                progress(f"{prefix}{stage}", float(pct) / 100.0, math.nan, -1, -1)

    poller = threading.Thread(target=poll, daemon=True)
    poller.start()
    try:
        yield
    finally:
        done.set()
        poller.join()


class NetgenCadMesher:
    name = "Netgen (CAD)"
    # meshes the source file, not the imported triangles (see MeshingCtrl)
    needs_cad = True

    def __init__(self):
        self._cancel = threading.Event()

    def param_schema(self, bbox_diagonal: float | None = None) -> list[ParamSpec]:
        d = float(bbox_diagonal) if bbox_diagonal and bbox_diagonal > 0 else 1000.0
        return [
            ParamSpec("ideal_edge_length", "Max. Edge (mm)",
                      default=d * _EDGE_DEFAULT_FRAC, min_value=1e-6, max_value=1e9,
                      relative_steps=True,
                      tooltip="Upper bound of the element size. Curved faces, short edges "
                              "and local sizes make the elements smaller."),
            ParamSpec("grading", "Grading",
                      default=0.3, min_value=0.05, max_value=0.95, step=0.05,
                      tooltip="How fast the element size may change between fine and coarse "
                              "regions. Lower = smoother transitions, more elements."),
            ParamSpec("curvaturesafety", "Curvature Safety",
                      default=2.0, min_value=0.5, max_value=20.0, step=0.5,
                      tooltip="Elements per radius on curved faces. Higher = curved faces "
                              "are followed more closely."),
            ParamSpec("segmentsperedge", "Segments / Edge",
                      default=1.0, min_value=0.1, max_value=20.0, step=0.5,
                      tooltip="Minimum number of elements along each CAD edge (relative "
                              "to its length). Higher resolves short edges and small faces."),
            ParamSpec("optsteps3d", "Optimization Steps",
                      default=3, min_value=0, max_value=20, step=1,
                      tooltip="Passes of Netgen's volume optimization (swap, smooth, "
                              "combine). More = better worst elements, slower."),
        ]

    def presets(self, bbox_diagonal: float | None = None):
        d = float(bbox_diagonal) if bbox_diagonal and bbox_diagonal > 0 else 1000.0
        return [(key, label, {"ideal_edge_length": d * edge, "grading": grading,
                              "curvaturesafety": curv, "segmentsperedge": seg,
                              "optsteps3d": opt})
                for key, label, edge, grading, curv, seg, opt in _PRESETS]

    def reset_cancel(self):
        """Forget an earlier request; call before starting a job."""
        self._cancel.clear()

    def request_cancel(self):
        # The running Netgen call is stopped through its terminate flag
        # (MeshingCtrl.cancelMesher, meshing/netgen_stop.py); this one ends
        # the job before the next run
        self._cancel.set()

    @staticmethod
    def run_summary(runs: list) -> str:
        parts = [f"{int(r['tets'])} tets in {r['seconds']:.1f} s" for r in runs if "tets" in r]
        if not parts:
            return ""
        return "Netgen: " + (parts[0] if len(parts) == 1
                             else ", ".join(f"part {i + 1}: {p}" for i, p in enumerate(parts)))

    def mesh(self, *args, **kwargs):
        raise NotImplementedError("Netgen (CAD) meshes the CAD file: use mesh_cad")

    # --- meshing -------------------------------------------------------------

    def mesh_cad(self, cad_name: str, cad_bytes: bytes, surface_vertices, surface_triangles,
                 surface_components, cad_faces, bodies, params: dict, mode: str = "conforming",
                 progress=None, sizing_points=()):
        """Mesh the solids of the checked components [(label, surface faces)].

        cad_name/cad_bytes: the source file (its suffix picks the reader);
        surface_*: the imported surface with its component label and CAD face
        per triangle; sizing_points: [(position, size)].

        Returns (MeshingResult, face map, regions) like multibody.mesh_bodies."""
        import netgen.occ as occ
        from pvp.services import cad_input, multibody

        SV = np.asarray(surface_vertices, dtype=np.float64)
        SF = np.asarray(surface_triangles, dtype=np.int64)
        labels = np.asarray(surface_components, dtype=np.int64)
        wanted = {int(label) for label, _ in bodies}

        self._note(progress, "Reading CAD…")
        with cad_input.cad_file(cad_name, cad_bytes) as path:
            shape = occ.OCCGeometry(path).shape
        solids = list(shape.solids)
        if not solids:
            raise ValueError("The CAD file contains no solids (only surfaces): "
                             "mesh it with FloatTetwild")
        # component i is solid i (read_cad); open shells come after the solids
        if wanted - set(range(len(solids))):
            raise ValueError("Netgen (CAD) meshes solids only: uncheck the open surfaces "
                             "or mesh with FloatTetwild")
        cad_input.check_solid_labels(cad_input.solid_boxes(solids), SV, SF, labels, wanted)
        chosen = [(c, solids[c]) for c in sorted(wanted)]

        if mode == multibody.PER_BODY and len(chosen) > 1:
            jobs = [([c], s) for c, s in chosen]
        elif len(chosen) > 1:
            self._note(progress, "Gluing solids…")
            jobs = [([c for c, _ in chosen], occ.Glue([s for _, s in chosen]))]
        else:
            jobs = [([chosen[0][0]], chosen[0][1])]

        parts, runs = [], []
        for i, (comps, geom) in enumerate(jobs):
            if self._cancel.is_set():
                from pvp.meshing.FTetWildMesher import MeshingCancelled
                raise MeshingCancelled()
            prefix = f"Part {i + 1}/{len(jobs)}: " if len(jobs) > 1 else ""
            t0 = time.monotonic()
            mesh = self._generate(occ.OCCGeometry(geom), params, sizing_points, progress, prefix)
            V, T, dom, F, F_dom, F_face = self._extract(mesh)
            # Netgen numbers the domains itself: find the body by position
            dom_label = self._domain_labels(V, T, dom, SV, SF, labels, comps)
            parts.append((V, T, dom_label[dom], F, dom_label[F_dom], F_face + 1000 * i))
            runs.append({"tets": len(T), "seconds": time.monotonic() - t0})
        if self._cancel.is_set():
            from pvp.meshing.FTetWildMesher import MeshingCancelled
            raise MeshingCancelled()

        # Concatenate (nodes are not shared between separate runs)
        Vs, Ts, Rs, Fs, FLs, FFs, offset = [], [], [], [], [], [], 0
        for V, T, R, F, FL, FF in parts:
            Vs.append(V)
            Ts.append(T + offset)
            Rs.append(R)
            Fs.append(F + offset)
            FLs.append(FL)
            FFs.append(FF)
            offset += len(V)
        V, T, R = np.vstack(Vs), np.vstack(Ts), np.concatenate(Rs)
        F, tri_label, tri_face = np.vstack(Fs), np.concatenate(FLs), np.concatenate(FFs)

        self._note(progress, "Transferring boundaries…")
        face_map = cad_input.cad_face_map(SV, SF, labels, cad_faces, V, F, tri_label, tri_face)
        result = MeshingResult(vertices=V, triangles=F.astype(np.int32),
                               tetrahedra=T.astype(np.int32), runs=runs)
        return result, face_map, (R.astype(np.int32) if len(bodies) > 1 else None)

    # --- helpers ---------------------------------------------------------------

    @staticmethod
    def _note(progress, label, fraction=math.nan):
        if progress is not None:
            progress(label, fraction, math.nan, -1, -1)

    def _generate(self, geo, params, sizing_points, progress, prefix):
        import netgen.meshing as ngm

        mp = ngm.MeshingParameters(
            maxh=float(params.get("ideal_edge_length", 1e10)),
            grading=float(params.get("grading", 0.3)),
            curvaturesafety=float(params.get("curvaturesafety", 2.0)),
            segmentsperedge=float(params.get("segmentsperedge", 1.0)),
            optsteps3d=int(round(float(params.get("optsteps3d", 3)))))
        for pos, size in sizing_points:
            mp.RestrictH(float(pos[0]), float(pos[1]), float(pos[2]), float(size))

        with netgen_progress(progress, prefix):
            try:
                return geo.GenerateMesh(mp=mp)
            except Exception:
                # bad CAD (gaps, tiny edges): let OpenCascade repair it, once
                self._note(progress, f"{prefix}Healing CAD…")
                geo.Heal()
                return geo.GenerateMesh(mp=mp)

    @staticmethod
    def _extract(mesh):
        """(vertices, tets, domain per tet, outer triangles oriented outwards,
        their domain, their CAD face). Faces between two domains (contact
        faces of glued solids) are interior and left out."""
        V = np.array(mesh.Coordinates(), dtype=np.float64)
        els3 = mesh.Elements3D().NumPy()
        if len(els3) == 0:
            raise ValueError("Netgen produced no tetrahedra")
        # older netgen: node count "np"; PyPI 6.2.2608+: element "type" (20 = TET)
        not_tet = (els3["np"] != 4) if "np" in els3.dtype.names else (els3["type"] != 20)
        if np.any(not_tet):
            raise ValueError("Netgen produced non-tetrahedral elements")
        # Netgen's tets are negatively oriented: swap two nodes (fTetWild's
        # positive orientation, which the rest of pvp gets)
        T = els3["nodes"][:, [0, 1, 3, 2]].astype(np.int64) - 1
        dom = els3["index"].astype(np.int64)
        els2 = mesh.Elements2D().NumPy()
        F = els2["nodes"][:, :3].astype(np.int64) - 1
        fi = els2["index"].astype(np.int64)
        sides = {}
        for f in np.unique(fi):
            fd = mesh.FaceDescriptor(int(f))
            sides[int(f)] = (fd.domin, fd.domout)
        din = np.array([sides[int(f)][0] for f in fi], dtype=np.int64)
        dout = np.array([sides[int(f)][1] for f in fi], dtype=np.int64)
        outer = (din == 0) ^ (dout == 0)
        flip = outer & (din == 0)
        F = np.where(flip[:, None], F[:, ::-1], F)
        F_dom = np.where(din > 0, din, dout)
        return V, T, dom, F[outer], F_dom[outer], fi[outer] - 1

    @staticmethod
    def _domain_labels(V, T, dom, SV, SF, labels, comps) -> np.ndarray:
        """Component label per Netgen domain (index = domain number), by the
        winding number of sample tet centroids w.r.t. each component."""
        import igl
        lut = np.full(int(dom.max()) + 1, comps[0], dtype=np.int64)
        if len(comps) == 1:
            return lut
        rng = np.random.default_rng(0)
        for d in np.unique(dom):
            idx = np.flatnonzero(dom == d)
            if len(idx) > 200:
                idx = rng.choice(idx, 200, replace=False)
            c = V[T[idx]].mean(axis=1)
            w = [igl.fast_winding_number(SV, SF[labels == comp], c).mean() for comp in comps]
            lut[d] = comps[int(np.argmax(w))]
        return lut
