"""STEP/IGES input: OpenCascade's triangulation of the B-rep, one body per
solid (component = solid index), CAD faces as selection regions, kept in
the project file; Netgen's fine surface mesh for fTetWild."""
import numpy as np
import pytest

occ = pytest.importorskip("netgen.occ")

from pvp.fileio.formats import file_kind
from pvp.fileio.readers import read_cad, read_cad_fine
from pvp.geometry.TriangleMeshGraph import TriangleMeshGraph
from pvp.geometry.surface_check import component_labels
from pvp.services import project_ops


def signed_volume(V, F):
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    return np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6


@pytest.fixture
def box_on_box(tmp_path):
    """Two glued solids: a 10 mm cube with a 10x10x5 mm block on top (they
    share the face z = 10)."""
    shape = occ.Glue([occ.Box((0, 0, 0), (10, 10, 10)), occ.Box((0, 0, 10), (10, 10, 15))])
    path = tmp_path / "boxes.step"
    shape.WriteStep(str(path))
    return path


def test_file_kind():
    for name in ("a.step", "a.STP", "a.iges", "a.igs"):
        assert file_kind(name) == "cad"


@pytest.mark.parametrize("reader", [read_cad, read_cad_fine])
def test_read_cad_gives_one_closed_outward_body_per_solid(box_on_box, reader):
    surface, cad_faces, solids = reader(str(box_on_box))
    assert len(cad_faces) == len(surface.triangles) == len(solids)
    labels = component_labels(surface.triangles)
    assert labels.max() == 1                                   # two bodies
    # the solids in file order (cube first) are the components
    assert set(np.unique(solids)) == {0, 1}
    for c in (0, 1):
        assert len(np.unique(labels[solids == c])) == 1
    vols = [signed_volume(surface.vertices, surface.triangles[solids == c]) for c in (0, 1)]
    assert vols == pytest.approx([1000.0, 500.0], rel=1e-6)    # closed, outward, in mm
    np.testing.assert_allclose(surface.vertices.min(0), [0, 0, 0], atol=1e-9)
    np.testing.assert_allclose(surface.vertices.max(0), [10, 10, 15], atol=1e-9)
    # 6 + 6 box faces; the contact face is one CAD face if the glue survived
    # the STEP round trip, else one per solid
    assert len(np.unique(cad_faces)) in (11, 12)


def test_shared_face_is_flipped_for_the_second_solid(tmp_path, monkeypatch):
    """A face two solids share (kept by BREP, not by the STEP round trip) is
    triangulated once and reversed for the later solid."""
    from pvp.fileio import readers
    path = tmp_path / "boxes.brep"
    occ.Glue([occ.Box((0, 0, 0), (10, 10, 10)),
              occ.Box((0, 0, 10), (10, 10, 15))]).WriteBrep(str(path))
    calls = []
    real = readers._tessellate
    monkeypatch.setattr(readers, "_tessellate", lambda s: calls.append(s) or real(s))
    surface, cad_faces, solids = read_cad(str(path))
    assert len(calls) == 1
    assert len(np.unique(cad_faces)) == 11
    shared = set(cad_faces[solids == 0]) & set(cad_faces[solids == 1])
    assert len(shared) == 1
    vols = [signed_volume(surface.vertices, surface.triangles[solids == c]) for c in (0, 1)]
    assert vols == pytest.approx([1000.0, 500.0], rel=1e-9)


def test_read_cad_is_fast_and_follows_curved_faces(tmp_path):
    """OpenCascade's viewer triangulation: closed, outward, within a few
    percent of a cylinder's radius, one CAD face id per B-rep face."""
    import time
    path = tmp_path / "cyl.step"
    occ.Cylinder((0, 0, 0), occ.Z, 3, 5).WriteStep(str(path))
    t0 = time.monotonic()
    s, cad_faces, solids = read_cad(str(path))
    assert time.monotonic() - t0 < 5
    assert np.all(solids == 0) and len(np.unique(cad_faces)) == 3
    E = np.sort(s.triangles[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    assert np.all(np.unique(E, axis=0, return_counts=True)[1] == 2)   # closed
    assert signed_volume(s.vertices, s.triangles) == pytest.approx(np.pi * 9 * 5, rel=0.05)


def test_cad_faces_are_the_selection_regions(box_on_box):
    surface, cad_faces, _ = read_cad(str(box_on_box))
    g = TriangleMeshGraph(surface.vertices, surface.triangles, angle=180.0, fixed_labels=cad_faces)
    assert g.fixed_regions
    t = 0
    np.testing.assert_array_equal(np.sort(g.region(t)), np.flatnonzero(cad_faces == cad_faces[t]))
    g.set_normal_compare_angle(1.0)                            # no effect on CAD regions
    np.testing.assert_array_equal(np.sort(g.region(t)), np.flatnonzero(cad_faces == cad_faces[t]))


def test_cad_project_round_trip(box_on_box, tmp_path):
    project = project_ops.read_cad_project(str(box_on_box))
    assert project.source_name == "boxes.step" and project.source_bytes
    assert len(project.meshed_components) == 2
    _, _, solids = read_cad(str(box_on_box))
    np.testing.assert_array_equal(project.surface_components, solids)
    path = project_ops.save_project_file(project, str(tmp_path / "p"))
    again = project_ops.read_project_file(path)
    np.testing.assert_array_equal(again.surface_cad_faces, project.surface_cad_faces)
    # opening an STL afterwards forgets the CAD faces
    again.start("other", again.surface)
    assert again.surface_cad_faces is None


def test_fine_surface_follows_the_cad(tmp_path):
    """Chordal deviation is a fraction of the radius set by the curvature
    safety; the default keeps a sphere within 1 % of its radius."""
    R = 50.0
    path = tmp_path / "sphere.step"
    occ.Sphere((0, 0, 0), R).WriteStep(str(path))

    def deviation(*args):
        s, _, _ = read_cad_fine(str(path), *args)
        centroids = s.vertices[s.triangles].mean(axis=1)
        return np.abs(np.linalg.norm(centroids, axis=1) - R).max()

    coarse, default = deviation(2.0), deviation()
    assert default < 0.01 * R
    assert default < coarse / 3
