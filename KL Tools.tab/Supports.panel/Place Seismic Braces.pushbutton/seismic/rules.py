# -*- coding: utf-8 -*-
"""Seismic brace rule set: defaults, validation, table lookup and spacing plan.

No Revit API here. Lengths in the settings are stored as text (e.g. 40' 0",
3") and parsed to FEET with to_ft(). Pipe sizes are nominal INCHES.
"""
import copy
import json

from seismic.units import parse_inches

TABLE_COLUMNS = [
    # key,            header
    ('material',      'Material (blank or * = any)'),
    ('min_size',      'Min Size'),
    ('max_size',      'Max Size'),
    ('t_spacing',     'Max Transverse Spacing'),
    ('l_spacing',     'Max Longitudinal Spacing'),
    ('t_end',         'Transverse Max From End/Turn'),
    ('l_end',         'Longitudinal Max From End/Turn'),
    ('hanger_offset', 'Offset From Hanger'),
]

# PLACEHOLDER values - replace with the manufacturer's numbers.
DEFAULTS = {
    'version': 2,
    'transverse_family': 'Hanger_Badger_SeismicSupport_RiserClamp_Transverse_SI',
    'transverse_type': 'Standard',
    'longitudinal_family': 'Hanger_Badger_SeismicSupport_RiserClamp_Longitudinal_SI',
    'longitudinal_type': 'Standard',
    'transverse_arm_axis': '+X',
    'longitudinal_arm_axis': '+Y',
    'brace_angle': '45',
    'hanger_prefix': 'Hanger_',
    'min_rod_length': '1\' 0"',
    'shared_brace': True,
    'shared_max_from_turn': '2\' 0"',
    'max_slide': '6"',
    'clearance': '1"',
    'default_slab_depth': '6"',
    'existing_tolerance': '2"',
    'min_run_length': '0"',
    'include_insulation': False,
    'aoi_elongated': False,
    'aoi_parallel': True,
    'aoi_perpendicular': False,
    'aoi_diameter': '6"',
    'aoi_height': '1/4"',
    'table': [
        {'material': '*', 'min_size': '2 1/2"', 'max_size': '12"',
         't_spacing': '40\' 0"', 'l_spacing': '80\' 0"',
         't_end': '10\' 0"', 'l_end': '20\' 0"', 'hanger_offset': '3"'},
    ],
}

LENGTH_KEYS = ['min_rod_length', 'shared_max_from_turn', 'max_slide', 'clearance',
               'default_slab_depth', 'existing_tolerance', 'min_run_length',
               'aoi_diameter', 'aoi_height']
ARM_AXES = ['+X', '-X', '+Y', '-Y']


def to_ft(text):
    return parse_inches(text) / 12.0


def to_in(text):
    return parse_inches(text)


def merged(data):
    """Defaults overlaid with stored/imported values (unknown keys dropped)."""
    out = copy.deepcopy(DEFAULTS)
    if data:
        for k in DEFAULTS:
            if k in data:
                out[k] = data[k]
        # v1 assumed the longitudinal family's arm ran along +X; it runs along Y.
        if int(data.get('version', 1) or 1) < 2 and out['longitudinal_arm_axis'] in ('+X', '-X'):
            out['longitudinal_arm_axis'] = '+Y' if out['longitudinal_arm_axis'] == '+X' else '-Y'
    out['version'] = DEFAULTS['version']
    return out


def validate(s):
    """Raise ValueError listing every bad value."""
    errs = []
    for k in LENGTH_KEYS:
        try:
            if to_in(s[k]) < 0:
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            errs.append(u'%s: "%s"' % (k, s.get(k)))
    try:
        a = float(s['brace_angle'])
        if not 10 <= a <= 80:
            raise ValueError()
    except (ValueError, TypeError, KeyError):
        errs.append(u'Brace angle must be 10 to 80 degrees')
    for k in ('transverse_arm_axis', 'longitudinal_arm_axis'):
        if s.get(k) not in ARM_AXES:
            errs.append(u'%s must be one of %s' % (k, ARM_AXES))
    if not s.get('table'):
        errs.append(u'The spacing table is empty')
    for i, row in enumerate(s.get('table') or []):
        for key, head in TABLE_COLUMNS[1:]:
            try:
                v = to_in(row.get(key, ''))
                if v < 0 or (key in ('t_spacing', 'l_spacing') and v <= 0):
                    raise ValueError()
            except (ValueError, TypeError):
                errs.append(u'Table row %d, %s: "%s"' % (i + 1, head, row.get(key)))
        try:
            if to_in(row['min_size']) > to_in(row['max_size']):
                errs.append(u'Table row %d: Min Size is larger than Max Size' % (i + 1))
        except (ValueError, TypeError, KeyError):
            pass
    if errs:
        raise ValueError(u'Invalid settings:\n' + u'\n'.join(errs))
    return s


def dumps(s):
    return json.dumps(s, indent=2, sort_keys=True)


def loads(text):
    return merged(json.loads(text))


# ---------------------------------------------------------------- lookup
def match_rule(table, material, nominal_in, tol=0.01):
    """First table row whose material matches (row text contained in the pipe's
    material, case-insensitive; blank or * = any) and whose size range holds
    the nominal size. None if no row applies (= exempt / not covered)."""
    mat = (material or u'').lower()
    for row in table:
        key = (row.get('material') or u'').strip().lower()
        if key not in (u'', u'*') and key not in mat:
            continue
        try:
            lo, hi = to_in(row['min_size']), to_in(row['max_size'])
        except (ValueError, KeyError):
            continue
        if lo - tol <= nominal_in <= hi + tol:
            return row
    return None


# ---------------------------------------------------------------- planning
def plan(length, end_dist, spacing, candidates, anchors=(), eps=1e-6):
    """Choose brace stations along a run of the given length (all in feet).

    Rules: first brace within end_dist of the start, last within end_dist of
    the end, no gap larger than spacing.
    candidates : stations where a new brace may go (e.g. next to hangers)
    anchors    : stations that already count as braces (existing braces, or a
                 brace on the next run that also serves this one); preferred.
    Returns (new_stations, issues) - issues are text notes on rule breaks.
    """
    end_dist = min(end_dist, spacing)
    cands = sorted(set(c for c in candidates if -eps <= c <= length + eps))
    anch = sorted(set(a for a in anchors if -eps <= a <= length + eps))
    cur = end_dist - spacing                 # virtual brace before the start
    target = length + spacing - end_dist     # virtual brace past the end
    new, issues = [], []
    guard = 0
    while target - cur > spacing + eps and guard < 10000:
        guard += 1
        reach = cur + spacing
        a_in = [a for a in anch if cur + eps < a <= reach + eps]
        if a_in:
            cur = a_in[-1]
            continue
        c_in = [c for c in cands if cur + eps < c <= reach + eps]
        if c_in:
            cur = c_in[-1]
            new.append(cur)
            continue
        later = [c for c in cands + anch if c > reach + eps]
        if later:
            nxt = later[0]
            issues.append(u'no hanger within reach: gap of %.1f\' before station %.1f\''
                          % (nxt - max(cur, 0.0), nxt))
            cur = nxt
            if nxt not in anch:
                new.append(nxt)
            continue
        pos = max(0.0, min(reach, length))
        if pos <= cur + eps:
            break
        issues.append(u'no hanger near station %.1f\'; brace placed without one' % pos)
        new.append(pos)
        cur = pos
    return new, issues


def gaps_ok(length, end_dist, spacing, stations, eps=1e-6):
    """True if the stations meet the rules (used to re-check after sliding)."""
    end_dist = min(end_dist, spacing)
    st = sorted(stations)
    if not st:
        return False
    if st[0] > end_dist + eps or length - st[-1] > end_dist + eps:
        return False
    return all(b - a <= spacing + eps for a, b in zip(st, st[1:]))
