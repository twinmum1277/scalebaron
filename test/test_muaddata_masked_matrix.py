"""Unit tests for specimen-mask → matrix export helpers (no Tk required)."""

import numpy as np


def _build_masked_matrix(parent, inclusion_mask):
    """Mirror of MuadDataViewer._build_masked_matrix."""
    parent = np.asarray(parent, dtype=float)
    mask = np.asarray(inclusion_mask, dtype=bool)
    if mask.shape != parent.shape:
        raise ValueError(
            f"Mask shape {mask.shape} does not match matrix shape {parent.shape}"
        )
    out = np.full(parent.shape, np.nan, dtype=float)
    out[mask] = parent[mask]
    return out


def _combined_specimen_mask(parent_shape, polygon_data):
    """Mirror of MuadDataViewer._combined_specimen_mask."""
    h, w = parent_shape
    combined = None
    n_rois = 0
    for poly in polygon_data or []:
        sm = poly.get("specimen_mask")
        if sm is None:
            continue
        m = np.asarray(sm, dtype=bool)
        if m.shape != (h, w):
            continue
        combined = m.copy() if combined is None else (combined | m)
        n_rois += 1
    return combined, n_rois


def test_build_masked_matrix_keeps_parent_values_inside_mask_only():
    parent = np.array([[1.0, 2.0, np.nan], [4.0, 5.0, 6.0]], dtype=float)
    mask = np.array([[True, False, True], [True, True, False]], dtype=bool)
    out = _build_masked_matrix(parent, mask)
    assert out.shape == (2, 3)
    assert out[0, 0] == 1.0
    assert out[1, 0] == 4.0
    assert out[1, 1] == 5.0
    assert np.isnan(out[0, 1])
    assert np.isnan(out[1, 2])
    assert np.isnan(out[0, 2])  # parent NaN preserved inside mask


def test_combined_specimen_mask_ors_rois_and_ignores_manual_polygons():
    polygon_data = [
        {
            "name": "Specimen ROI 1",
            "specimen_mask": np.array([[True, False], [False, False]], dtype=bool),
        },
        {
            "name": "Specimen ROI 2",
            "specimen_mask": np.array([[False, True], [False, False]], dtype=bool),
        },
        {
            "name": "Manual ROI",
            "vertices": [(0, 0), (1, 0), (1, 1)],
        },
    ]
    mask, n_rois = _combined_specimen_mask((2, 2), polygon_data)
    assert n_rois == 2
    assert mask is not None
    assert mask.tolist() == [[True, True], [False, False]]


def test_build_masked_matrix_rejects_shape_mismatch():
    parent = np.zeros((2, 2), dtype=float)
    mask = np.ones((3, 3), dtype=bool)
    try:
        _build_masked_matrix(parent, mask)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "does not match" in str(exc)
