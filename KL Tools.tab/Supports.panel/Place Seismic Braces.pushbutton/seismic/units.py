# -*- coding: utf-8 -*-
"""Imperial length parsing / formatting helpers (no Revit API).

All public functions work in decimal INCHES unless noted.
Compatible with IronPython 2.7 and CPython 3.
"""
import math
import re

# Unicode vulgar fractions that may appear in size strings / user input
_UNICODE_FRACTIONS = {
    u'¼': u' 1/4', u'½': u' 1/2', u'¾': u' 3/4',
    u'⅛': u' 1/8', u'⅜': u' 3/8', u'⅝': u' 5/8',
    u'⅞': u' 7/8', u'⅓': u' 1/3', u'⅔': u' 2/3',
    u'⁄': u'/',  # fraction slash
}

ROUNDING_OPTIONS = [
    (u'0" (off)', 0.0),
    (u'1/8"', 0.125),
    (u'1/4"', 0.25),
    (u'1/2"', 0.5),
    (u'1"', 1.0),
]


def _normalize(text):
    s = u'%s' % text
    for ch, rep in _UNICODE_FRACTIONS.items():
        s = s.replace(ch, rep)
    s = s.replace(u'’', u"'").replace(u'′', u"'")
    s = s.replace(u'”', u'"').replace(u'″', u'"').replace(u"''", u'"')
    return s.strip()


def _parse_mixed(s):
    """'1 1/4', '1-1/4', '1.25', '3/8', '' -> float."""
    s = s.strip().replace(u'-', u' ')
    if not s:
        return 0.0
    total = 0.0
    for tok in s.split():
        if u'/' in tok:
            num, den = tok.split(u'/', 1)
            total += float(num) / float(den)
        else:
            total += float(tok)
    return total


def parse_inches(text):
    """Parse a length string to decimal inches.

    Accepts: 1.5 | 1 1/2 | 1-1/2" | 1½" | 0' 6" | 2'-6" | -3" | 25mm
    Bare numbers are inches. Raises ValueError on bad input.
    """
    if text is None:
        raise ValueError('empty value')
    s = _normalize(text)
    if not s:
        raise ValueError('empty value')
    neg = False
    if s.startswith(u'-'):
        neg = True
        s = s[1:].strip()
    elif s.startswith(u'+'):
        s = s[1:].strip()
    try:
        low = s.lower()
        if low.endswith(u'mm'):
            val = float(low[:-2].strip()) / 25.4
        else:
            feet = 0.0
            if u"'" in s:
                ft_part, s = s.split(u"'", 1)
                feet = _parse_mixed(ft_part)
                s = s.strip().lstrip(u'-').strip()
            s = s.replace(u'"', u'').replace(u'in', u'').strip()
            val = feet * 12.0 + _parse_mixed(s)
    except (ValueError, ZeroDivisionError):
        raise ValueError(u'Cannot read length "%s"' % text)
    return -val if neg else val


def format_inches(value, denom=64):
    """Decimal inches -> '1 1/4"' (nearest 1/denom)."""
    neg = value < 0
    v = abs(value)
    whole = int(math.floor(v + 1e-9))
    frac = int(round((v - whole) * denom))
    if frac == denom:
        whole += 1
        frac = 0
    parts = []
    if whole or not frac:
        parts.append(u'%d' % whole)
    if frac:
        num, den = frac, denom
        while num % 2 == 0 and den > 1:
            num //= 2
            den //= 2
        parts.append(u'%d/%d' % (num, den))
    out = u' '.join(parts) + u'"'
    return (u'-' + out) if neg and (whole or frac) else out


def round_up(value, increment):
    """Round value UP to the next multiple of increment (increment<=0: no-op)."""
    if increment is None or increment <= 0:
        return value
    return math.ceil(value / increment - 1e-9) * increment


_SIZE_RE = re.compile(u'^[0-9 ./\\-]+')


def parse_size_string(size_text):
    """Nominal diameter (inches) from a fabrication size string.

    '1 1/4"ø' -> 1.25, '1"' -> 1.0, '25mmø' -> 0.984, '12"x4"' -> None
    """
    if not size_text:
        return None
    s = _normalize(size_text)
    low = s.lower()
    if u'x' in low.replace(u'mm', u''):
        return None  # rectangular / oval, e.g. 12"x4"
    try:
        if u'mm' in low:
            m = _SIZE_RE.match(low)
            return float(m.group(0).strip()) / 25.4 if m else None
        cut = len(s)
        for mark in (u'"', u'ø', u'Ø', u'dia', u'⌀'):
            i = s.find(mark)
            if i >= 0:
                cut = min(cut, i)
        head = s[:cut].strip()
        if not head:
            return None
        m = _SIZE_RE.match(head)
        if not m or m.group(0).strip() != head:
            return None
        val = _parse_mixed(head)
        return val if val > 0 else None
    except (ValueError, ZeroDivisionError):
        return None
