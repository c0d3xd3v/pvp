"""Meshing STEP/IGES input. The project's surface is OpenCascade's coarse
display triangulation (fileio/readers.read_cad): component label = solid
index in the file, CAD face per triangle. The meshers work on the CAD file
itself (Netgen) or on a fine Netgen surface mesh of it made at meshing time
(fTetWild); their boundary triangles are mapped back to the project surface
per CAD face."""
import tempfile
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from pvp.fileio.readers import DEFAULT_CAD_CURVATURE_SAFETY
from pvp.meshing.TetMesher import ParamSpec

# Surface meshers (fTetWild) on STEP/IGES input: how closely Netgen's fine
# surface mesh follows curved faces (its curvature safety: edge length below
# radius / value, see fileio/readers.py)
ACCURACY = ParamSpec(
    "cad_curvature_safety", "CAD Accuracy", default=DEFAULT_CAD_CURVATURE_SAFETY,
    min_value=1.0, max_value=20.0, step=1.0,
    tooltip="How closely the surface mesh of the CAD follows curved faces, made before "
            "fTetWild runs: 2 ≈ 3 % of the radius, 5 ≈ 1 %, 8 ≈ 0.4 %, 12 ≈ 0.2 %. "
            "Higher = more accurate, slower, more tets at curved faces.")

# How far a solid's bounding box may be off its component's (fraction of the
# model diagonal): OpenCascade's boxes include tolerances
_BOX_TOLERANCE = 0.02


@contextmanager
def cad_file(cad_name: str, cad_bytes: bytes):
    """The embedded source file as a temporary path (its suffix picks the
    reader)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / ("input" + Path(cad_name).suffix.lower())
        path.write_bytes(cad_bytes)
        yield str(path)


def check_solid_labels(boxes, SV, SF, labels, wanted):
    """Component label i must be solid i of the file (read_cad). Projects
    whose STEP surface was made before that (labels by size) fail here
    instead of meshing the wrong solids. boxes: (min, max) per solid."""
    SV = np.asarray(SV, dtype=np.float64)
    diag = float(np.linalg.norm(SV.max(axis=0) - SV.min(axis=0))) if len(SV) else 0.0
    tol = _BOX_TOLERANCE * diag
    for label in sorted(wanted):
        tris = SF[labels == label]
        if label >= len(boxes) or len(tris) == 0:
            raise ValueError(f"Part {label + 1} is no solid of the CAD file: "
                             "open the STEP/IGES file again")
        P = SV[np.unique(tris)]
        lo, hi = (np.asarray(b, dtype=np.float64) for b in boxes[label])
        if (np.any(np.abs(P.min(axis=0) - lo) > tol)
                or np.any(np.abs(P.max(axis=0) - hi) > tol)):
            raise ValueError(f"Part {label + 1} does not match solid {label + 1} of the CAD "
                             "file (project from an older pvp?): open the STEP/IGES file again")


def solid_boxes(solids) -> list:
    return [tuple(np.array(list(p), dtype=np.float64) for p in s.bounding_box) for s in solids]


def cad_face_map(SV, SF, labels, cad_faces, V, F, tri_label, tri_face) -> np.ndarray:
    """Project surface triangle per mesher boundary triangle (V, F), whose
    body is tri_label and whose CAD face (in the mesher's numbering) is
    tri_face. Each meshed CAD face first finds its project CAD face
    (majority of the closest triangles of its body), then its triangles
    search only that face: near CAD edges the closest triangle could
    otherwise belong to the neighbouring face."""
    from pvp.services.boundary_transfer import closest_cells
    face_map = np.full(len(F), -1, dtype=np.int64)
    keys = np.stack([tri_label, tri_face], axis=1)
    for label, face in np.unique(keys, axis=0):
        mine = np.flatnonzero((tri_label == label) & (tri_face == face))
        cand = np.flatnonzero(labels == label)
        if len(cand) == 0:
            continue
        hit = cand[closest_cells(SV, SF[cand], V, F[mine])]
        if cad_faces is not None:
            best = np.bincount(cad_faces[hit]).argmax()
            same = cand[cad_faces[cand] == best]
            hit = same[closest_cells(SV, SF[same], V, F[mine])]
        face_map[mine] = hit
    if np.any(face_map < 0):
        raise ValueError(f"{int(np.sum(face_map < 0))} boundary triangles belong to no body")
    return face_map


def mesh_fine(mesher, cad_name, cad_bytes, SV, SF, labels, cad_faces, bodies, params,
              mode, curvature_safety, progress=None, cancelled=lambda: False, sizing=None):
    """A surface mesher (fTetWild) on STEP/IGES input: Netgen's fine surface
    mesh of the solids first (curvature_safety sets how closely it follows
    curved faces), then multibody.mesh_bodies on it. Returns (MeshingResult,
    face map into the project surface, regions) like mesh_bodies."""
    from pvp.fileio.readers import read_cad_fine
    from pvp.meshing.FTetWildMesher import MeshingCancelled
    from pvp.meshing.NetgenCadMesher import netgen_progress
    from pvp.services import multibody
    import netgen.occ as occ

    SF = np.asarray(SF, dtype=np.int64)
    labels = np.asarray(labels, dtype=np.int64)
    wanted = {int(label) for label, _ in bodies}
    with cad_file(cad_name, cad_bytes) as path:
        boxes = solid_boxes(occ.OCCGeometry(path).shape.solids)
        if boxes:
            check_solid_labels(boxes, SV, SF, labels, wanted - {len(boxes)})
        with netgen_progress(progress, "CAD surface: "):
            fine, fine_face, fine_solid = read_cad_fine(path, curvature_safety)
    if cancelled():
        raise MeshingCancelled()

    fine_bodies = [(label, np.flatnonzero(fine_solid == label)) for label, _ in bodies]
    missing = [label + 1 for label, faces in fine_bodies if len(faces) == 0]
    if missing:
        raise ValueError(f"Netgen meshed no surface for part(s) {missing}")
    FV, FF = fine.vertices, np.asarray(fine.triangles, dtype=np.int64)
    result, face_map, regions = multibody.mesh_bodies(
        mesher, FV, FF, fine_bodies, params, mode,
        progress=progress, cancelled=cancelled, sizing=sizing)

    # boundary -> fine triangle -> project triangle (only the fine
    # triangles the boundary uses)
    if progress is not None:
        progress("Transferring boundaries…", float("nan"), float("nan"), -1, -1)
    used, back = np.unique(face_map, return_inverse=True)
    to_project = cad_face_map(SV, SF, labels, cad_faces, FV, FF[used],
                              fine_solid[used], fine_face[used])
    return result, to_project[back], regions
