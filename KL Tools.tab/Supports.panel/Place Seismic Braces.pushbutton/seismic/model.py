# -*- coding: utf-8 -*-
"""Revit layer for seismic brace placement.

Runs   : straight fabrication pipe joined end to end through inline fittings
         (couplings, reducers, unions...) and straight through tees/wyes - a
         branch does not break the main run. Elbows and changes in elevation
         end a run. The branch leg is its own run, ending at the tee.
         Vertical risers are skipped.
Slab   : found by shooting a ray straight up through Floors/Roofs (host and
         linked) in a 3D view; thickness = top face hit - bottom face hit.
Walls / framing : see obstacles.py.
Hangers : fabrication hangers on the run, and Generic Model hanger families
          (name starts with the hanger prefix, e.g. Hanger_) sitting on the pipe.
"""
import math

from Autodesk.Revit.DB import (
    BuiltInCategory, BuiltInParameter, ConnectorType, ElementId,
    ElementMulticategoryFilter, ElementTransformUtils, FabricationConfiguration,
    FabricationPart, FamilyInstance, FamilySymbol, FilteredElementCollector,
    FindReferenceTarget, GeometryInstance, Level, Line, LocationCurve, LocationPoint,
    MEPSystem, Options, ReferenceIntersector, RevitLinkInstance, Solid, StorageType,
    View3D, XYZ,
)
from Autodesk.Revit.DB.Structure import StructuralType
from System.Collections.Generic import List

from seismic import geom
from seismic.units import parse_size_string

FT = 1.0 / 12.0
COLLINEAR = math.cos(math.radians(1.0))
HORIZONTAL_MAX_DZ = 0.05            # ~3 degrees: sloped drain pipe still counts


def key(el):
    return str(el.Id)


def _cat_is(el, bic):
    try:
        return el.Category is not None and str(el.Category.Id) == str(ElementId(bic))
    except Exception:
        return False


# ---------------------------------------------------------------- parts
def is_hanger(el):
    try:
        return isinstance(el, FabricationPart) and el.IsAHanger()
    except Exception:
        return False


def is_pipe_straight(el):
    try:
        return (isinstance(el, FabricationPart) and not el.IsAHanger() and el.IsAStraight()
                and _cat_is(el, BuiltInCategory.OST_FabricationPipework))
    except Exception:
        return False


def resolve_pipe(el, doc):
    """Selected element -> pipe straight (picking insulation picks its pipe)."""
    if is_pipe_straight(el):
        return el
    try:
        host = doc.GetElement(el.HostElementId)
        if is_pipe_straight(host):
            return host
    except Exception:
        pass
    return None


def connectors(el):
    try:
        return [c for c in el.ConnectorManager.Connectors if c.ConnectorType == ConnectorType.End]
    except Exception:
        return []


def linked(conn):
    out = []
    try:
        if not conn.IsConnected:
            return out
        for r in conn.AllRefs:
            if r.ConnectorType == ConnectorType.Logical:
                continue
            o = r.Owner
            if o is None or o.Id == conn.Owner.Id or isinstance(o, MEPSystem):
                continue
            out.append(o)
    except Exception:
        pass
    return out


def axis(straight):
    ends = connectors(straight)
    if len(ends) < 2:
        return None
    a, b = ends[0].Origin, ends[1].Origin
    if a.DistanceTo(b) < 1e-6:
        return None
    return a, b, b.Subtract(a).Normalize()


def _collinear(d1, d2):
    return abs(d1.DotProduct(d2)) >= COLLINEAR


def is_inline_fitting(el, d):
    """Coupling / reducer / union style fitting: two ends in line with d."""
    if not isinstance(el, FabricationPart) or is_hanger(el):
        return False
    try:
        if el.IsAStraight():
            return False
    except Exception:
        return False
    ends = connectors(el)
    if len(ends) != 2:
        return False
    try:
        return all(_collinear(c.CoordinateSystem.BasisZ, d) for c in ends)
    except Exception:
        return False


def _conn_along(c, d):
    try:
        return _collinear(c.CoordinateSystem.BasisZ, d)
    except Exception:
        return False


def is_pass_through(el, d):
    """Tee / wye / cross whose main run is in line with d (2+ ends along d).
    The run continues straight through it; the branch outlet is ignored."""
    if not isinstance(el, FabricationPart) or is_hanger(el):
        return False
    try:
        if el.IsAStraight():
            return False
    except Exception:
        return False
    ends = connectors(el)
    if len(ends) < 3:
        return False
    return len([c for c in ends if _conn_along(c, d)]) >= 2


def material_name(part):
    try:
        cfg = FabricationConfiguration.GetFabricationConfiguration(part.Document)
        name = cfg.GetMaterialName(part.Material)
        if name:
            return name
    except Exception:
        pass
    for n in ('Material', 'Fabrication Material', 'CP_Material'):
        try:
            p = part.LookupParameter(n)
            if p is not None and p.HasValue:
                return p.AsValueString() or p.AsString() or u''
        except Exception:
            continue
    return u''


def nominal_in(part):
    try:
        v = parse_size_string(part.Size)
        if v:
            return v
    except Exception:
        pass
    ends = connectors(part)
    return ends[0].Radius * 2 * 12 if ends else 0.0


def outside_dia(part):
    for bip in ('FABRICATION_PART_DIAMETER_OUT',):
        try:
            p = part.get_Parameter(getattr(BuiltInParameter, bip))
            if p is not None and p.HasValue and p.AsDouble() > 0:
                return p.AsDouble()
        except Exception:
            pass
    try:
        p = part.LookupParameter('Outside Diameter')
        if p is not None and p.HasValue and p.AsDouble() > 0:
            return p.AsDouble()
    except Exception:
        pass
    ends = connectors(part)
    return ends[0].Radius * 2 if ends else 0.0


def insulation(part):
    try:
        if part.HasInsulation:
            return max(0.0, part.InsulationThickness)
    except Exception:
        pass
    return 0.0


def text_param(el, names):
    for n in names:
        try:
            p = el.LookupParameter(n)
            if p is not None and p.HasValue:
                v = p.AsString() if p.StorageType == StorageType.String else p.AsValueString()
                if v:
                    return v
        except Exception:
            continue
    return None


# ---------------------------------------------------------------- runs
class PipeRun(object):
    def __init__(self, straights):
        self.straights = straights
        self.ids = set(key(s) for s in straights)
        a0, b0, d = axis(straights[0])
        pts = []
        for s in straights:
            a, b, _ = axis(s)
            pts += [a, b]
        base = a0
        st = [(p.Subtract(base).DotProduct(d), p) for p in pts]
        st.sort(key=lambda x: x[0])
        self.p0, self.p1 = st[0][1], st[-1][1]
        self.length = self.p0.DistanceTo(self.p1)
        self.d = self.p1.Subtract(self.p0).Normalize() if self.length > 1e-9 else d
        main = max(straights, key=lambda s: axis(s)[0].DistanceTo(axis(s)[1]))
        self.main = main
        self.material = material_name(main)
        self.nominal = nominal_in(main)
        self.od = outside_dia(main)
        self.insulation = insulation(main)
        self.level_id = main.LevelId
        self.hangers = []        # stations of fabrication hangers
        self.end_neighbors = {0: [], 1: []}  # end index -> [(run, station on it)]
        self.label = u'Pipe %s' % main.Id

    @property
    def horizontal(self):
        return abs(self.d.Z) <= HORIZONTAL_MAX_DZ

    def station(self, p):
        return p.Subtract(self.p0).DotProduct(self.d)

    def point(self, s):
        return self.p0.Add(self.d.Multiply(s))

    def end_point(self, i):
        return self.p0 if i == 0 else self.p1


def _walk_run(start):
    _, _, d = axis(start)
    run, seen, stack = [start], set([key(start)]), [start]
    while stack:
        cur = stack.pop()
        fitting = not is_pipe_straight(cur)
        for c in connectors(cur):
            if fitting and not _conn_along(c, d):
                continue    # branch outlet of a tee: not part of this run
            for o in linked(c):
                k = key(o)
                if k in seen:
                    continue
                if is_pipe_straight(o):
                    ax = axis(o)
                    if ax and _collinear(ax[2], d):
                        seen.add(k)
                        run.append(o)
                        stack.append(o)
                elif is_inline_fitting(o, d) or is_pass_through(o, d):
                    seen.add(k)
                    stack.append(o)
    return run


def build_runs(straights):
    runs, owner = [], {}
    for s in straights:
        if key(s) in owner or axis(s) is None:
            continue
        r = PipeRun(_walk_run(s))
        for k in r.ids:
            owner[k] = r
        runs.append(r)
    return runs, owner


def link_neighbors(runs, owner, doc):
    """For each run end, find runs reached through the end fitting (an elbow,
    or the tee a branch leg comes off). Used for 'one brace counts for two'."""
    for r in runs:
        for idx in (0, 1):
            ep = r.end_point(idx)
            end_part, best = None, None
            for s in r.straights:
                for c in connectors(s):
                    dd = c.Origin.DistanceTo(ep)
                    if best is None or dd < best:
                        best, end_part = dd, (s, c)
            if end_part is None:
                continue
            found, seen = [], set(r.ids)
            stack = [(o, 0) for o in linked(end_part[1])]
            while stack:
                o, depth = stack.pop()
                k = key(o)
                if k in seen or depth > 4:
                    continue
                seen.add(k)
                if is_pipe_straight(o):
                    other = owner.get(k)
                    if other is not None and other is not r:
                        # station on the other run where it meets this end
                        # (an end at an elbow, mid-run at a tee)
                        st = max(0.0, min(other.length, other.station(ep)))
                        found.append((other, st))
                    continue
                if isinstance(o, FabricationPart) and not is_hanger(o):
                    for c in connectors(o):
                        for o2 in linked(c):
                            stack.append((o2, depth + 1))
            r.end_neighbors[idx] = found


def _on_run(r, p, tol=0.25):
    """Station of point p if it sits on run r (on the pipe, top to bottom), else None."""
    s = r.station(p)
    if s < -tol or s > r.length + tol:
        return None
    q = r.point(max(0.0, min(r.length, s)))
    if math.hypot(q.X - p.X, q.Y - p.Y) > r.od / 2.0 + tol:
        return None
    if not (q.Z - r.od / 2.0 - tol <= p.Z <= q.Z + r.od / 2.0 + tol):
        return None
    return max(0.0, min(r.length, s))


def _run_boxes(runs, pad=1.0):
    out = []
    for r in runs:
        xs, ys = (r.p0.X, r.p1.X), (r.p0.Y, r.p1.Y)
        out.append((r, min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad))
    return out


def attach_hangers(doc, runs, owner, prefix='Hanger_', exclude=()):
    """Hanger stations on each run: fabrication hangers hosted on the run, and
    Generic Model families whose name starts with prefix (brace families and
    anything with 'Seismic' in the name are skipped)."""
    for h in FilteredElementCollector(doc).OfCategory(
            BuiltInCategory.OST_FabricationHangers).WhereElementIsNotElementType():
        try:
            r = owner.get(str(h.GetHostedInfo().HostId))
        except Exception:
            continue
        if r is None:
            continue
        p = None
        try:
            p = h.Origin
        except Exception:
            pass
        if p is None:
            bb = h.get_BoundingBox(None)
            if bb is None:
                continue
            p = bb.Min.Add(bb.Max).Multiply(0.5)
        r.hangers.append(r.station(p))
    if not prefix:
        return
    boxes = _run_boxes(runs)
    excl = set(exclude)
    for fi in FilteredElementCollector(doc).OfClass(FamilyInstance).OfCategory(
            BuiltInCategory.OST_GenericModel):
        try:
            fam = fi.Symbol.Family.Name
        except Exception:
            continue
        if not fam.startswith(prefix) or fam in excl or 'seismic' in fam.lower():
            continue
        if not isinstance(fi.Location, LocationPoint):
            continue
        p = fi.Location.Point
        for r, x0, y0, x1, y1 in boxes:
            if not (x0 <= p.X <= x1 and y0 <= p.Y <= y1):
                continue
            s = _on_run(r, p)
            if s is not None:
                r.hangers.append(s)
                break


# ---------------------------------------------------------------- levels
def levels_sorted(doc):
    lv = [l for l in FilteredElementCollector(doc).OfClass(Level)]
    lv.sort(key=lambda l: l.ProjectElevation)
    return lv


def base_level(doc, run, levels):
    l = doc.GetElement(run.level_id) if run.level_id else None
    if isinstance(l, Level):
        return l
    z = run.p0.Z
    below = [x for x in levels if x.ProjectElevation <= z + 1e-6]
    return below[-1] if below else (levels[0] if levels else None)


def level_above(level, levels):
    for l in levels:
        if l.ProjectElevation > level.ProjectElevation + 0.01:
            return l
    return None


# ---------------------------------------------------------------- slab
def find_3d_view(doc, active):
    if isinstance(active, View3D) and not active.IsTemplate:
        return active
    best = None
    for v in FilteredElementCollector(doc).OfClass(View3D):
        if v.IsTemplate:
            continue
        if v.Name.startswith('{3D'):
            return v
        best = best or v
    return best


class SlabFinder(object):
    def __init__(self, doc, view3d):
        self.ok = view3d is not None
        if not self.ok:
            return
        cats = List[BuiltInCategory]([BuiltInCategory.OST_Floors, BuiltInCategory.OST_Roofs])
        self.ri = ReferenceIntersector(ElementMulticategoryFilter(cats),
                                       FindReferenceTarget.Face, view3d)
        self.ri.FindReferencesInRevitLinks = True

    def above(self, x, y, z):
        """(underside z, thickness) of the first slab above, or None."""
        if not self.ok:
            return None
        try:
            hits = list(self.ri.Find(XYZ(x, y, z), XYZ.BasisZ))
        except Exception:
            return None
        hits = [h for h in hits if h.Proximity > 1e-4]
        if not hits:
            return None
        hits.sort(key=lambda h: h.Proximity)
        first = hits[0]

        def ekey(h):
            r = h.GetReference()
            return (str(r.ElementId), str(r.LinkedElementId))

        k = ekey(first)
        bottom = z + first.Proximity
        tops = [h for h in hits[1:] if ekey(h) == k and h.Proximity - first.Proximity > 0.01]
        thick = (tops[0].Proximity - first.Proximity) if tops else None
        return bottom, thick


# ---------------------------------------------------------------- braces
def find_symbol(doc, family, type_name):
    for s in FilteredElementCollector(doc).OfClass(FamilySymbol).OfCategory(
            BuiltInCategory.OST_GenericModel):
        if s.Family.Name == family and (not type_name or
                                        s.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM).AsString() == type_name):
            return s
    return None


def generic_model_families(doc):
    out = []
    for s in FilteredElementCollector(doc).OfClass(FamilySymbol).OfCategory(
            BuiltInCategory.OST_GenericModel):
        out.append((s.Family.Name, s.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM).AsString()))
    return sorted(set(out))


def _dparam(el, name):
    try:
        p = el.LookupParameter(name)
        if p is not None and p.HasValue:
            return p.AsDouble()
    except Exception:
        pass
    return None


def existing_braces(doc, families, runs, tol):
    """({run: {'T': [stations], 'L': [...]}}, [(inst, kind, run, station)])
    for brace instances sitting on each run."""
    out = dict((r, {'T': [], 'L': []}) for r in runs)
    found = []
    fam_kind = {families[0]: 'T', families[1]: 'L'}
    for inst in FilteredElementCollector(doc).OfClass(FamilyInstance).OfCategory(
            BuiltInCategory.OST_GenericModel):
        try:
            kind = fam_kind.get(inst.Symbol.Family.Name)
        except Exception:
            kind = None
        if kind is None or not isinstance(inst.Location, LocationPoint):
            continue
        p = inst.Location.Point
        bot = _dparam(inst, 'CP_Hung Object Bottom Elev')
        lvl = doc.GetElement(inst.LevelId)
        zb = (bot + lvl.ProjectElevation) if (bot is not None and isinstance(lvl, Level)) else None
        for r in runs:
            s = r.station(p)
            if s < -tol or s > r.length + tol:
                continue
            q = r.point(s)
            if math.hypot(q.X - p.X, q.Y - p.Y) > r.od / 2.0 + tol:
                continue
            if zb is not None and abs(zb - (q.Z - r.od / 2.0)) > tol + 1e-3:
                continue
            st = max(0.0, min(r.length, s))
            out[r][kind].append(st)
            found.append((inst, kind, r, st))
            break
    return out, found


def _geo_points(geo, out, depth=0):
    if geo is None or depth > 6:
        return
    for g in geo:
        try:
            if isinstance(g, GeometryInstance):
                _geo_points(g.GetInstanceGeometry(), out, depth + 1)
            elif isinstance(g, Solid):
                for e in g.Edges:
                    out.extend(e.AsCurve().Tessellate())
            elif hasattr(g, 'Tessellate'):
                out.extend(g.Tessellate())
        except Exception:
            continue


def measure_arm(inst, band=0.25):
    """Plan direction of a placed brace's arm, measured from its geometry:
    from the insertion point toward the farthest point near the top of the
    brace (the upper attachment). None if it can't be measured."""
    try:
        p0 = inst.Location.Point
        pts = []
        _geo_points(inst.get_Geometry(Options()), pts)
    except Exception:
        return None
    if not pts:
        return None
    zmax = max(p.Z for p in pts)
    top = [p for p in pts if p.Z >= zmax - band]
    far = max(top, key=lambda p: math.hypot(p.X - p0.X, p.Y - p0.Y))
    dx, dy = far.X - p0.X, far.Y - p0.Y
    ln = math.hypot(dx, dy)
    if ln < 0.1:           # less than ~1": no horizontal arm found
        return None
    return dx / ln, dy / ln


def arm_direction(inst, axis_key):
    """Current plan direction of a placed brace's arm: measured from its
    geometry, else taken from the family axis setting and its transform."""
    m = measure_arm(inst)
    if m is not None:
        return m
    t = inst.GetTransform()
    v = {'+X': t.BasisX, '-X': t.BasisX.Negate(), '+Y': t.BasisY,
         '-Y': t.BasisY.Negate()}[axis_key]
    ln = math.hypot(v.X, v.Y)
    return (v.X / ln, v.Y / ln) if ln > 1e-9 else None


def rotate_about(doc, inst, angle):
    p = inst.Location.Point
    ElementTransformUtils.RotateElement(doc, inst.Id, Line.CreateBound(p, p.Add(XYZ.BasisZ)), angle)


def set_param(el, name, value):
    """Write by name. value: float (feet / radians), bool, int, ElementId, text.
    Missing or read-only parameters are skipped quietly."""
    try:
        p = el.LookupParameter(name)
        if p is None or p.IsReadOnly:
            return False
        st = p.StorageType
        if st == StorageType.Double:
            p.Set(float(value))
        elif st == StorageType.Integer:
            p.Set(1 if value is True else 0 if value is False else int(value))
        elif st == StorageType.ElementId:
            p.Set(value)
        elif st == StorageType.String:
            p.Set(u'%s' % value)
        return True
    except Exception:
        return False


def place(doc, symbol, x, y, level, angle):
    pt = XYZ(x, y, level.ProjectElevation)
    try:
        inst = doc.Create.NewFamilyInstance(pt, symbol, level, StructuralType.NonStructural)
    except Exception:  # family is not level-based
        inst = doc.Create.NewFamilyInstance(pt, symbol, StructuralType.NonStructural)
    if abs(angle) > 1e-9:
        ElementTransformUtils.RotateElement(doc, inst.Id,
                                            Line.CreateBound(pt, pt.Add(XYZ.BasisZ)), angle)
    return inst
