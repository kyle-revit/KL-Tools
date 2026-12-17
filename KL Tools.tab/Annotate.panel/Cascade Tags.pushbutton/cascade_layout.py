# -*- coding: utf-8 -*-
"""Cascade layout math (no Revit API).

Works in 2D view coordinates: u = along the view's right direction,
v = along the view's up direction. All lengths in feet (model units).

Each item needs:
    u, v      leader attach point (on the tagged element)
    head_v    current tag head v (only used for direction 'auto')
    half_w    half the tag's width  (along u)
    half_h    half the tag's height (along v)

layout() returns, per item, the elbow (u, v) and the tag's centre (u, v):
the leader runs straight from the attach point to the elbow (parallel to v),
then at 90 degrees to the tag (parallel to u).
"""
import re

LAYOUTS = ('split', 'left', 'right')
DIRECTIONS = ('auto', 'below', 'above')


def parse_paper_inches(text):
    """'1/4', '0.25', '3/8"', '1 1/2' -> inches (float). Raises ValueError."""
    s = (u'%s' % text).replace(u'"', u'').replace(u'in', u'').strip()
    if not s:
        raise ValueError('empty value')
    s = re.sub(u'\\s*-\\s*', u' ', s) if not s.startswith(u'-') else s
    total = 0.0
    for tok in s.split():
        if u'/' in tok:
            a, b = tok.split(u'/', 1)
            total += float(a) / float(b)
        else:
            total += float(tok)
    return total


def resolve_direction(items, direction):
    """'below' or 'above'. auto: the side the tags are on now (default below)."""
    if direction in ('below', 'above'):
        return direction
    if not items:
        return 'below'
    avg = sum(it.head_v - it.v for it in items) / float(len(items))
    return 'above' if avg > 0 else 'below'


def _groups(items, layout):
    """-> list of (ordered items shallow->deep, head side -1 left / +1 right)."""
    by_u = sorted(items, key=lambda it: it.u)
    if layout == 'left':
        return [(by_u, -1)]               # leftmost is shallowest
    if layout == 'right':
        return [(list(reversed(by_u)), +1)]  # rightmost is shallowest
    half = (len(by_u) + 1) // 2           # split: deepest rows in the middle
    return [(by_u[:half], -1), (list(reversed(by_u[half:])), +1)]


def layout(items, layout='split', direction='auto', first=0.0, row_gap=0.0,
           head_gap=0.0):
    """Compute the cascade. Returns {item: (elbow_uv, centre_uv, side)}.

    first    : distance from the furthest attach point to the first row
    row_gap  : clear space between the text of one row and the next
    head_gap : horizontal space between the elbow and the tag text
    """
    if layout not in LAYOUTS:
        raise ValueError('layout must be one of %s' % (LAYOUTS,))
    items = list(items)
    if not items:
        return {}
    d = resolve_direction(items, direction)
    sign = -1.0 if d == 'below' else 1.0
    max_h = max(it.half_h for it in items) * 2.0
    step = max_h + row_gap
    base = (min(it.v for it in items) if d == 'below' else max(it.v for it in items))
    base += sign * (first + max_h / 2.0)  # centre line of the first row
    out = {}
    for group, side in _groups(items, layout):
        for k, it in enumerate(group):
            row_v = base + sign * k * step
            elbow = (it.u, row_v)
            centre = (it.u + side * (head_gap + it.half_w), row_v)
            out[it] = (elbow, centre, side)
    return out
