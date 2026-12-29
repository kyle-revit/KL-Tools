# -*- coding: utf-8 -*-
"""Pure 2D layout for Auto Tag (no Revit API - testable anywhere).

Everything is in view coordinates (feet along the view's right / up
directions). A rect is (xmin, ymin, xmax, ymax); a segment is ((x0, y0), (x1, y1)).

choose_spot() tries candidate tag positions around an element, nearest first,
and returns the first one where:
  - the tag box doesn't overlap any occupied box (other tags, text, dimensions...)
  - the tag box isn't crossed by any existing leader
  - its own leader (if any) doesn't cross an occupied box or another leader
If nothing is clear it returns the least-bad spot and ok=False.
IronPython 2.7 compatible.
"""
import math

LEADER_NONE = "None"
LEADER_NEEDED = "When needed"
LEADER_ALWAYS = "Always"
LEADER_MODES = [LEADER_NONE, LEADER_NEEDED, LEADER_ALWAYS]

# leader directions to try, in order of preference (degrees, 0 = right, 90 = up)
LEADER_ANGLES = [45, 135, -45, -135, 90, -90, 0, 180, 22.5, 157.5, -22.5, -157.5, 67.5,
                 112.5, -67.5, -112.5]


def rect_at(center, w, h):
    return (center[0] - w / 2.0, center[1] - h / 2.0, center[0] + w / 2.0, center[1] + h / 2.0)


def grow(r, d):
    return (r[0] - d, r[1] - d, r[2] + d, r[3] + d)


def overlap_area(a, b):
    dx = min(a[2], b[2]) - max(a[0], b[0])
    dy = min(a[3], b[3]) - max(a[1], b[1])
    if dx <= 0 or dy <= 0:
        return 0.0
    return dx * dy


def _orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def segments_cross(s, t):
    """Proper crossing of two segments (touching at an end doesn't count)."""
    p1, p2 = s
    p3, p4 = t
    d1 = _orient(p3, p4, p1)
    d2 = _orient(p3, p4, p2)
    d3 = _orient(p1, p2, p3)
    d4 = _orient(p1, p2, p4)
    return ((d1 > 1e-12 and d2 < -1e-12) or (d1 < -1e-12 and d2 > 1e-12)) and \
           ((d3 > 1e-12 and d4 < -1e-12) or (d3 < -1e-12 and d4 > 1e-12))


def point_in_rect(p, r):
    return r[0] <= p[0] <= r[2] and r[1] <= p[1] <= r[3]


def segment_hits_rect(s, r):
    """True if segment s passes through rect r."""
    a, b = s
    if point_in_rect(a, r) or point_in_rect(b, r):
        return True
    if max(a[0], b[0]) < r[0] or min(a[0], b[0]) > r[2] or \
            max(a[1], b[1]) < r[1] or min(a[1], b[1]) > r[3]:
        return False
    corners = [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]
    for i in range(4):
        if segments_cross(s, (corners[i], corners[(i + 1) % 4])):
            return True
    return False


def nearest_on_rect(p, r):
    """Closest point of rect r to point p (where a leader meets the tag)."""
    return (min(max(p[0], r[0]), r[2]), min(max(p[1], r[1]), r[3]))


def no_leader_candidates(anchors, w, h, gap):
    """Tag right at the element: above, below, on it, right, left of each anchor."""
    out = []
    for a in anchors:
        up = h / 2.0 + gap
        side = w / 2.0 + gap
        for dx, dy in ((0, up), (0, -up), (0, 0), (side, 0), (-side, 0)):
            out.append((a, (a[0] + dx, a[1] + dy)))
    return out


def leader_candidates(anchors, w, h, gap, max_leader, step=None):
    """Tag away from the element on a leader, nearest rings first, up to max_leader
    (measured from the element to the nearest point of the tag box)."""
    step = step or max(h, gap, 1e-3)
    rings = []
    d = h + gap
    while d <= max_leader + 1e-9:
        rings.append(d)
        d += step
    if not rings and max_leader > 0:
        rings = [max_leader]
    out = []
    for d in rings:
        for a in anchors:
            for ang in LEADER_ANGLES:
                t = math.radians(ang)
                ux, uy = math.cos(t), math.sin(t)
                # put the tag box so its nearest edge is d away from the anchor
                cx = a[0] + ux * (d + abs(ux) * w / 2.0)
                cy = a[1] + uy * (d + abs(uy) * h / 2.0)
                out.append((a, (cx, cy)))
    return out


def score(anchor, center, w, h, leader, occupied, segments, gap):
    """(penalty, leader segment or None). penalty 0 = clear."""
    r = rect_at(center, w, h)
    rg = grow(r, gap)
    pen = 0.0
    for o in occupied:
        pen += overlap_area(rg, o) * 100.0
    for s in segments:
        if segment_hits_rect(s, r):
            pen += 1.0
    seg = None
    if leader:
        tip = nearest_on_rect(anchor, r)
        seg = (anchor, tip)
        for o in occupied:
            # a box the element itself sits under can't be avoided at the start
            if not point_in_rect(anchor, o) and segment_hits_rect(seg, o):
                pen += 1.0
        for s in segments:
            if segments_cross(seg, s):
                pen += 1.0
    return pen, seg


def choose_spot(anchors, w, h, occupied, segments, mode, max_leader, gap):
    """Pick a tag position. Returns dict(center, rect, leader(bool), segment, ok, penalty)."""
    plans = []
    if mode in (LEADER_NONE, LEADER_NEEDED):
        plans += [(a, c, False) for a, c in no_leader_candidates(anchors, w, h, gap)]
    if mode in (LEADER_NEEDED, LEADER_ALWAYS) and max_leader > 0:
        plans += [(a, c, True) for a, c in leader_candidates(anchors, w, h, gap, max_leader)]
    best = None
    for a, c, lead in plans:
        pen, seg = score(a, c, w, h, lead, occupied, segments, gap)
        if pen <= 0:
            return dict(center=c, rect=rect_at(c, w, h), leader=lead, segment=seg,
                        ok=True, penalty=0.0)
        if best is None or pen < best[0]:
            best = (pen, a, c, lead, seg)
    if best is None:
        a = anchors[0]
        return dict(center=a, rect=rect_at(a, w, h), leader=False, segment=None,
                    ok=False, penalty=float("inf"))
    pen, a, c, lead, seg = best
    return dict(center=c, rect=rect_at(c, w, h), leader=lead, segment=seg, ok=False, penalty=pen)


def anchors_along(p0, p1, count=5):
    """Points along an element's line (for pipes etc.), middle first."""
    if count <= 1:
        return [((p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0)]
    fr = [0.5]
    k = 1
    while len(fr) < count:
        off = 0.5 * k / (count // 2 + 1)
        fr += [0.5 - off, 0.5 + off]
        k += 1
    fr = fr[:count]
    return [(p0[0] + (p1[0] - p0[0]) * f, p0[1] + (p1[1] - p0[1]) * f) for f in fr]
