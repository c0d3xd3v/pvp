"""Readers for the input formats (see formats.py). Each returns a Mesh or
ResultMesh; the heavy libraries are imported on use to keep startup fast."""
import contextlib
import locale

import numpy as np

from pvp.fileio.formats import file_kind
from pvp.model.mesh import Mesh, ResultMesh


@contextlib.contextmanager
def _c_numeric_locale():
    """igl/meshio parse ASCII numbers with the C library: a German locale
    would read "1.5" as 1."""
    old = locale.getlocale(locale.LC_NUMERIC)
    locale.setlocale(locale.LC_NUMERIC, "C")
    try:
        yield
    finally:
        locale.setlocale(locale.LC_NUMERIC, old)


def _ascii_stl_solid_sizes(path: str, n_faces: int) -> list[int] | None:
    """Facets per `solid ... endsolid` block of an ASCII STL, in file order;
    None for binary STL, other formats, or when the counts don't add up."""
    if not path.lower().endswith(".stl"):
        return None
    with open(path, "rb") as f:
        data = f.read()
    if not data.lstrip().startswith(b"solid") or b"endsolid" not in data[-4096:]:
        return None             # binary (its header may also start with "solid")
    sizes = [chunk.count(b"endfacet") for chunk in data.split(b"endsolid")[:-1]]
    return sizes if sum(sizes) == n_faces else None


def _merge_vertices_per_block(sv, sf, sizes):
    """Merge coincident vertices only within each block of faces, so bodies
    that touch (an assembly exported part by part) stay separate components
    instead of fusing along shared edges."""
    import igl
    Vs, Fs, offset, start = [], [], 0, 0
    for n in sizes:
        faces = sf[start:start + n]
        start += n
        if n == 0:
            continue
        used, local = np.unique(faces, return_inverse=True)
        V, _, _, F = igl.remove_duplicate_vertices(sv[used], local.reshape(-1, 3), epsilon=1e-7)
        Vs.append(V)
        Fs.append(F + offset)
        offset += len(V)
    return np.vstack(Vs), np.vstack(Fs)


def read_surface(path: str, scale: float = 1.0) -> Mesh:
    """STL/OBJ. These carry no units: the user picks one when opening and
    `scale` converts to mm, so everything downstream sees mm.

    Coincident vertices are merged; in an ASCII STL with several solids only
    within each solid, so touching parts don't fuse into one."""
    import igl      # ~0.3 s
    with _c_numeric_locale():
        sv, sf = igl.read_triangle_mesh(path)
        sizes = _ascii_stl_solid_sizes(path, len(sf))
        if sizes and len(sizes) > 1:
            V, F = _merge_vertices_per_block(sv, sf, sizes)
        else:
            V, _, _, F = igl.remove_duplicate_vertices(sv, sf, epsilon=1e-7)
    return Mesh(vertices=V * float(scale), triangles=F)


def _read_vol(path: str) -> Mesh:
    import ngsolve as ngs
    ngs_mesh = ngs.Mesh(path)
    ngmesh = ngs_mesh.ngmesh
    # Element lists are read via Python: converting them with np.array()
    # depends on the netgen version. PointId.nr is 1-based.
    V = [[p[0], p[1], p[2]] for p in ngmesh.Points()]
    F = [[v.nr - 1 for v in el.vertices] for el in ngmesh.Elements2D()]
    T = [[v.nr - 1 for v in el.vertices] for el in ngmesh.Elements3D()]

    # The BC number is FaceDescriptor.bc, not el.index: that is the face
    # descriptor's index, and netgen may insert default descriptors.
    fd_to_bc: dict[int, int] = {}
    bcs = []
    for el in ngmesh.Elements2D():
        fd = int(el.index)
        if fd not in fd_to_bc:
            try:
                fd_to_bc[fd] = int(ngmesh.GetFaceDescriptor(fd).bc)
            except Exception:
                fd_to_bc[fd] = fd
        bcs.append(fd_to_bc[fd])

    try:
        names = {i + 1: name for i, name in enumerate(ngs_mesh.GetBoundaries())}
    except Exception:
        names = {}
    return Mesh(vertices=V, triangles=F, tetrahedra=T, triangle_bcs=bcs, bc_names=names)


def _read_msh(path: str) -> Mesh:
    import meshio
    with _c_numeric_locale():
        m = meshio.read(path)
    F = m.cells_dict["triangle"]
    return Mesh(vertices=m.points, triangles=F, tetrahedra=m.cells_dict["tetra"],
                triangle_bcs=np.ones(len(F), dtype=np.int32))


def read_volume(path: str) -> Mesh:
    """.vol (Netgen, with boundary names) or .msh (Gmsh)."""
    return _read_vol(path) if path.lower().endswith(".vol") else _read_msh(path)


def read_result(path: str) -> ResultMesh:
    """Surface with point fields (.vtk)."""
    import meshio
    with _c_numeric_locale():
        m = meshio.read(path)
    blocks = [c.data for c in m.cells if c.type == "triangle"]
    if not blocks:
        raise ValueError(f"{path}: no triangle cells")
    fields = {name: np.asarray(d) for name, d in m.point_data.items()}
    return ResultMesh(vertices=m.points, triangles=np.vstack(blocks), fields=fields)


def read_mesh(path: str, scale: float = 1.0) -> Mesh | ResultMesh:
    kind = file_kind(path)
    if kind == "surface":
        return read_surface(path, scale)
    if kind == "cad":
        return read_cad(path)[0]
    if kind == "volume":
        return read_volume(path)
    if kind == "result":
        return read_result(path)
    raise ValueError(f"unsupported file: {path}")


def _unique_faces(shape) -> dict:
    """CAD face -> index, in the order OpenCascade's explorer meets them
    (a face shared by two solids once; shapes compare with IsSame)."""
    index = {}
    for f in shape.faces:
        if f not in index:
            index[f] = len(index)
    return index


def _tessellate(shape):
    """OpenCascade's own triangulation (BRepMesh, as CAD viewers show it) of
    `shape`: (corners (n, 3, 3), face index per triangle in _unique_faces
    order). Faces are oriented as `shape` first uses them."""
    d = shape._webgui_data()      # netgen: BRepMesh plus the triangles per face
    p = [np.asarray(d["Bezier_trig_points"][k], dtype=np.float64).reshape(-1, 4)
         for k in range(3)]
    return np.stack([q[:, :3] for q in p], axis=1), p[0][:, 3].astype(np.int64)


def _closed_body(corners, tol):
    """Weld a solid's triangles (the faces share their edge nodes); returns
    (vertices, triangles, kept triangle mask, closed and outward?)."""
    import igl
    flat = corners.reshape(-1, 3)
    V, _, _, F = igl.remove_duplicate_vertices(flat, np.arange(len(flat)).reshape(-1, 3), tol)
    V = np.asarray(V, dtype=np.float64)
    F = np.asarray(F, dtype=np.int64).reshape(-1, 3)
    ok = (F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])
    F = F[ok]
    # closed and consistently oriented: every directed edge once, and its
    # reverse as well
    e = F[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    n = len(V)
    key, rev = np.sort(e[:, 0] * n + e[:, 1]), np.sort(e[:, 1] * n + e[:, 0])
    closed = bool(np.all(key[1:] != key[:-1])) and np.array_equal(key, rev)
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    outward = np.einsum("ij,ij->i", a, np.cross(b, c)).sum() > 0
    return V, F, ok, closed and outward


def read_cad(path: str) -> tuple[Mesh, np.ndarray, np.ndarray]:
    """STEP/IGES (OpenCascade reads it in mm): the triangulation a CAD viewer
    shows, fast and coarse; the mesher works on the CAD itself. Returns the
    surface, the CAD face (0-based) and the solid (0-based, file order) of
    each triangle.

    Every solid gets its own copy of its boundary, oriented outwards, like a
    multi-solid STL: a face shared by two solids appears once per solid.
    Faces outside any solid (open shells) form one more part at the end."""
    import netgen.occ as occ
    shape = occ.OCCGeometry(path).shape
    solids = list(shape.solids)
    if not solids and not shape.faces:
        raise ValueError(f"{path} contains no geometry")
    face_id = _unique_faces(shape)
    bb = shape.bounding_box
    diag = float(np.linalg.norm(np.array(list(bb[1])) - np.array(list(bb[0]))))
    tol = max(diag, 1.0) * 1e-9

    # Every face once: a face shared by two solids is oriented for the first
    # (the explorer meets the solids in order), so the later one flips it
    corners, face_of = _tessellate(shape)
    tris_of = np.split(np.argsort(face_of, kind="stable"),
                       np.cumsum(np.bincount(face_of, minlength=len(face_id)))[:-1])
    owner = {}
    parts = []
    for i, solid in enumerate(solids):
        faces = [face_id[f] for f in _unique_faces(solid)]
        flip = np.array([owner.setdefault(f, i) != i for f in faces], dtype=bool)
        parts.append((solid, faces, flip))
    loose = [f for f, k in face_id.items() if k not in owner]
    if loose:
        parts.append((occ.Compound(loose), [face_id[f] for f in loose],
                      np.zeros(len(loose), dtype=bool)))

    blocks_v, blocks_f, blocks_face, blocks_solid, offset = [], [], [], [], 0
    for i, (part, faces, flip) in enumerate(parts):
        rows = [tris_of[f] for f in faces]
        tri = np.concatenate(rows) if rows else np.zeros(0, dtype=np.int64)
        if len(tri) == 0:
            continue
        c = corners[tri].copy()
        flipped = np.repeat(flip, [len(r) for r in rows])
        c[flipped] = c[flipped][:, ::-1]
        ids = face_of[tri]
        V, F, ok, good = _closed_body(c, tol)
        if not good and flip.any():
            # the flipped shared faces didn't fit: the solid's own
            # triangulation is oriented for it (meshes its faces once more).
            # Without shared faces it would be the same triangulation.
            c, local = _tessellate(part)
            V, F, ok, _ = _closed_body(c, tol)
            ids = np.asarray(faces, dtype=np.int64)[local]
        blocks_v.append(V)
        blocks_f.append(F + offset)
        blocks_face.append(ids[ok])
        blocks_solid.append(np.full(len(F), i, dtype=np.int32))
        offset += len(V)
    if not blocks_f or offset == 0:
        raise ValueError(f"OpenCascade produced no triangles for {path}")
    return (Mesh(vertices=np.vstack(blocks_v), triangles=np.vstack(blocks_f)),
            np.concatenate(blocks_face).astype(np.int32), np.concatenate(blocks_solid))


# Netgen surface mesh size for fTetWild's CAD input, relative to the
# bounding box diagonal: it must follow the geometry, the tet edge length is
# set by fTetWild.
CAD_MAXH_FRACTION = 1 / 10
# Accuracy of curved faces: Netgen keeps the edge length below
# radius / curvature_safety, so the chordal deviation is a fixed fraction of
# the radius. Measured (triangle centroids, r=3 hole / R=50 sphere):
# 2 (Netgen's default) ~3-4 %, 5 ~1 %, 8 ~0.3-0.5 %. fTetWild follows the
# input closely (small epsilon), so this is the accuracy of the tet mesh too.
DEFAULT_CAD_CURVATURE_SAFETY = 8.0


def read_cad_fine(path: str, curvature_safety: float = DEFAULT_CAD_CURVATURE_SAFETY
                  ) -> tuple[Mesh, np.ndarray, np.ndarray]:
    """STEP/IGES as Netgen's surface mesh of the B-rep: accurate and well
    shaped, the input of fTetWild, but slow (minutes for detailed parts).
    Same layout as read_cad: (surface, CAD face per triangle, solid per
    triangle), one closed outward copy per solid; faces outside any solid
    get the solid index len(solids). Face numbers are Netgen's own, not
    read_cad's."""
    import netgen.occ as occ
    import netgen.meshing as ngm
    geo = occ.OCCGeometry(path)
    n_solids = len(geo.shape.solids)
    if not n_solids and not geo.shape.faces:
        raise ValueError(f"{path} contains no geometry")
    bb = geo.shape.bounding_box
    diag = float(np.linalg.norm(np.array(list(bb[1])) - np.array(list(bb[0]))))
    mp = dict(maxh=max(diag * CAD_MAXH_FRACTION, 1e-9), curvaturesafety=float(curvature_safety),
              perfstepsend=ngm.MeshingStep.MESHSURFACE)
    try:
        mesh = geo.GenerateMesh(**mp)
    except Exception:
        # bad CAD (gaps, tiny edges): let OpenCascade repair it and retry once
        geo.Heal()
        mesh = geo.GenerateMesh(**mp)

    points = np.array([list(p.p) for p in mesh.Points()], dtype=np.float64)
    els = mesh.Elements2D()
    tris = np.array([[v.nr - 1 for v in e.vertices] for e in els], dtype=np.int64).reshape(-1, 3)
    face_of = np.array([e.index for e in els], dtype=np.int64)      # 1-based
    if len(tris) == 0:
        raise ValueError(f"Netgen produced no surface triangles for {path}")

    # (domain, flip) pairs per CAD face: inside domain as is, outside domain
    # (a face shared by two solids) reversed; free faces (shells) once
    sides: dict[int, list[tuple[int, bool]]] = {}
    for fi in np.unique(face_of):
        fd = mesh.FaceDescriptor(int(fi))
        s = [(fd.domin, False)] if fd.domin > 0 else []
        if fd.domout > 0:
            s.append((fd.domout, True))
        sides[int(fi)] = s or [(0, False)]

    blocks_v, blocks_f, blocks_id, blocks_solid, offset = [], [], [], [], 0
    domains = sorted({d for s in sides.values() for d, _ in s})
    for dom in domains:
        sel_f, sel_id = [], []
        for fi, s in sides.items():
            for d, flip in s:
                if d == dom:
                    t = tris[face_of == fi]
                    sel_f.append(t[:, ::-1] if flip else t)
                    sel_id.append(np.full(len(t), fi - 1, dtype=np.int32))
        f = np.vstack(sel_f)
        used, local = np.unique(f, return_inverse=True)
        blocks_v.append(points[used])
        blocks_f.append(local.reshape(-1, 3) + offset)
        blocks_id.append(np.concatenate(sel_id))
        # Netgen's domains are the solids in file order
        blocks_solid.append(np.full(len(f), dom - 1 if dom > 0 else n_solids, dtype=np.int32))
        offset += len(used)
    return (Mesh(vertices=np.vstack(blocks_v), triangles=np.vstack(blocks_f)),
            np.concatenate(blocks_id), np.concatenate(blocks_solid))
