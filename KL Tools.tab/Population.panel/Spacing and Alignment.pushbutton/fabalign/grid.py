# -*- coding: utf-8 -*-
"""Horizontal Spacing Configuration grid: nominal size -> outside diameter.

Used by Dynamic Spacing:  c-c = OD_a/2 + Padding + OD_b/2  (then rounded up).
No Revit API here.
"""
import io

from fabalign.units import parse_inches

# Nominal size -> outside diameter (inches), as supplied by the user.
DEFAULT_ROWS = [
    (u'1/4', u'.375'), (u'3/8', u'.500'), (u'1/2', u'.625'),
    (u'5/8', u'.750'), (u'3/4', u'.875'), (u'1', u'1.125'),
    (u'1 1/4', u'1.375'), (u'1 1/2', u'1.625'), (u'2', u'2.125'),
    (u'2 1/2', u'2.625'), (u'3', u'3.125'), (u'3 1/2', u'3.625'),
    (u'4', u'4.125'), (u'5', u'5.125'), (u'6', u'6.125'),
    (u'8', u'8.125'), (u'10', u'10.125'), (u'12', u'12.125'),
]


class SpacingGrid(object):
    def __init__(self, rows=None):
        self.rows = []  # list of (nominal_text, od_text)
        self.set_rows(rows if rows is not None else DEFAULT_ROWS)

    # ---- editing -------------------------------------------------------
    def set_rows(self, rows):
        """Validate and store rows. Raises ValueError listing bad rows."""
        clean, errors = [], []
        for i, (nom, od) in enumerate(rows):
            nom = (u'%s' % nom).strip()
            od = (u'%s' % od).strip()
            if not nom and not od:
                continue
            try:
                n = parse_inches(nom)
                o = parse_inches(od)
                if n <= 0 or o <= 0:
                    raise ValueError()
                clean.append((nom, od, n, o))
            except ValueError:
                errors.append(u'Row %d: "%s" / "%s"' % (i + 1, nom, od))
        if errors:
            raise ValueError(u'Invalid grid values:\n' + u'\n'.join(errors))
        clean.sort(key=lambda r: r[2])
        self.rows = [(r[0], r[1]) for r in clean]
        self._lookup = [(r[2], r[3]) for r in clean]

    def lookup_od(self, nominal_in, tol=0.01):
        """Outside diameter (inches) for a nominal size, or None."""
        if nominal_in is None:
            return None
        for n, o in self._lookup:
            if abs(n - nominal_in) <= tol:
                return o
        return None

    # ---- persistence -------------------------------------------------
    def serialize(self):
        return u';'.join(u'%s|%s' % r for r in self.rows)

    @classmethod
    def deserialize(cls, text):
        if not text:
            return cls()
        rows = []
        for chunk in text.split(u';'):
            if u'|' in chunk:
                rows.append(tuple(chunk.split(u'|', 1)))
        try:
            return cls(rows)
        except ValueError:
            return cls()

    def export_csv(self, path):
        with io.open(path, 'w', encoding='utf-8') as f:
            f.write(u'Nominal Size (in),Outside Diameter (in)\n')
            for nom, od in self.rows:
                f.write(u'%s,%s\n' % (nom, od))

    @staticmethod
    def read_csv(path):
        """Return list of (nominal, od) text rows; skips a header row."""
        rows = []
        with io.open(path, 'r', encoding='utf-8-sig') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                parts = [p.strip().strip(u'"') for p in line.split(u',')]
                if len(parts) < 2:
                    continue
                try:
                    parse_inches(parts[0])
                    parse_inches(parts[1])
                except ValueError:
                    continue  # header or junk line
                rows.append((parts[0], parts[1]))
        return rows
