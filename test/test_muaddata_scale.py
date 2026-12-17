import numpy as np
import pytest

from scalebaron.pixel_repeat import repeated_square_factor


def _viewer_or_skip():
    try:
        import tkinter as tk
        from scalebaron.muaddata import MuadDataViewer
    except Exception as exc:
        pytest.skip(f"Tkinter environment not available: {exc}")
    root = tk.Tk()
    root.withdraw()
    return MuadDataViewer(root), root


def test_copied_squares_are_drawn_at_spot_divided_by_cells():
    viewer, root = _viewer_or_skip()
    try:
        readings = np.arange(100, dtype=float).reshape(10, 10)
        copied = np.repeat(np.repeat(readings, 3, axis=0), 3, axis=1)
        viewer._remember_cells_per_pixel(copied)
        assert viewer.cells_per_pixel == 3
        assert viewer.cells_per_pixel_label.cget("text") == "3"

        viewer.pixel_size.set(35)
        viewer.single_matrix = copied
        viewer.single_min.set(0)
        viewer.single_max.set(100)
        viewer.view_single_map()
        assert viewer._single_extent_um[0] == pytest.approx(35 / 3)
        extent = viewer.single_ax.images[0].get_extent()
        assert extent[1] - extent[0] == pytest.approx(30 * 35 / 3)

        stats = viewer.calculate_polygon_statistics([(-1, -1), (40, -1), (40, 40), (-1, 40)])
        assert stats["area_um2"] == pytest.approx(copied.size * (35 / 3) ** 2)
    finally:
        root.destroy()


def test_hdf5_cell_size_is_not_divided():
    viewer, root = _viewer_or_skip()
    try:
        viewer.pixel_size.set(11.67)
        viewer._clear_cells_per_pixel(from_hdf5=True)
        viewer.cells_per_pixel = 3
        assert viewer._effective_pixel_size_um() == pytest.approx(11.67)
        assert viewer._cells_per_pixel_note(3, from_hdf5=True) == ""
    finally:
        root.destroy()


def test_one_cell_per_reading_keeps_the_typed_size():
    assert repeated_square_factor(np.arange(16, dtype=float).reshape(4, 4)) is None
