# -*- coding: utf-8 -*-
"""Place hanger families (generic models) on selected MEP Fabrication pipework,
spaced by the rules in hanger_settings.csv."""
__author__ = "HDH Plumbing"
__doc__ = ("Places hanger generic models on selected fabrication pipe straights. "
           "Family, type, spacing and end distances come from hanger_settings.csv "
           "(edit with the Hanger Settings button). Select pipe (or a whole run) first, "
           "or pick it after clicking.")

import os
import math
import codecs
import csv

import clr
from pyrevit import revit, DB, forms, script
from pyrevit.framework import List
from Autodesk.Revit.DB import *
from Autodesk.Revit.DB.Structure import StructuralType
from Autodesk.Revit.UI.Selection import ObjectType, ISelectionFilter
from hdh_hangers import DROPDOWN_PARAMS, applicable, set_dropdown
import kl_settings

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

# Rules live in %APPDATA%\\pyRevit\\KL Tools so extension updates never overwrite them;
# the copy in this button folder only seeds that file the first time.
SETTINGS_FILE = kl_settings.user_file(
    "hanger_settings.csv", os.path.join(os.path.dirname(__file__), "hanger_settings.csv"))
MAX_SLOPE_DEG = 10.0          # pipes steeper than this are treated as vertical and skipped
BASE_ROTATION_DEG = 90.0      # turns the Hanger_ families ACROSS the pipe (RotateDeg in settings adds to this)
DEFAULT_SIZE_PARAM = "CP_Hung Object Diameter"   # hanger size = pipe size (used when SizeParam is blank)
BOTTOM_ELEV_PARAM = "CP_Hung Object Bottom Elev"  # set to the bottom of pipe at the hanger
BOTTOM_ELEV_FROM = "LEVEL"    # "LEVEL" = measured from the hanger's level (like Revit's
                              # pipe "Bottom Elevation"); "PROJECT" = project elevation
CHECK_FRAMING = True          # look for structural framing directly above each new hanger
FRAMING_SEARCH_FT = 10.0      # how far above the hanger to look
IN = 1.0 / 12.0               # inches -> feet

report = []
placed = []
placed_info = []      # (hanger, point, service, size in)
dropdown_issues = set()


# ------------------------------------------------------------ settings
def to_float(v, default=0.0):
    try:
        return float(str(v).strip())
    except Exception:
        return default


def read_settings():
    rows = []
    with codecs.open(SETTINGS_FILE, "r", "utf-8-sig") as f:
        reader = csv.DictReader(f)
        for r in reader:
            r = dict((str(k).strip(), (v or "").strip()) for k, v in r.items() if k)
            if not r.get("Family"):
                continue
            rows.append({
                "service": r.get("ServiceContains", "").lower(),
                "material": r.get("MaterialContains", "").lower(),
                "min": to_float(r.get("MinSize_in"), 0.0),
                "max": to_float(r.get("MaxSize_in"), 999.0),
                "family": r.get("Family"),
                "type": r.get("Type"),
                "spacing": to_float(r.get("MaxSpacing_ft"), 10.0),
                "end": to_float(r.get("EndDistance_in"), 12.0) * IN,
                "both": r.get("BothEnds", "").lower() in ("yes", "y", "true", "1"),
                "min_joint": to_float(r.get("MinFromJoint_in"), 3.0) * IN,
                "short": to_float(r.get("ShortPipe_in"), 0.0) * IN,
                "gap": to_float(r.get("MinHangerGap_in"), 12.0) * IN,
                "zref": r.get("ZRef", "BOTTOM").upper(),
                "size_param": r.get("SizeParam", ""),
                "rotate": to_float(r.get("RotateDeg"), 0.0),
                "RodDiameter": r.get("RodDiameter", ""),
                "CableGauge": r.get("CableGauge", ""),
            })
    return rows


# ------------------------------------------------------------ helpers
def ename(e):
    try:
        return Element.Name.__get__(e)
    except Exception:
        return getattr(e, "Name", "")


_cfg = FabricationConfiguration.GetFabricationConfiguration(doc)


def material_name(part):
    try:
        return _cfg.GetMaterialName(part.Material) or ""
    except Exception:
        return ""


def end_conns(part):
    conns = [c for c in part.ConnectorManager.Connectors
             if c.ConnectorType == ConnectorType.End]
    return conns if len(conns) >= 2 else None


def partner_of(conn):
    if not conn.IsConnected:
        return None
    for r in conn.AllRefs:
        try:
            if r.Owner.Id != conn.Owner.Id and r.ConnectorType != ConnectorType.Logical:
                return r
        except Exception:
            pass
    return None


def straight_neighbors(conn, run_ids, depth=0):
    """Pipes in the run reached from this connector, passing through couplings and
    fittings. Returns ([(pipe, its connector)], connectedToAnything)."""
    p = partner_of(conn)
    if p is None:
        return [], False
    owner = p.Owner
    if owner.Id.Value in run_ids:
        return [(owner, p)], True
    found = []
    if isinstance(owner, FabricationPart) and depth < 3:
        try:
            is_straight = owner.IsAStraight()
        except Exception:
            is_straight = False
        if not is_straight:
            for c in owner.ConnectorManager.Connectors:
                if c.Origin.DistanceTo(p.Origin) < 1e-4:
                    continue
                sub, _ = straight_neighbors(c, run_ids, depth + 1)
                found.extend(sub)
    return found, True


def order_runs(pipes):
    """Walk each run so every pipe's START is the joint shared with the previous pipe.
    Returns [(pipe, startIndex, farEndIsJointWithoutNextPipe)] in run order."""
    run_ids = set(p.Id.Value for p in pipes)
    conns = dict((p.Id.Value, end_conns(p)) for p in pipes)
    nb = {}
    for p in pipes:
        cs = conns[p.Id.Value]
        if cs is None:
            continue
        nb[p.Id.Value] = [straight_neighbors(cs[0], run_ids), straight_neighbors(cs[1], run_ids)]

    def start_index(pipe, conn):
        cs = conns[pipe.Id.Value]
        return 0 if cs[0].Origin.DistanceTo(conn.Origin) <= cs[1].Origin.DistanceTo(conn.Origin) else 1

    by_id = dict((p.Id.Value, p) for p in pipes)
    roots = [p for p in pipes if p.Id.Value in nb and (not nb[p.Id.Value][0][0] or not nb[p.Id.Value][1][0])]
    roots += [p for p in pipes if p.Id.Value in nb and p not in roots]
    visited, order = set(), []
    for root in roots:
        if root.Id.Value in visited:
            continue
        rn = nb[root.Id.Value]
        stack = [(root, 0 if not rn[0][0] else (1 if not rn[1][0] else 0))]
        while stack:
            pipe, s = stack.pop()
            pid = pipe.Id.Value
            if pid in visited:
                continue
            visited.add(pid)
            far_list, far_connected = nb[pid][1 - s]
            order.append((pipe, s, far_connected and not far_list))
            for side in (1 - s, s):
                for n, nconn in nb[pid][side][0]:
                    if n.Id.Value not in visited:
                        stack.append((by_id[n.Id.Value], start_index(n, nconn)))
    return order


def pipe_ends(part, start_index=0):
    """(startPoint, endPoint, nominalDiameter) of a straight from its end connectors."""
    conns = end_conns(part)
    if conns is None:
        return None
    a, b = conns[start_index], conns[1 - start_index]
    try:
        dia = a.Radius * 2.0
    except Exception:
        dia = 0.0
    return a.Origin, b.Origin, dia


def outside_radius(part, direction, length, nominal):
    bb = part.get_BoundingBox(None)
    if bb is None:
        return nominal / 2.0
    r = ((bb.Max.Z - bb.Min.Z) - abs(direction.Z) * length) / 2.0
    return r if r > 0 else nominal / 2.0


def match_rule(rules, part, dia_in):
    svc = (part.ServiceName or "").lower()
    mat = material_name(part).lower()
    for r in rules:
        if r["service"] and r["service"] not in svc:
            continue
        if r["material"] and r["material"] not in mat:
            continue
        if not (r["min"] - 0.01 <= dia_in <= r["max"] + 0.01):
            continue
        return r
    return None


_symbols = {}


def get_symbol(family, typ):
    key = (family, typ)
    if key not in _symbols:
        _symbols[key] = None
        for s in FilteredElementCollector(doc).OfClass(FamilySymbol):
            if s.FamilyName == family and ename(s) == typ:
                _symbols[key] = s
                break
    return _symbols[key]


def on_this_pipe(h, p0, d, length, r_out, along_lo, along_hi):
    """True if hanger point h sits on THIS pipe's line (not on a neighbouring pipe)
    between along_lo and along_hi (ft from the pipe start)."""
    v = h.Subtract(p0)
    along = v.DotProduct(d)
    if along < along_lo or along > along_hi:
        return False
    perp = v.Subtract(d.Multiply(along)).GetLength()
    return perp <= r_out + 2.0 * IN       # hanger points are at the pipe centre or bottom


def existing_hanger_points(rules):
    fams = set(r["family"] for r in rules)
    pts = []
    for fi in FilteredElementCollector(doc).OfClass(FamilyInstance):
        try:
            if fi.Symbol.FamilyName in fams and isinstance(fi.Location, LocationPoint):
                pts.append(fi.Location.Point)
        except Exception:
            pass
    return pts


# ProjectElevation (from the internal origin) matches model Z coordinates; Level.Elevation
# is measured from the project base point / survey point and can differ.
_levels = sorted(FilteredElementCollector(doc).OfClass(Level), key=lambda l: l.ProjectElevation)


def level_below(z):
    below = [l for l in _levels if l.ProjectElevation <= z + 0.01]
    return below[-1] if below else _levels[0]


def set_elevation(inst, z):
    loc = inst.Location
    if not isinstance(loc, LocationPoint) or abs(loc.Point.Z - z) < 0.001:
        return
    lvl = doc.GetElement(inst.LevelId)
    if lvl is None:
        return
    for pname in ("Elevation from Level", "Offset from Host", "Offset"):
        p = inst.LookupParameter(pname)
        if p is not None and not p.IsReadOnly:
            p.Set(z - lvl.ProjectElevation)
            return


def positions_along(length, rule, far_is_joint=False):
    """Distances from the pipe start where hangers go."""
    e, s, m = rule["end"], rule["spacing"], rule["min_joint"]
    e = min(max(e, m), max(length - m, m))
    if length <= 2 * e or length < 2 * m:
        return [length / 2.0]
    if rule["both"]:
        span = length - 2 * e
        n = int(math.ceil(span / s - 1e-6))
        if n < 1:
            return [e, length - e] if span > rule["gap"] else [length / 2.0]
        return [e + span * i / float(n) for i in range(n + 1)]
    # one hanger near the start joint, then enough more that the gap to the
    # next pipe's first hanger (e into that pipe) never exceeds the spacing
    pts = [e]
    while (length - pts[-1]) + e > s + 1e-6:
        nxt = min(pts[-1] + s, length - m)
        if nxt <= pts[-1] + 1e-6:
            break
        pts.append(nxt)
    # Last pipe before a fitting/end with no further pipe: support that joint too
    if far_is_joint and (length - pts[-1]) > e + 1e-6 and (length - e) - pts[-1] > rule["gap"]:
        pts.append(length - e)
    return pts


# ------------------------------------------------------------ selection
PIPEWORK_CAT = ElementId(BuiltInCategory.OST_FabricationPipework)


def is_pipe_straight(e):
    """MEP Fabrication PIPEWORK straight only (no ductwork, containment or hangers)."""
    try:
        return (isinstance(e, FabricationPart) and e.Category is not None
                and e.Category.Id == PIPEWORK_CAT and not e.IsAHanger() and e.IsAStraight())
    except Exception:
        return False


class StraightFilter(ISelectionFilter):
    def AllowElement(self, e):
        return is_pipe_straight(e)

    def AllowReference(self, ref, pt):
        return False


# ================================ MAIN ================================
if not os.path.exists(SETTINGS_FILE):
    forms.alert("Settings file not found:\n" + SETTINGS_FILE, exitscript=True)

rules = read_settings()
if not rules:
    forms.alert("No rows with a Family in hanger_settings.csv.", exitscript=True)

selected = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
CHOICE_SELECTED = "Selected pipe ({} elements selected)".format(len(selected)) if selected \
    else "Selected pipe (pick in the view)"
CHOICE_VIEW = "All pipe in this view ({})".format(ename(doc.ActiveView))
mode = forms.CommandSwitchWindow.show([CHOICE_SELECTED, CHOICE_VIEW],
                                      message="Place hangers on:")
if not mode:
    script.exit()

if mode == CHOICE_VIEW:
    # Everything Revit shows in the current view (respects crop region,
    # view range, hidden elements and filters)
    elems = list(FilteredElementCollector(doc, doc.ActiveView.Id).OfCategory(
        BuiltInCategory.OST_FabricationPipework).WhereElementIsNotElementType())
else:
    elems = selected
    if not elems:
        try:
            refs = uidoc.Selection.PickObjects(ObjectType.Element, StraightFilter(),
                                               "Select fabrication pipe, then click Finish")
            elems = [doc.GetElement(r.ElementId) for r in refs]
        except Exception:
            script.exit()

straights = [e for e in elems if is_pipe_straight(e)]
if not straights:
    forms.alert("No MEP fabrication pipework straights found ({}).".format(
        "in this view" if mode == CHOICE_VIEW else "in the selection"), exitscript=True)

hangers = existing_hanger_points(rules)
max_slope = math.sin(math.radians(MAX_SLOPE_DEG))
counts = {"placed": 0, "vertical": 0, "norule": 0, "short": 0, "near": 0}

horizontal = []
for part in straights:
    ends = pipe_ends(part)
    if ends is None:
        continue
    v = ends[1].Subtract(ends[0])
    if v.GetLength() > 1e-6 and abs(v.Normalize().Z) <= max_slope:
        horizontal.append(part)
    else:
        counts["vertical"] += 1
run_order = order_runs(horizontal)


class Cancelled(Exception):
    pass


class Progress(object):
    """pyRevit progress bar, one phase at a time. Raises Cancelled when the
    user clicks Cancel."""

    def __init__(self, pb):
        self.pb, self.label, self.done, self.total = pb, u"", 0, 1

    def phase(self, label, total):
        self.label, self.done, self.total = label, 0, max(1, int(total))
        self._show()

    def step(self):
        self.done = min(self.done + 1, self.total)
        self._show()

    def _show(self):
        try:
            self.pb.title = u"Place Hangers - %s ({value} of {max_value})" % self.label
        except Exception:
            pass
        self.pb.update_progress(self.done, self.total)
        if self.pb.cancelled:
            raise Cancelled()


_pb = forms.ProgressBar(title=u"Place Hangers", cancellable=True)
_pb.__enter__()                 # closed after the structural framing check below
prog = Progress(_pb)


def close_progress():
    try:
        _pb.__exit__(None, None, None)
    except Exception:
        pass


try:
    # Cancel raises Cancelled inside the transaction, which rolls it back: nothing placed
    with revit.Transaction("Place Fabrication Hangers", log_errors=False):
        prog.phase(u"Placing hangers", len(run_order))
        for part, start_idx, far_is_joint in run_order:
            prog.step()
            tag = "pipe id {}".format(part.Id.Value)
            ends = pipe_ends(part, start_idx)
            if ends is None:
                report.append("SKIPPED {} (couldn't read pipe ends)".format(tag))
                continue
            p0, p1, dia = ends
            vec = p1.Subtract(p0)
            length = vec.GetLength()
            if length < 1e-6:
                continue
            d = vec.Normalize()
            dia_in = dia * 12.0
            rule = match_rule(rules, part, dia_in)
            if rule is None:
                counts["norule"] += 1
                report.append("NO RULE {}: service '{}', material '{}', {:.2f}\"".format(
                    tag, part.ServiceName, material_name(part), dia_in))
                continue
            symbol = get_symbol(rule["family"], rule["type"])
            if symbol is None:
                report.append("MISSING FAMILY '{}' : '{}' - load it into the model ({})".format(
                    rule["family"], rule["type"], tag))
                continue
            if not symbol.IsActive:
                symbol.Activate()
                doc.Regenerate()

            r_out = outside_radius(part, d, length, dia)
            # Short pieces: only hang if no hanger on this pipe line is already within
            # the max spacing (hangers on neighbouring parallel pipes don't count)
            if rule["short"] and length < rule["short"]:
                half = length / 2.0
                if any(on_this_pipe(h, p0, d, length, r_out, half - rule["spacing"],
                                    half + rule["spacing"]) for h in hangers):
                    counts["short"] += 1
                    continue

            angle = math.atan2(d.Y, d.X) + math.radians(BASE_ROTATION_DEG + rule["rotate"])
            for dist in positions_along(length, rule, far_is_joint):
                pt = p0.Add(d.Multiply(dist))
                if any(on_this_pipe(h, p0, d, length, r_out, dist - rule["gap"], dist + rule["gap"])
                       for h in hangers):
                    counts["near"] += 1
                    continue
                bop_z = pt.Z - r_out                     # bottom of pipe at this hanger
                if rule["zref"] == "BOTTOM":
                    pt = XYZ(pt.X, pt.Y, bop_z)
                try:
                    lvl = level_below(pt.Z)
                    inst = doc.Create.NewFamilyInstance(pt, symbol, lvl, StructuralType.NonStructural)
                    doc.Regenerate()
                    set_elevation(inst, pt.Z)
                    be = inst.LookupParameter(BOTTOM_ELEV_PARAM)
                    if be is None or be.IsReadOnly:
                        dropdown_issues.add("{} / {}: '{}' {}".format(
                            rule["family"], rule["type"], BOTTOM_ELEV_PARAM,
                            "not found" if be is None else "is read-only"))
                    else:
                        base = 0.0
                        if BOTTOM_ELEV_FROM == "LEVEL":
                            hl = doc.GetElement(inst.LevelId)
                            base = hl.ProjectElevation if hl is not None else lvl.ProjectElevation
                        if be.StorageType == StorageType.Double:
                            be.Set(bop_z - base)
                    if abs(angle) > 1e-6:
                        axis = Line.CreateBound(pt, pt.Add(XYZ.BasisZ))
                        ElementTransformUtils.RotateElement(doc, inst.Id, axis, angle)
                    size_name = rule["size_param"] or DEFAULT_SIZE_PARAM
                    sp = inst.LookupParameter(size_name)
                    if sp is None and size_name != DEFAULT_SIZE_PARAM:
                        sp = inst.LookupParameter(DEFAULT_SIZE_PARAM)   # e.g. old 'Pipe Size' placeholder
                        if sp is not None:
                            size_name = DEFAULT_SIZE_PARAM
                    if size_name:
                        if sp is None or sp.IsReadOnly:
                            dropdown_issues.add("{} / {}: size parameter '{}' {}".format(
                                rule["family"], rule["type"], size_name,
                                "not found" if sp is None else "is read-only"))
                        else:
                            if sp.StorageType == StorageType.Double:
                                sp.Set(dia)
                            elif sp.StorageType == StorageType.String:
                                sp.Set("{:g}\"".format(dia_in))
                    # Family Type dropdowns: rod diameter (Hanger_B), cable gauge (Hanger_G)
                    for col in applicable(rule["family"]):
                        dd = DROPDOWN_PARAMS[col]          # (not 'd' - that's the pipe direction)
                        value = rule.get(col) or dd["default"]
                        if value:
                            problem = set_dropdown(doc, inst, dd["param"], value)
                            if problem:
                                dropdown_issues.add("{} / {}: {}".format(rule["family"], rule["type"], problem))
                    hangers.append(pt)
                    placed.append(inst)
                    placed_info.append((inst, pt, part.ServiceName, dia_in))
                    counts["placed"] += 1
                except Exception as ex:
                    report.append("ERROR {} at {:.2f} ft: {}".format(tag, dist, ex))

except Cancelled:
    close_progress()
    forms.alert("Cancelled. No hangers were placed.", title="Place Hangers")
    script.exit()
except Exception:
    close_progress()
    raise

# ------------------------------------------------------------ framing check
def element_label(el):
    """'Structural Framing - Family: Type' (identified by category, not by name)."""
    try:
        if isinstance(el, FamilyInstance):
            return "Structural Framing - {}: {}".format(el.Symbol.FamilyName, ename(el.Symbol))
    except Exception:
        pass
    return "Structural Framing - {}".format(ename(el))


def collect_links(document, transform, depth, found, seen, top=None):
    """(linkDoc, totalTransform, title, topLevelLinkInstance) for links and nested links."""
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
        collect_links(ldoc, t, depth + 1, found, seen, top_li)


def host_bbox(bb, t):
    pts = [t.OfPoint(XYZ(x, y, z)) for x in (bb.Min.X, bb.Max.X)
           for y in (bb.Min.Y, bb.Max.Y) for z in (bb.Min.Z, bb.Max.Z)]
    return (min(p.X for p in pts), min(p.Y for p in pts), min(p.Z for p in pts),
            max(p.X for p in pts), max(p.Y for p in pts), max(p.Z for p in pts))


def crop_xy(view):
    """Crop region of the view as a host-coordinate XY box, or None if not cropped."""
    try:
        if not view.CropBoxActive:
            return None
        cb = view.CropBox
        b = host_bbox(cb, cb.Transform)
        return b[0], b[1], b[3], b[4]
    except Exception:
        return None


_geo_opts = Options()
_geo_opts.DetailLevel = ViewDetailLevel.Fine


def solids_of(el):
    out = []
    geo = el.get_Geometry(_geo_opts)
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


def framing_in_view(view, area):
    """Structural framing shown in this view: host framing visible in the view, plus
    framing from links (and nested links) not hidden in the view, inside the crop region.
    area = XY box around the new hangers, to skip framing that can't be above them."""
    crop = crop_xy(view)
    tol = 1.0
    cands = []

    def keep(hb):
        if hb[3] < area[0] - tol or hb[0] > area[2] + tol or hb[4] < area[1] - tol or hb[1] > area[3] + tol:
            return False
        if crop and (hb[3] < crop[0] or hb[0] > crop[2] or hb[4] < crop[1] or hb[1] > crop[3]):
            return False
        return True

    for el in FilteredElementCollector(doc, view.Id).OfCategory(
            BuiltInCategory.OST_StructuralFraming).WhereElementIsNotElementType():
        bb = el.get_BoundingBox(None)
        if bb is not None:
            hb = host_bbox(bb, Transform.Identity)
            if keep(hb):
                cands.append({"el": el, "t": Transform.Identity, "hb": hb,
                              "label": element_label(el), "solids": None})

    links = []
    collect_links(doc, Transform.Identity, 0, links, set())
    for ldoc, t, title, top in links:
        try:
            if top.IsHidden(view):
                continue
        except Exception:
            pass
        for el in FilteredElementCollector(ldoc).OfCategory(
                BuiltInCategory.OST_StructuralFraming).WhereElementIsNotElementType():
            bb = el.get_BoundingBox(None)
            if bb is None:
                continue
            hb = host_bbox(bb, t)
            if keep(hb):
                cands.append({"el": el, "t": t, "hb": hb,
                              "label": "{}  (link: {})".format(element_label(el), title),
                              "solids": None})
    return cands


def framing_above(cands, pt):
    """(distance ft, framing description) for the nearest framing straight up, or None."""
    best = None
    for c in cands:
        hb = c["hb"]
        if not (hb[0] - 0.01 <= pt.X <= hb[3] + 0.01 and hb[1] - 0.01 <= pt.Y <= hb[4] + 0.01):
            continue
        if hb[5] <= pt.Z or hb[2] >= pt.Z + FRAMING_SEARCH_FT:
            continue
        if c["solids"] is None:
            c["solids"] = solids_of(c["el"])
        inv = c["t"].Inverse
        a = inv.OfPoint(pt)
        b = inv.OfPoint(pt.Add(XYZ(0, 0, FRAMING_SEARCH_FT)))
        line = Line.CreateBound(a, b)
        for sol in c["solids"]:
            try:
                r = sol.IntersectWithCurve(line, SolidCurveIntersectionOptions())
            except Exception:
                continue
            if r is not None and r.SegmentCount > 0:
                d = r.GetCurveSegment(0).GetEndPoint(0).DistanceTo(a)
                if best is None or d < best[0]:
                    best = (d, c["label"])
    return best


under_framing = []    # (hanger, service, size, framing, dist)
framing_note = ""
if CHECK_FRAMING and placed_info:
    view = doc.ActiveView
    xs = [i[1].X for i in placed_info]
    ys = [i[1].Y for i in placed_info]
    cands = framing_in_view(view, (min(xs), min(ys), max(xs), max(ys)))
    framing_cancelled = False
    try:
        # hangers are already placed; Cancel here only stops the check
        prog.phase(u"Checking structural framing", len(placed_info))
        for inst, pt, svc, size in placed_info:
            prog.step()
            try:
                hit = framing_above(cands, pt)
            except Exception:
                hit = None
            if hit:
                under_framing.append((inst, svc, size, hit[1], hit[0]))
    except Cancelled:
        framing_cancelled = True
    framing_note = "Structural framing check: view '{}', {} structural framing members near the new hangers.".format(
        ename(view), len(cands))
    if framing_cancelled:
        framing_note += " CHECK CANCELLED - only {} of {} hangers were checked.".format(
            prog.done - 1, len(placed_info))
close_progress()


output.print_md("## Place Fabrication Hangers")
output.print_md("**Mode:** {}  |  **Pipes:** {}  |  **Hangers placed:** {}".format(
    mode, len(straights), counts["placed"]))
output.print_md("Skipped - vertical: {}  |  no matching rule: {}  |  short piece already "
                "supported: {}  |  existing hanger too close: {}".format(
                    counts["vertical"], counts["norule"], counts["short"], counts["near"]))
for line in report:
    print(line)
for issue in sorted(dropdown_issues):
    print("DROPDOWN: " + issue)

if placed:
    try:
        uidoc.Selection.SetElementIds(List[ElementId]([p.Id for p in placed]))
    except Exception:
        pass

# ---- hangers with structural framing above: clickable table + pick list
if framing_note:
    output.print_md("*{}*".format(framing_note))
if under_framing:
    output.print_md("### Hangers under structural framing: {}".format(len(under_framing)))
    output.print_md("Click an ID to select and zoom to it in Revit.  " +
                    output.linkify([h[0].Id for h in under_framing], title="Select all of them"))
    output.print_table(
        table_data=[[output.linkify(h[0].Id), h[1], "{:g}\"".format(round(h[2], 3)),
                     h[3], "{:.2f} ft".format(h[4])] for h in under_framing],
        columns=["Hanger", "Service", "Size", "Structural framing above", "Distance up"])

    labels = {}
    for inst, svc, size, frm, dist in under_framing:
        text = "Hanger {}  |  {:g}\" {}  |  {}  ({:.2f} ft above)".format(
            inst.Id.Value, round(size, 3), svc, frm, dist)
        labels[text] = inst.Id
    picked = forms.SelectFromList.show(
        sorted(labels.keys()),
        title="Hangers under structural framing ({})".format(len(labels)),
        multiselect=True, button_name="Select and Zoom", width=900, height=500)
    if picked:
        ids = List[ElementId]([labels[t] for t in picked])
        uidoc.Selection.SetElementIds(ids)
        uidoc.ShowElements(ids)
elif CHECK_FRAMING and placed_info:
    output.print_md("No structural framing found above the new hangers.")
