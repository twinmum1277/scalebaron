"""Detect Iolite pixels-per-spot duplication in an exported matrix.

Pixels per spot above 1 copies each laser reading into an N by N square of
identical cells. Those squares cover the sample, so the run length of equal
values is N along both rows and columns.
"""

import numpy as np


def repeated_square_factor(matrix, min_cell_fraction=0.8, min_runs=4):
    """Return N when finite cells are sample-wide copies of N by N squares.

    Returns None for an empty matrix, a one-cell-per-reading matrix, or a
    pattern that is not the same square size on both axes.
    """
    values = np.asarray(matrix, dtype=float)
    if values.ndim != 2 or values.size == 0:
        return None
    height, width = values.shape
    if height < 2 or width < 2:
        return None
    if np.isfinite(values).sum() < min_runs:
        return None

    horizontal = _dominant_run_length(
        _finite_run_lengths(values, axis=1),
        min_cell_fraction,
        min_runs,
    )
    vertical = _dominant_run_length(
        _finite_run_lengths(values, axis=0),
        min_cell_fraction,
        min_runs,
    )
    if horizontal is None or horizontal != vertical:
        return None
    if horizontal >= height or horizontal >= width:
        return None
    return int(horizontal)


def _finite_run_lengths(values, axis):
    """Lengths of consecutive equal finite cells along one axis."""
    lines = values if axis == 1 else values.T
    lengths = []
    for line in lines:
        finite = np.isfinite(line)
        if not finite.any():
            continue
        changed = np.empty(line.size, dtype=bool)
        changed[0] = True
        changed[1:] = (line[1:] != line[:-1]) | (finite[1:] != finite[:-1])
        starts = np.flatnonzero(changed)
        ends = np.empty(starts.size, dtype=int)
        ends[:-1] = starts[1:]
        ends[-1] = line.size
        run_lengths = ends - starts
        lengths.extend(int(n) for n in run_lengths[finite[starts]])
    return lengths


def _dominant_run_length(lengths, min_cell_fraction, min_runs):
    """Run length that contains most finite cells, when it is a repeated square."""
    if not lengths:
        return None
    covered = {}
    runs = {}
    for length in lengths:
        covered[length] = covered.get(length, 0) + length
        runs[length] = runs.get(length, 0) + 1
    total_cells = sum(covered.values())
    factor = max(covered, key=covered.get)
    if factor <= 1:
        return None
    if runs[factor] < min_runs:
        return None
    if covered[factor] / total_cells < min_cell_fraction:
        return None
    return factor
