# -*- coding: utf-8 -*-
"""Pure logic for Check Hanger Spacing (no Revit API - testable anywhere).

Rules come from hanger_spacing_rules.csv (one row per material + size range,
first match wins):

    Material          text found anywhere in the pipe's fabrication material
                      name (case-insensitive); blank or * = any material
    MaxSize_in        largest nominal size (inches) the row covers
    MaxSpacing_ft     max distance between hangers, and from a run end to the
                      first hanger
    EndMax_in         (optional) max distance from each pipe joint/end to a
                      hanger - cast iron: 18"
    EachJointOver_ft  (optional) pipe pieces longer than this need a hanger at
                      EACH joint; shorter pieces need one at every other joint
                      - cast iron: 4'
    Note              free text

Stations are distances in feet along a straight run.
IronPython 2.7 compatible.
"""
import csv
import io
import re

JOINT_MERGE_FT = 0.5     # piece ends closer than this are one joint (a coupling)

COLUMNS = ["Material", "MaxSize_in", "MaxSpacing_ft", "EndMax_in", "EachJointOver_ft", "Note"]


# ---------------------------------------------------------------- sizes
_FRACTION = re.compile(r'^\s*(?:(\d+(?:\.\d+)?)\s*[- ]\s*)?(\d+)\s*/\s*(\d+)')
_DECIMAL = re.compile(r'^\s*(\d+(?:\.\d+)?)')


def parse_size(text):
    """Nominal inches from a fabrication size string: '4"', '1 1/2"', '1-1/2"o',
    '3/4"', '2.5', '4"x2"' (first size). None if it can't be read."""
    if text is None:
        return None
    t = u"%s" % text
    t = t.replace(u'\u00f8', u'').replace(u'\u00d8', u'').replace(u'\u2033', u'"')
    m = _FRACTION.match(t)
    if m:
        whole = float(m.group(1)) if m.group(1) else 0.0
        den = float(m.group(3))
        if den == 0:
            return None
        return whole + float(m.group(2)) / den
    m = _DECIMAL.match(t)
    if m:
        return float(m.group(1))
    return None


def fmt_ft(ft):
    """3.5 -> 3'-6"   0.5 -> 6"   (nearest 1/4")."""
    neg = ft < 0
    total = int(round(abs(ft) * 48.0))   # quarter inches
    feet, rem = divmod(total, 48)
    inch, q = divmod(rem, 4)
    frac = {0: '', 1: ' 1/4', 2: ' 1/2', 3: ' 3/4'}[q]
    s = ('%d\'-%d%s"' % (feet, inch, frac)) if feet else ('%d%s"' % (inch, frac))
    return ('-' + s) if neg else s


# ---------------------------------------------------------------- rules
def _num(v):
    v = (u"%s" % (v if v is not None else u"")).strip()
    if not v:
        return None
    return float(v)


def parse_rules(text):
    """Rules from CSV text -> list of dicts. Raises ValueError on bad rows."""
    rows = []
    reader = csv.DictReader(io.StringIO(text))
    for i, r in enumerate(reader):
        line = i + 2
        mat = (r.get("Material") or u"").strip()
        if mat.startswith(u"#"):
            continue                      # comment row
        try:
            rule = {
                "material": mat,
                "max_size": _num(r.get("MaxSize_in")),
                "spacing": _num(r.get("MaxSpacing_ft")),
                "end_max": _num(r.get("EndMax_in")),
                "each_joint_over": _num(r.get("EachJointOver_ft")),
                "note": (r.get("Note") or u"").strip(),
                "line": line,
            }
        except ValueError:
            raise ValueError("Row %d: a number column has text in it." % line)
        if rule["max_size"] is None or rule["spacing"] is None:
            raise ValueError("Row %d: MaxSize_in and MaxSpacing_ft are required." % line)
        if rule["spacing"] <= 0:
            raise ValueError("Row %d: MaxSpacing_ft must be more than 0." % line)
        if rule["end_max"] is not None:
            rule["end_max"] = rule["end_max"] / 12.0          # store in feet
        rows.append(rule)
    return rows


def load_rules(path):
    with io.open(path, "r", encoding="utf-8-sig") as f:
        return parse_rules(f.read())


def match_rule(rules, material, size_in):
    """First row whose material text is in the material name and whose
    MaxSize covers the size. None = not in the table (not checked)."""
    m = (material or u"").lower()
    if size_in is None:
        return None
    for r in rules:
        key = r["material"].lower()
        if key not in (u"", u"*") and key not in m:
            continue
        if size_in <= r["max_size"] + 1e-6:
            return r
    return None


def describe(rule):
    s = u"max %s between hangers" % fmt_ft(rule["spacing"])
    if rule["end_max"] is not None:
        s += u", hanger within %s of each joint" % fmt_ft(rule["end_max"])
    if rule["each_joint_over"] is not None:
        s += u" (pieces over %s: every joint, shorter: every other joint)" % fmt_ft(
            rule["each_joint_over"])
    return s


# ---------------------------------------------------------------- checks
def gap_issues(length, hangers, spacing):
    """Gaps between consecutive hangers on a run that exceed the max spacing.
    hangers: sorted [(station, id)]. Returns [(station_a, id_a, station_b, id_b, gap)]."""
    out = []
    for (sa, ia), (sb, ib) in zip(hangers, hangers[1:]):
        gap = sb - sa
        if gap > spacing + 1e-6:
            out.append((sa, ia, sb, ib, gap))
    return out


def end_gaps(length, hangers):
    """Distance from run start to the first hanger and from the last hanger to
    the run end. (None, None) if the run has no hangers."""
    if not hangers:
        return None, None
    return max(0.0, hangers[0][0]), max(0.0, length - hangers[-1][0])


COUPLING_TOL_FT = 2.0 / 12.0   # a hanger this far past the joint (on the coupling) still counts


def joints_from_pieces(pieces):
    """pieces: [(start, end, piece_id)] stations of each straight in the run.
    Returns sorted joints [{'station', 'before', 'after', 'before_id',
    'after_id', 'pieces'}]: before/after are the lengths of the pipe pieces
    ending / starting at the joint (0 at a run end, i.e. a fitting or open end)."""
    ends = []
    for s0, s1, pid in pieces:
        a, b = min(s0, s1), max(s0, s1)
        ends.append((a, 'start', b - a, pid))
        ends.append((b, 'end', b - a, pid))
    ends.sort(key=lambda e: e[0])
    joints = []
    for st, side, plen, pid in ends:
        if joints and st - joints[-1]['station'] <= JOINT_MERGE_FT:
            j = joints[-1]
        else:
            j = {'station': st, 'before': 0.0, 'after': 0.0, 'before_id': None,
                 'after_id': None, 'pieces': []}
            joints.append(j)
        if side == 'end' and plen >= j['before']:
            j['before'], j['before_id'] = plen, pid
        elif side == 'start' and plen >= j['after']:
            j['after'], j['after_id'] = plen, pid
        j['pieces'].append(pid)
    return joints


def _nearest_on_side(stations, joint, length, side):
    """Distance from the joint to the nearest hanger ON the pipe piece on that
    side of it (a hanger on the coupling itself also counts). None if none."""
    best = None
    for s in stations:
        if side == 'before':
            ok = joint - length - 1e-6 <= s <= joint + COUPLING_TOL_FT
        else:
            ok = joint - COUPLING_TOL_FT <= s <= joint + length + 1e-6
        if ok:
            d = abs(s - joint)
            if best is None or d < best:
                best = d
    return best


def joint_issues(joints, hangers, end_max, each_joint_over):
    """Cast-iron joint support, measured from the end of each pipe piece.
    - A piece longer than each_joint_over needs a hanger ON THAT PIECE within
      end_max of each of its ends (a hanger on the next pipe doesn't count).
    - Where the pieces on both sides are that short or shorter, the joint may
      go unsupported as long as two such joints in a row aren't ('every other
      joint'); any hanger within end_max of the joint supports it.
    If each_joint_over is None, every piece end needs its own hanger.
    Returns [(joint, reason, nearest_distance_or_None, piece_id)], reason
    'each' (piece end) or 'every_other'."""
    out = []
    prev_unsupported = False
    stations = [h[0] for h in hangers]
    for j in joints:
        st = j['station']
        sides = [(side, j[side], j[side + '_id']) for side in ('before', 'after')
                 if j[side] > 0]
        long_sides = [x for x in sides
                      if each_joint_over is None or x[1] > each_joint_over + 1e-6]
        if long_sides:
            for side, plen, pid in long_sides:
                near = _nearest_on_side(stations, st, plen, side)
                if near is None or near > end_max + 1e-6:
                    out.append((j, 'each', near, pid))
            prev_unsupported = False
            continue
        near = min([abs(s - st) for s in stations]) if stations else None
        if near is not None and near <= end_max + 1e-6:
            prev_unsupported = False
        elif prev_unsupported:
            pid = j['after_id'] or j['before_id']
            out.append((j, 'every_other', near, pid))
            prev_unsupported = False
        else:
            prev_unsupported = True
    return out


def cross_gap(gap_a, gap_b, link):
    """Hanger-to-hanger distance across a fitting joining two runs: the end gap
    on each run plus the distance between the two run ends (the fitting)."""
    return gap_a + link + gap_b
