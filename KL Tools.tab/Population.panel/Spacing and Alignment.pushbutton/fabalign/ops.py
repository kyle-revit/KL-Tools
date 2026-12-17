# -*- coding: utf-8 -*-
"""Alignment / spacing math. No Revit API - works on simple run objects.

A "run" object must expose (all lengths in FEET, Revit internal units):
    origin     (x, y, z)  point on the run axis
    direction  (x, y, z)  unit vector along the run
    half_v     vertical half-extent of the cross section (incl. insulation if used)
    half_lat   horizontal half-extent perpendicular to the run
"""
import math

PARALLEL_TOL = 0.0087    # ~0.5 degree (sine of angle)
HORIZONTAL_TOL = 0.0087  # max |dir.z| to count as horizontal
POS_TOL = 0.001          # ~1/64" - same lateral position / same elevation
MOVE_TOL = 1e-6          # deltas smaller than this are ignored


# ---------------------------------------------------------------- vectors
def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross_len(a, b):
    c = (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
    return math.sqrt(_dot(c, c))


def is_vertical(run):
    d = run.direction
    return math.sqrt(d[0] ** 2 + d[1] ** 2) < 1e-3


def is_horizontal(run):
    return abs(run.direction[2]) < HORIZONTAL_TOL


def is_parallel(a, b):
    return _cross_len(a.direction, b.direction) < PARALLEL_TOL


def lateral_axis(direction):
    """Horizontal unit vector perpendicular to the run (Z x d)."""
    x, y = -direction[1], direction[0]
    ln = math.sqrt(x * x + y * y)
    if ln < 1e-9:
        raise ValueError('Vertical runs are not supported.')
    return (x / ln, y / ln, 0.0)


def lateral_offset(run, ref_origin, n):
    return _dot(_sub(run.origin, ref_origin), n)


def top(run):
    return run.origin[2] + run.half_v


def bottom(run):
    return run.origin[2] - run.half_v


# ---------------------------------------------------------------- rows
def group_rows(runs, tol=POS_TOL):
    """Group runs into rows (tiers) whose vertical extents overlap."""
    rows = []
    for r in sorted(runs, key=bottom):
        if rows and bottom(r) < rows[-1]['top'] - tol:
            rows[-1]['runs'].append(r)
            rows[-1]['top'] = max(rows[-1]['top'], top(r))
        else:
            rows.append({'runs': [r], 'top': top(r)})
    return [row['runs'] for row in rows]


# ---------------------------------------------------------------- elevation
def _dz_to(run, target_z, align_top):
    return target_z - (top(run) if align_top else bottom(run))


def elevation_to_z(runs, target_z, align_top):
    """All runs: top (or bottom) to an absolute Z. Returns {run: dz}."""
    return dict((r, _dz_to(r, target_z, align_top)) for r in runs)


def elevation_to_levels(runs, level_z_of, offset, align_top):
    """Each run: top/bottom = its reference level elevation + offset."""
    out = {}
    for r in runs:
        lz = level_z_of(r)
        if lz is not None:
            out[r] = _dz_to(r, lz + offset, align_top)
    return out


def elevation_to_run(stationary, runs, align_top, multi_rows=False, offset=0.0):
    """Align runs to the top/bottom of the stationary run.

    multi_rows: runs are grouped into rows (tiers). The stationary's row aligns
    to the stationary; every other row aligns to its member laterally closest
    to the stationary.
    """
    target = (top(stationary) if align_top else bottom(stationary)) + offset
    if not multi_rows:
        return elevation_to_z(runs, target, align_top)
    n = lateral_axis(stationary.direction)
    out = {}
    for row in group_rows(list(runs) + [stationary]):
        if stationary in row:
            members = [r for r in row if r is not stationary]
            out.update(elevation_to_z(members, target, align_top))
        else:
            ref = min(row, key=lambda r: abs(lateral_offset(r, stationary.origin, n)))
            row_target = (top(ref) if align_top else bottom(ref)) + offset
            out.update(elevation_to_z(row, row_target, align_top))
    return out


def shift_z(run, dz):
    """Update a run's stored origin after an elevation move."""
    x, y, z = run.origin
    run.origin = (x, y, z + dz)


# ---------------------------------------------------------------- spacing
def make_spacing_fn(mode, value, rounding=0.0):
    """Return fn(half_a, half_b) -> center-to-center distance (feet).

    mode 'edge'    : half_a + gap + half_b, rounded up      (value = gap)
    mode 'dynamic' : half_a + padding + half_b, rounded up  (value = padding;
                     halves are grid ODs / 2)
    mode 'equal'   : fixed center-to-center value           (value = spacing)
    rounding in feet; 0 disables.
    """
    def _round(v):
        if rounding and rounding > 0:
            return math.ceil(v / rounding - 1e-9) * rounding
        return v

    if mode in ('edge', 'dynamic'):
        return lambda ha, hb: _round(ha + value + hb)
    if mode == 'equal':
        return lambda ha, hb: value
    raise ValueError('Unknown spacing mode: %s' % mode)


def _columns(items, tol):
    """items: [(run, s)] -> [[s, [(run, s)...], max_half_lat]] sorted by s."""
    cols = []
    for run, s in sorted(items, key=lambda it: it[1]):
        if cols and abs(s - cols[-1][0]) <= tol:
            cols[-1][1].append((run, s))
            cols[-1][2] = max(cols[-1][2], run.half_lat)
        else:
            cols.append([s, [(run, s)], run.half_lat])
    return cols


def _space_group(stat_half, items, fn, tol, stacked_is_anchor):
    deltas, stacked = {}, []
    cols = _columns(items, tol)
    prev_pos = prev_neg = stat_half
    for col in cols:
        if abs(col[0]) <= tol:
            if stacked_is_anchor:
                prev_pos = prev_neg = col[2]
                for r, _ in col[1]:
                    deltas[r] = 0.0
            else:
                stacked.extend(r for r, _ in col[1])
    pos = 0.0
    for col in [c for c in cols if c[0] > tol]:
        pos += fn(prev_pos, col[2])
        for r, s in col[1]:
            deltas[r] = pos - s
        prev_pos = col[2]
    neg = 0.0
    for col in reversed([c for c in cols if c[0] < -tol]):
        neg -= fn(prev_neg, col[2])
        for r, s in col[1]:
            deltas[r] = neg - s
        prev_neg = col[2]
    return deltas, stacked


def spacing_deltas(stationary, runs, fn, multi_rows=False, tol=POS_TOL):
    """Lateral spacing outward from the stationary run, on both sides.

    Returns (deltas, stacked, axis): deltas = {run: lateral move (feet)},
    stacked = runs skipped because they sit directly above/below the stationary,
    axis = lateral unit vector the deltas are measured along.

    Runs at the same lateral position (stacked on each other) move together.
    multi_rows: each row (tier) is spaced separately from the stationary's
    lateral position; a run directly above/below the stationary anchors its row.
    """
    n = lateral_axis(stationary.direction)
    items = [(r, lateral_offset(r, stationary.origin, n)) for r in runs]
    if not multi_rows:
        deltas, stacked = _space_group(stationary.half_lat, items, fn, tol, False)
        return deltas, stacked, n
    deltas, stacked = {}, []
    for row in group_rows(runs):
        row_items = [it for it in items if it[0] in row]
        d, s = _space_group(stationary.half_lat, row_items, fn, tol, True)
        deltas.update(d)
        stacked.extend(s)
    return deltas, stacked, n
