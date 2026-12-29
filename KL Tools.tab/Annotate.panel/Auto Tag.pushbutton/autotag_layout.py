# -*- coding: utf-8 -*-
"""Pure 2D layout for Auto Tag (no Revit API - testable anywhere).

Everything is in view coordinates (feet along the view's right / up
directions). A rect is (xmin, ymin, xmax, ymax); a segment is ((x0, y0), (x1, y1)).

choose_spot() tries candidate tag positions around an element, nearest first,
and returns the first one where:
  - the tag box doesn't overlap any occupied box (other tags, text, dimensions...)
  - the tag box isn't crossed by any existing leader
  - its own leader (if any) doesn't cross an occupied box or another leader
  - optional: the tag box doesn't sit on a model element (pipes, ducts, walls,
    equipment...). Model elements are "shapes": ("r", rect, id) for a box or
    ("b", (p0, p1, half_width), id) for a line element with a width (band).
    A leader may cross a model element if it has to, but clear routes win.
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


# ---------------------------------------------------------------- distances / shapes
def dist_pt_seg(p, s):
    a, b = s
    dx, dy = b[0] - a[0], b[1] - a[1]
    dd = dx * dx + dy * dy
    t = 0.0 if dd < 1e-18 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / dd))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def dist_seg_seg(s, t):
    if segments_cross(s, t):
        return 0.0
    return min(dist_pt_seg(s[0], t), dist_pt_seg(s[1], t), dist_pt_seg(t[0], s), dist_pt_seg(t[1], s))


def dist_seg_rect(s, r):
    if segment_hits_rect(s, r):
        return 0.0
    corners = [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]
    d = min(dist_pt_seg(c, s) for c in corners)
    for p in s:
        q = nearest_on_rect(p, r)
        d = min(d, math.hypot(p[0] - q[0], p[1] - q[1]))
    return d


def shape_bbox(sh):
    if sh[0] == "r":
        return sh[1]
    (p0, p1, hw) = sh[1]
    return (min(p0[0], p1[0]) - hw, min(p0[1], p1[1]) - hw,
            max(p0[0], p1[0]) + hw, max(p0[1], p1[1]) + hw)


def rect_hits_shape(r, sh):
    if sh[0] == "r":
        return overlap_area(r, sh[1]) > 0
    p0, p1, hw = sh[1]
    return dist_seg_rect((p0, p1), r) < hw


def seg_hits_shape(seg, sh):
    if sh[0] == "r":
        return segment_hits_rect(seg, sh[1])
    p0, p1, hw = sh[1]
    return dist_seg_seg(seg, (p0, p1)) < hw


def point_in_shape(p, sh):
    if sh[0] == "r":
        return point_in_rect(p, sh[1])
    p0, p1, hw = sh[1]
    return dist_pt_seg(p, (p0, p1)) <= hw


def beside_shape_candidates(anchors, w, h, gap, own):
    """Tag just outside the element's own shape (no leader): both sides of a line
    element, or above / below / right / left of a box."""
    out = []
    if own is None:
        return out
    if own[0] == "b":
        p0, p1, hw = own[1]
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        ln = math.hypot(dx, dy)
        if ln < 1e-9:
            return out
        nx, ny = -dy / ln, dx / ln
        if ny < 0 or (abs(ny) < 1e-9 and nx < 0):
            nx, ny = -nx, -ny              # "up" side first
        # the clear space is a box around the tag, so on a slant its corner reaches further
        d = hw + (gap + w / 2.0) * abs(nx) + (gap + h / 2.0) * abs(ny) + 1e-6
        for a in anchors:
            out.append((a, (a[0] + nx * d, a[1] + ny * d)))
            out.append((a, (a[0] - nx * d, a[1] - ny * d)))
        return out
    r = own[1]
    for a in anchors:
        out += [(a, (a[0], r[3] + gap + h / 2.0)), (a, (a[0], r[1] - gap - h / 2.0)),
                (a, (r[2] + gap + w / 2.0, a[1])), (a, (r[0] - gap - w / 2.0, a[1]))]
    return out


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


def score(anchor, center, w, h, leader, occupied, segments, gap, model=()):
    """(annotation penalty, model penalty, soft penalty, leader segment or None).
    All zero = clear. Soft = the leader crosses a model element (allowed)."""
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
    mod = soft = 0.0
    if model:
        rg = grow(r, gap)
        for sh in model:
            if rect_hits_shape(rg, sh):
                mod += 1.0
            elif seg is not None and not point_in_shape(anchor, sh) and seg_hits_shape(seg, sh):
                soft += 1.0
    return pen, mod, soft, seg


def choose_spot(anchors, w, h, occupied, segments, mode, max_leader, gap, model=None, own=None):
    """Pick a tag position. Returns dict(center, rect, leader(bool), segment, ok, penalty,
    on_annotation, on_model). model = shapes to keep the tag off (None = don't check);
    own = the tagged element's own shape (also kept clear when model is given)."""
    model = list(model or [])
    if own is not None:
        model.append(own)
    plans = []
    if mode in (LEADER_NONE, LEADER_NEEDED):
        plans += [(a, c, False) for a, c in beside_shape_candidates(anchors, w, h, gap, own)]
        plans += [(a, c, False) for a, c in no_leader_candidates(anchors, w, h, gap)]
    if mode in (LEADER_NEEDED, LEADER_ALWAYS) and max_leader > 0:
        plans += [(a, c, True) for a, c in leader_candidates(anchors, w, h, gap, max_leader)]
    best = None
    for a, c, lead in plans:
        ann, mod, soft, seg = score(a, c, w, h, lead, occupied, segments, gap, model)
        key = (ann > 0, ann, mod, soft)
        if key == (False, 0.0, 0.0, 0.0):
            return dict(center=c, rect=rect_at(c, w, h), leader=lead, segment=seg,
                        ok=True, penalty=0.0, on_annotation=False, on_model=False)
        if best is None or key < best[0]:
            best = (key, a, c, lead, seg)
    if best is None:
        a = anchors[0]
        return dict(center=a, rect=rect_at(a, w, h), leader=False, segment=None,
                    ok=False, penalty=float("inf"), on_annotation=True, on_model=False)
    key, a, c, lead, seg = best
    on_ann, on_mod = key[1] > 0, key[2] > 0
    return dict(center=c, rect=rect_at(c, w, h), leader=lead, segment=seg,
                ok=not (on_ann or on_mod), penalty=key[1] + key[2] + key[3] * 0.001,
                on_annotation=on_ann, on_model=on_mod)


class Grid(object):
    """Spatial index so each tag only looks at what's near it."""
    def __init__(self, cell):
        self.cell = max(float(cell), 1e-3)
        self.cells = {}
        self.big = []                     # things spanning too many cells
        self.n = 0

    def _keys(self, r):
        c = self.cell
        return (int(math.floor(r[0] / c)), int(math.floor(r[1] / c)),
                int(math.floor(r[2] / c)), int(math.floor(r[3] / c)))

    def add(self, kind, item, bbox):
        self.n += 1
        entry = (self.n, kind, item)
        i0, j0, i1, j1 = self._keys(bbox)
        if (i1 - i0 + 1) * (j1 - j0 + 1) > 4000:
            self.big.append(entry)
            return
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                self.cells.setdefault((i, j), []).append(entry)

    def query(self, r):
        """{kind: [items]} for everything whose box is in cells touching r."""
        seen = set()
        out = {}
        i0, j0, i1, j1 = self._keys(r)
        lists = [self.big]
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                lst = self.cells.get((i, j))
                if lst:
                    lists.append(lst)
        for lst in lists:
            for n, kind, item in lst:
                if n not in seen:
                    seen.add(n)
                    out.setdefault(kind, []).append(item)
        return out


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
