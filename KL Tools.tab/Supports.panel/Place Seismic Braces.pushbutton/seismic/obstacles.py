# -*- coding: utf-8 -*-
"""Walls and structural framing shown in the active view, tested with their
real solids (same approach as Place Hangers / Place Trapeze): host elements
visible in the view, plus elements from links and nested links that are not
hidden in the view, inside the view's crop region.
"""
import math

from Autodesk.Revit.DB import (
    BuiltInCategory, FilteredElementCollector, GeometryInstance, Line, Options,
    RevitLinkInstance, Solid, SolidCurveIntersectionOptions, Transform,
    ViewDetailLevel, XYZ,
)

CATS = ((BuiltInCategory.OST_StructuralFraming, 'Framing'), (BuiltInCategory.OST_Walls, 'Wall'))


def _label(el):
    try:
        name = el.Name
    except Exception:
        name = u''
    try:
        cat = el.Category.Name
    except Exception:
        cat = u''
    return u'%s %s (Id %s)' % (cat, name, el.Id)


def _host_bbox(bb, t):
    pts = [t.OfPoint(XYZ(x, y, z)) for x in (bb.Min.X, bb.Max.X)
           for y in (bb.Min.Y, bb.Max.Y) for z in (bb.Min.Z, bb.Max.Z)]
    return (min(p.X for p in pts), min(p.Y for p in pts), min(p.Z for p in pts),
            max(p.X for p in pts), max(p.Y for p in pts), max(p.Z for p in pts))


def _crop_xy(view):
    try:
        if not view.CropBoxActive:
            return None
        cb = view.CropBox
        b = _host_bbox(cb, cb.Transform)
        return b[0], b[1], b[3], b[4]
    except Exception:
        return None


def _collect_links(document, transform, depth, found, seen, top=None):
    if depth > 4:
        return
    for li in FilteredElementCollector(document).OfClass(RevitLinkInstance):
        ldoc = li.GetLinkDocument()
        if ldoc is None:
            continue
        t = transform.Multiply(li.GetTotalTransform())
        key = (ldoc.PathName or ldoc.Title, round(t.Origin.X, 3), round(t.Origin.Y, 3),
               round(t.Origin.Z, 3), round(t.BasisX.X, 4), round(t.BasisX.Y, 4))
        if key in seen:
            continue
        seen.add(key)
        top_li = top if top is not None else li
        found.append((ldoc, t, ldoc.Title, top_li))
        _collect_links(ldoc, t, depth + 1, found, seen, top_li)


_opts = Options()
_opts.DetailLevel = ViewDetailLevel.Fine


def _solids(el):
    out = []
    geo = el.get_Geometry(_opts)
    if geo is None:
        return out
    for g in geo:
        if isinstance(g, Solid) and g.Volume > 1e-9:
            out.append(g)
        elif isinstance(g, GeometryInstance):
            for h in g.GetInstanceGeometry():
                if isinstance(h, Solid) and h.Volume > 1e-9:
                    out.append(h)
    return out


class Obstacles(object):
    def __init__(self, doc, view, area):
        """area = (xmin, ymin, xmax, ymax) around the work, to skip far elements."""
        self.cands = []
        crop = _crop_xy(view)
        tol = 1.0

        def keep(hb):
            if hb[3] < area[0] - tol or hb[0] > area[2] + tol or \
                    hb[4] < area[1] - tol or hb[1] > area[3] + tol:
                return False
            if crop and (hb[3] < crop[0] or hb[0] > crop[2] or hb[4] < crop[1] or hb[1] > crop[3]):
                return False
            return True

        for bic, kind in CATS:
            for el in FilteredElementCollector(doc, view.Id).OfCategory(bic) \
                    .WhereElementIsNotElementType():
                bb = el.get_BoundingBox(None)
                if bb is not None:
                    hb = _host_bbox(bb, Transform.Identity)
                    if keep(hb):
                        self.cands.append({'el': el, 't': Transform.Identity, 'hb': hb,
                                           'kind': kind, 'label': _label(el), 'solids': None})
        links = []
        _collect_links(doc, Transform.Identity, 0, links, set())
        for ldoc, t, title, top in links:
            try:
                if top.IsHidden(view):
                    continue
            except Exception:
                pass
            for bic, kind in CATS:
                for el in FilteredElementCollector(ldoc).OfCategory(bic) \
                        .WhereElementIsNotElementType():
                    bb = el.get_BoundingBox(None)
                    if bb is None:
                        continue
                    hb = _host_bbox(bb, t)
                    if keep(hb):
                        self.cands.append({'el': el, 't': t, 'hb': hb, 'kind': kind,
                                           'label': u'%s  (link: %s)' % (_label(el), title),
                                           'solids': None})

    @property
    def count(self):
        return len(self.cands)

    def hits(self, start, end, clearance):
        """Labels of walls/framing the brace arm (start -> end, tuples) passes
        through. The arm is tested as its centre line plus four lines offset by
        the clearance."""
        a = XYZ(*start)
        b = XYZ(*end)
        if a.DistanceTo(b) < 0.01:
            return []
        d = b.Subtract(a).Normalize()
        n = XYZ(-d.Y, d.X, 0.0)
        n = n.Normalize() if n.GetLength() > 1e-9 else XYZ.BasisX
        u = d.CrossProduct(n).Normalize()
        offs = [XYZ.Zero]
        if clearance > 0:
            offs += [n.Multiply(clearance), n.Multiply(-clearance),
                     u.Multiply(clearance), u.Multiply(-clearance)]
        lo = (min(a.X, b.X) - clearance, min(a.Y, b.Y) - clearance, min(a.Z, b.Z) - clearance)
        hi = (max(a.X, b.X) + clearance, max(a.Y, b.Y) + clearance, max(a.Z, b.Z) + clearance)
        out = []
        for c in self.cands:
            hb = c['hb']
            if hb[3] < lo[0] or hb[0] > hi[0] or hb[4] < lo[1] or hb[1] > hi[1] or \
                    hb[5] < lo[2] or hb[2] > hi[2]:
                continue
            if c['solids'] is None:
                try:
                    c['solids'] = _solids(c['el'])
                except Exception:
                    c['solids'] = []
            inv = c['t'].Inverse
            hit = False
            for o in offs:
                try:
                    ln = Line.CreateBound(inv.OfPoint(a.Add(o)), inv.OfPoint(b.Add(o)))
                except Exception:
                    continue
                for sol in c['solids']:
                    try:
                        r = sol.IntersectWithCurve(ln, SolidCurveIntersectionOptions())
                    except Exception:
                        continue
                    if r is not None and r.SegmentCount > 0:
                        hit = True
                        break
                if hit:
                    break
            if hit:
                out.append(c['label'])
        return out
