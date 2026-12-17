import numpy as np

from scalebaron.pixel_repeat import repeated_square_factor
from scalebaron.scalebaron import CompositeApp


def _tile(block_values, factor):
    """Copy each reading into a factor-by-factor square."""
    return np.repeat(np.repeat(block_values, factor, axis=0), factor, axis=1)


def test_unique_cells_are_one_pixel_per_spot():
    rng = np.random.default_rng(0)
    matrix = rng.random((80, 60))
    assert repeated_square_factor(matrix) is None


def test_detects_square_copies():
    rng = np.random.default_rng(1)
    for factor in (2, 3, 4, 15):
        matrix = _tile(rng.random((24, 18)), factor)
        assert repeated_square_factor(matrix) == factor


def test_edge_blanks_still_report_the_square():
    rng = np.random.default_rng(2)
    matrix = _tile(rng.random((40, 30)), 3).astype(float)
    yy, xx = np.mgrid[0:matrix.shape[0], 0:matrix.shape[1]]
    cover = (yy - 60) ** 2 / 50 ** 2 + (xx - 45) ** 2 / 40 ** 2 <= 1
    matrix[~cover] = np.nan
    assert repeated_square_factor(matrix) == 3


def test_occasional_equal_neighbors_are_not_squares():
    rng = np.random.default_rng(3)
    matrix = rng.random((90, 70))
    matrix[:, 1::7] = matrix[:, ::7][:, : matrix[:, 1::7].shape[1]]
    assert repeated_square_factor(matrix) is None


def test_stripes_and_a_flat_image_are_not_squares():
    stripes = np.repeat(np.arange(40, dtype=float)[:, None], 25, axis=1)
    assert repeated_square_factor(stripes) is None
    assert repeated_square_factor(np.full((90, 90), 12.5)) is None


def test_cells_per_pixel_column_shows_the_integer():
    app = CompositeApp.__new__(CompositeApp)
    app.cells_per_pixel_by_sample = {"PILOT_B": 3}
    assert app._cells_per_pixel_display("PILOT_B") == "3"
    assert app._cells_per_pixel_display("1R") == ""


def test_blank_and_tiny_matrices():
    assert repeated_square_factor(np.full((20, 20), np.nan)) is None
    assert repeated_square_factor(np.array([[1.0, 1.0], [1.0, 1.0]])) is None
    assert repeated_square_factor(np.array([])) is None
