# -*- coding: utf-8 -*-
"""2D/3D geometry for brace orientation and clash checks. No Revit API.

All lengths in feet. Points are tuples. An Obstacle is a wall or a piece of
structural framing reduced to plan segments with a half width and a Z range.
"""
import math

SOUTH_WEST = (-math.sqrt(0.5), -math.sqrt(0.5))
AXIS_VECTORS = {'+X': (1.0, 0.0), '-X': (-1.0, 0.0), '+Y': (0.0, 1.0), '-Y': (0.0, -1.0)}


class Obstacle(object):
    def __init__(self, kind, label, segs, half, zmin, zmax):
        self.kind = kind          # 'wall' or 'framing'
        self.label = label        # text for the report
        self.segs = segs          # [((x1, y1), (x2, y2)), ...]
        self.half = half          # half width (feet)
        self.zmin, self.zmax = zmin, zmax

    def __repr__(self):
        return self.label


def _unit(v):
    ln = math.hypot(v[0], v[1])
    return (v[0] / ln, v[1] / ln) if ln > 1e-12 else (0.0, 0.0)


def _pt_seg(p, a, b):
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    ll = dx * dx + dy * dy
    t = 0.0 if ll < 1e-18 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / ll))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def _cross(o, a, b):
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def seg_seg_dist(a, b, c, d):
    """Shortest distance between 2D segments ab and cd."""
    d1, d2 = _cross(c, d, a), _cross(c, d, b)
    d3, d4 = _cross(a, b, c), _cross(a, b, d)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 and d2 and d3 and d4:
        return 0.0
    return min(_pt_seg(a, c, d), _pt_seg(b, c, d), _pt_seg(c, a, b), _pt_seg(d, a, b))


def side_options(pipe_dir, transverse, preferred=SOUTH_WEST):
    """Arm directions in plan, best (closest to preferred) first.
    Transverse arms are square to the pipe; longitudinal arms run along it."""
    d = _unit(pipe_dir)
    v = (-d[1], d[0]) if transverse else d
    opts = [v, (-v[0], -v[1])]
    opts.sort(key=lambda o: -(o[0] * preferred[0] + o[1] * preferred[1]))
    return opts


def rotation_angle(arm, axis_key):
    """Angle (radians, about +Z) that turns the family's arm axis onto arm."""
    loc = AXIS_VECTORS[axis_key]
    return math.atan2(arm[1], arm[0]) - math.atan2(loc[1], loc[0])


def arm_path(center, arm, rise, angle_deg):
    """Brace arm from the clamp centre up to the slab underside.
    center = (x, y, z) clamp centre; rise = slab underside z - z.
    Returns (start3d, end3d, horizontal reach)."""
    reach = rise / math.tan(math.radians(angle_deg)) if rise > 0 else 0.0
    end = (center[0] + arm[0] * reach, center[1] + arm[1] * reach, center[2] + max(rise, 0.0))
    return center, end, reach


def clashes(start, end, obstacles, clearance, samples=24):
    """Obstacles the arm passes through. Walls: the arm crosses the wall in plan
    within the wall's height. Framing: any point of the arm (including the
    attachment at the slab) is inside the member, grown by the clearance."""
    hits = []
    a2, b2 = (start[0], start[1]), (end[0], end[1])
    zlo, zhi = min(start[2], end[2]), max(start[2], end[2])
    for ob in obstacles:
        if ob.kind == 'wall':
            if ob.zmax < zlo or ob.zmin > zhi:
                continue
            if any(seg_seg_dist(a2, b2, s[0], s[1]) <= ob.half + clearance for s in ob.segs):
                hits.append(ob)
            continue
        for i in range(samples + 1):
            t = i / float(samples)
            p = (start[0] + (end[0] - start[0]) * t,
                 start[1] + (end[1] - start[1]) * t,
                 start[2] + (end[2] - start[2]) * t)
            if not (ob.zmin - clearance <= p[2] <= ob.zmax + clearance):
                continue
            if any(_pt_seg((p[0], p[1]), s[0], s[1]) <= ob.half + clearance for s in ob.segs):
                hits.append(ob)
                break
    return hits


def slide_offsets(max_slide, step):
    out = [0.0]
    k = 1
    while k * step <= max_slide + 1e-9:
        out += [k * step, -k * step]
        k += 1
    return out


def find_spot(station, length, point_at, rise_at, sides, clash_fn, angle_deg,
              max_slide, step=1.0 / 12.0):
    """Search slides (0, +1", -1", ...) and arm sides (preferred first) for a
    clash-free brace. point_at(s) -> clamp centre (x, y, z); rise_at(s) -> rise;
    clash_fn(start, end) -> list of things the arm hits.
    Returns dict: station, side, side_index, slide, clean, hits."""
    first_hits = None
    for off in slide_offsets(max_slide, step):
        s = station + off
        if s < -1e-9 or s > length + 1e-9:
            continue
        c = point_at(s)
        rise = rise_at(s)
        for i, side in enumerate(sides):
            st, en, _ = arm_path(c, side, rise, angle_deg)
            hits = clash_fn(st, en)
            if not hits:
                return {'station': s, 'side': side, 'side_index': i, 'slide': off,
                        'clean': True, 'hits': first_hits or []}
            if first_hits is None:
                first_hits = hits
    return {'station': station, 'side': sides[0], 'side_index': 0, 'slide': 0.0,
            'clean': False, 'hits': first_hits or []}
