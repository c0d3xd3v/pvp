import numpy as np
import pytest

from pvp.services import quality

REGULAR = np.array([[1, 1, 1], [1, -1, -1], [-1, 1, -1], [-1, -1, 1]], dtype=float)
REGULAR_ANGLE = np.degrees(np.arccos(1 / 3))   # 70.53°


def metrics_of(P, T=((0, 1, 2, 3),)):
    return quality.tet_metrics(P, np.array(T))


@pytest.mark.parametrize("flip", [False, True])
def test_regular_tet_is_perfect_in_either_orientation(flip):
    T = [(0, 2, 1, 3)] if flip else [(0, 1, 2, 3)]
    m = metrics_of(REGULAR, T)
    assert m["min_dihedral"][0] == pytest.approx(REGULAR_ANGLE)
    assert m["max_dihedral"][0] == pytest.approx(REGULAR_ANGLE)
    assert m["scaled_jacobian"][0] == pytest.approx(1.0)
    assert m["radius_ratio"][0] == pytest.approx(1.0)
    assert m["volume"][0] > 0


def test_right_corner_tet():
    P = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], dtype=float)
    m = metrics_of(P)
    assert m["min_dihedral"][0] == pytest.approx(np.degrees(np.arccos(1 / np.sqrt(3))))
    assert m["max_dihedral"][0] == pytest.approx(90.0)
    # max corner product is 1·√2·√2 = 2 at the three outer corners
    assert m["scaled_jacobian"][0] == pytest.approx(np.sqrt(2.0) / 2.0)


def test_sliver_is_poor():
    # four points almost on a plane, a square seen from above
    P = np.array([[0, 0, 0], [1, 1, 0], [1, 0, 1e-3], [0, 1, 1e-3]], dtype=float)
    m = metrics_of(P)
    assert m["min_dihedral"][0] < 1.0
    assert m["max_dihedral"][0] > 179.0
    assert abs(m["scaled_jacobian"][0]) < 0.01
    assert m["radius_ratio"][0] < 0.01
    for name in quality.MEASURES:
        assert quality.poor_mask(name, m[name])[0]


def test_inverted_tet_against_the_majority():
    P = np.vstack([REGULAR, REGULAR + [5, 0, 0]])
    T = np.array([[0, 1, 2, 3], [4, 5, 6, 7], [4, 6, 5, 7]])
    T = np.vstack([T[:2], T[:2], T[2:]])     # 4 good, 1 inverted
    m = quality.tet_metrics(P, T)
    assert np.all(m["scaled_jacobian"][:4] == pytest.approx(1.0))
    assert m["scaled_jacobian"][4] == pytest.approx(-1.0)
    assert m["radius_ratio"][4] == 0.0
    s = quality.summary(m)
    assert s["inverted"] == 1
    assert s["scaled_jacobian"]["poor"] == 1
    assert quality.worst_order("scaled_jacobian", m["scaled_jacobian"])[0] == 4


def test_degenerate_tet_gives_finite_values():
    P = np.array([[0, 0, 0], [1, 0, 0], [2, 0, 0], [0, 1, 0]], dtype=float)
    m = metrics_of(P)
    for name in quality.MEASURES:
        assert np.isfinite(m[name][0])
    assert m["radius_ratio"][0] == 0.0
    assert m["scaled_jacobian"][0] == 0.0


def test_netgen_cube_is_valid(unit_cube):
    P, T, _ = unit_cube
    m = quality.tet_metrics(P, T)
    assert np.all(m["scaled_jacobian"] > 0)
    assert m["volume"].sum() == pytest.approx(1.0)
    s = quality.summary(m)
    assert s["tets"] == len(T) and s["inverted"] == 0
    assert 0 < s["min_dihedral"]["min"] < REGULAR_ANGLE < s["max_dihedral"]["max"] < 180


def test_worst_order_direction():
    v = np.array([30.0, 170.0, 100.0])
    assert list(quality.worst_order("max_dihedral", v)) == [1, 2, 0]
    assert list(quality.worst_order("min_dihedral", v)) == [0, 2, 1]


def test_histogram_clips_into_end_bins():
    counts, edges = quality.histogram("scaled_jacobian", [-5.0, 0.0, 1.0, 2.0], bins=4)
    assert edges[0] == -1.0 and edges[-1] == 1.0
    assert counts.sum() == 4 and counts[0] == 1 and counts[-1] == 2


def test_bin_index_matches_the_histogram():
    rng = np.random.default_rng(1)
    # random values plus the bin edges themselves and values outside the range
    v = np.concatenate([rng.uniform(-50, 200, 5000), np.linspace(0, 90, 21), [-1.0, 91.0]])
    for name in quality.MEASURES:
        counts, _ = quality.histogram(name, v, 20)
        idx = quality.bin_index(name, v, 20)
        assert np.array_equal(np.bincount(idx, minlength=20), counts)


def test_empty_mesh():
    m = quality.tet_metrics(np.zeros((0, 3)), np.zeros((0, 4), dtype=int))
    s = quality.summary(m)
    assert s["tets"] == 0 and s["min_dihedral"] is None
