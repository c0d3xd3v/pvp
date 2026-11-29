"""STEP/IGES input: Netgen's surface mesh of the B-rep, one body per solid,
CAD faces as selection regions, kept in the project file."""
import numpy as np
import pytest

occ = pytest.importorskip("netgen.occ")

from pvp.fileio.formats import file_kind
from pvp.fileio.readers import read_cad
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


def test_read_cad_gives_one_closed_outward_body_per_solid(box_on_box):
    surface, cad_faces = read_cad(str(box_on_box))
    assert len(cad_faces) == len(surface.triangles)
    labels = component_labels(surface.triangles)
    assert labels.max() == 1                                   # two bodies
    vols = sorted(signed_volume(surface.vertices, surface.triangles[labels == c]) for c in (0, 1))
    assert vols == pytest.approx([500.0, 1000.0], rel=1e-6)    # closed, outward, in mm
    np.testing.assert_allclose(surface.vertices.min(0), [0, 0, 0], atol=1e-9)
    np.testing.assert_allclose(surface.vertices.max(0), [10, 10, 15], atol=1e-9)
    # 6 + 6 box faces; the contact face is one CAD face if the glue survived
    # the STEP round trip, else one per solid
    assert len(np.unique(cad_faces)) in (11, 12)


def test_cad_faces_are_the_selection_regions(box_on_box):
    surface, cad_faces = read_cad(str(box_on_box))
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
    path = project_ops.save_project_file(project, str(tmp_path / "p"))
    again = project_ops.read_project_file(path)
    np.testing.assert_array_equal(again.surface_cad_faces, project.surface_cad_faces)
    # opening an STL afterwards forgets the CAD faces
    again.start("other", again.surface)
    assert again.surface_cad_faces is None


def test_curved_faces_follow_the_cad(tmp_path):
    """Chordal deviation is a fraction of the radius set by the curvature
    safety; the default keeps a sphere within 1 % of its radius."""
    R = 50.0
    path = tmp_path / "sphere.step"
    occ.Sphere((0, 0, 0), R).WriteStep(str(path))

    def deviation(*args):
        s, _ = read_cad(str(path), *args)
        centroids = s.vertices[s.triangles].mean(axis=1)
        return np.abs(np.linalg.norm(centroids, axis=1) - R).max()

    coarse, default = deviation(2.0), deviation()
    assert default < 0.01 * R
    assert default < coarse / 3
