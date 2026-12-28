# -*- coding: utf-8 -*-
"""Place trapezes (Hanger_G_Unitstrut generic models) across selected parallel
MEP Fabrication pipes. Shift+click for settings."""
__author__ = "HDH Plumbing"
__doc__ = ("Places trapezes across the selected fabrication pipes. Width = outside of pipes "
           "+ side clearance each side, rounded up to an even inch; set at the bottom of the "
           "lowest pipe. Spacing follows the hanger rule of the smallest pipe; hubless cast "
           "iron gets a trapeze within 14in of each side of every joint.\n\n"
           "Shift+click: trapeze settings.")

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
import hdh_trapeze
from hdh_hangers import set_dropdown, dropdown_options
import kl_settings

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

HERE = os.path.dirname(__file__)
S = hdh_trapeze.load(HERE)
IN = 1.0 / 12.0

WIDTH_PARAM = "CP_Trapeze Width Desired"
BOTTOM_ELEV_PARAM = "CP_Hung Object Bottom Elev"   # measured from the trapeze's level
ROD_PARAM = "CP_Rod Diameter Dropdown"          # <Railings> family type dropdown
CABLE_PARAM = "CP_Cable Gauge Dropdown"         # cable trapezes may use this instead
# Trapeze families offered at the start of each run (plus the one in the settings)
TRAPEZE_FAMILIES = [
    "Hanger_G_Unistrut_Trapeze_SI",
    "Hanger_G_Cable_Unistrut_Trapeze_SI",
]
# The family sits ON its level (Base Offset 0); CP_Hung Object Bottom Elev lifts it to the pipe.
TOP_ELEV_PARAM = "Upper End Top Elevation"
BOT_ELEV_PARAM = "Lower End Bottom Elevation"
MAX_SLOPE_DEG = 10.0          # steeper pipes are treated as vertical and skipped
PARALLEL_TOL_DEG = 2.0        # pipes within this angle of the bank direction are "parallel"
ELEV_TOL = 1.0 / 12.0 / 16.0  # 1/16" for the elevation comparison
FRAMING_SEARCH_FT = 20.0
HUBLESS_KEYS = ("(nh)", "hubless", "cast")   # service / material text = hubless cast iron

report = []
placed = []
placed_info = []      # (trapeze, point, width_in, pipe count)


def ename(e):
    try:
        return Element.Name.__get__(e)
    except Exception:
        return getattr(e, "Name", "")


# ------------------------------------------------------------ hanger rules (spacing)
def find_hanger_csv():
    """The hanger rules Place Hangers uses: the user's copy in %APPDATA%\\pyRevit\\KL Tools
    (seeded from the Place Hangers button folder), else any copy in the extension."""
    seed = os.path.join(os.path.dirname(HERE), "Place Hangers.pushbutton", "hanger_settings.csv")
    p = kl_settings.user_file("hanger_settings.csv", seed)
    if os.path.exists(p):
        return p
    panel = os.path.dirname(HERE)
    p = os.path.join(panel, "Place Hangers.pushbutton", "hanger_settings.csv")
    if os.path.exists(p):
        return p
    ext = panel
    while ext and not ext.lower().endswith(".extension"):
        parent = os.path.dirname(ext)
        if parent == ext:
            break
        ext = parent
    for root, dirs, files in os.walk(ext):
        if "hanger_settings.csv" in files:
            return os.path.join(root, "hanger_settings.csv")
    return None


def to_float(v, default):
    try:
        return float(str(v).strip())
    except Exception:
        return default


def read_hanger_rules():
    path = find_hanger_csv()
    rules = []
    if not path:
        return rules
    with codecs.open(path, "r", "utf-8-sig") as f:
        for r in csv.DictReader(f):
            r = dict((str(k).strip(), (v or "").strip()) for k, v in r.items() if k)
            rules.append({"service": r.get("ServiceContains", "").lower(),
                          "material": r.get("MaterialContains", "").lower(),
                          "min": to_float(r.get("MinSize_in"), 0.0),
                          "max": to_float(r.get("MaxSize_in"), 999.0),
                          "spacing": to_float(r.get("MaxSpacing_ft"), 0.0)})
    return rules


_cfg = FabricationConfiguration.GetFabricationConfiguration(doc)


def material_name(part):
    try:
        return _cfg.GetMaterialName(part.Material) or ""
    except Exception:
        return ""


def spacing_for(rules, part, dia_in):
    svc = (part.ServiceName or "").lower()
    mat = material_name(part).lower()
    for r in rules:
        if r["service"] and r["service"] not in svc:
            continue
        if r["material"] and r["material"] not in mat:
            continue
        if r["min"] - 0.01 <= dia_in <= r["max"] + 0.01 and r["spacing"] > 0:
            return r["spacing"]
    return None


def is_hubless(part):
    text = ((part.ServiceName or "") + " " + material_name(part)).lower()
    return any(k in text for k in HUBLESS_KEYS)


# ------------------------------------------------------------ pipe geometry
def end_conns(part):
    conns = [c for c in part.ConnectorManager.Connectors if c.ConnectorType == ConnectorType.End]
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


def outside_radius(part, direction, length, nominal):
    bb = part.get_BoundingBox(None)
    if bb is None:
        return nominal / 2.0
    r = ((bb.Max.Z - bb.Min.Z) - abs(direction.Z) * length) / 2.0
    return r if r > 0 else nominal / 2.0


def insulation(part):
    try:
        if part.HasInsulation:
            return part.InsulationThickness
    except Exception:
        pass
    return 0.0


def param_value(part, name):
    p = part.LookupParameter(name)
    if p is None or not p.HasValue:
        return None
    try:
        return p.AsDouble()
    except Exception:
        return None


# ------------------------------------------------------------ levels / placing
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


def family_types(family):
    """Type names of a loaded family, sorted (empty if not loaded)."""
    return sorted(set(ename(s) for s in FilteredElementCollector(doc).OfClass(FamilySymbol)
                      if s.FamilyName == family))


def get_symbol(family, typ):
    for s in FilteredElementCollector(doc).OfClass(FamilySymbol):
        if s.FamilyName == family and ename(s) == typ:
            return s
    return None


TIER_TOL = 2.0 / 12.0     # trapezes whose bottoms differ by more than this are different tiers


def existing_points(family):
    """Trapezes already in the model: XYZ(plan x, plan y, z of the trapeze bottom).
    The family sits on its level, so the bottom comes from CP_Hung Object Bottom Elev
    (else the location point) - that's what tells stacked tiers apart."""
    pts = []
    for fi in FilteredElementCollector(doc).OfClass(FamilyInstance):
        try:
            if fi.Symbol.FamilyName != family or not isinstance(fi.Location, LocationPoint):
                continue
            q = fi.Location.Point
            z = q.Z
            be = fi.LookupParameter(BOTTOM_ELEV_PARAM)
            lvl = doc.GetElement(fi.LevelId)
            if be is not None and be.HasValue and isinstance(lvl, Level):
                z = lvl.ProjectElevation + be.AsDouble()
            pts.append(XYZ(q.X, q.Y, z))
        except Exception:
            pass
    return pts


def trapeze_here(pt, pts):
    """An existing trapeze within 6\" in plan AND at the same tier (bottom elevation)."""
    for e in pts:
        if math.hypot(pt.X - e.X, pt.Y - e.Y) < 6 * IN and abs(pt.Z - e.Z) <= TIER_TOL:
            return True
    return False


# ------------------------------------------------------------ framing check (current view)
def element_label(el):
    """'Structural Framing - Family: Type' (identified by category, not by name)."""
    try:
        if isinstance(el, FamilyInstance):
            return "Structural Framing - {}: {}".format(el.Symbol.FamilyName, ename(el.Symbol))
    except Exception:
        pass
    return "Structural Framing - {}".format(ename(el))


def collect_links(document, transform, depth, found, seen, top=None):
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
                dist = r.GetCurveSegment(0).GetEndPoint(0).DistanceTo(a)
                if best is None or dist < best[0]:
                    best = (dist, c["label"])
    return best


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
families = []
for f in [S.get("Family")] + TRAPEZE_FAMILIES:
    if f and f not in families and family_types(f):
        families.append(f)
if not families:
    forms.alert("No trapeze family is loaded in this model.\n\nLoad one of:\n  {}".format(
        "\n  ".join(TRAPEZE_FAMILIES)), exitscript=True)

elems = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
if not elems:
    try:
        refs = uidoc.Selection.PickObjects(ObjectType.Element, StraightFilter(),
                                           "Select the pipes for the trapeze, then click Finish")
        elems = [doc.GetElement(r.ElementId) for r in refs]
    except Exception:
        script.exit()

OPT_OD = "Pipe outside diameter"
OPT_INS = "Outside of insulation"
LEAVE_ROD = "(leave as family default)"


class RunOptions(forms.WPFWindow):
    """Start-of-run choices: trapeze family, width from pipe OD / insulation, and
    rod diameter (or cable gauge, for families that use that instead)."""
    def __init__(self):
        forms.WPFWindow.__init__(self, os.path.join(HERE, "run_options.xaml"))
        self.ok = False
        self.width_cb.ItemsSource = [OPT_OD, OPT_INS]
        self.width_cb.SelectedIndex = 0
        self.family_cb.ItemsSource = families
        fam = S.get("Family") if S.get("Family") in families else families[0]
        self.family_cb.SelectedItem = fam
        self.family_cb.SelectionChanged += self.family_changed
        self.family_changed(None, None)

    def family_changed(self, sender, args):
        fam = str(self.family_cb.SelectedItem)
        types = family_types(fam)
        keep = (S.get("TypeByFamily") or {}).get(fam) or (S.get("Type") if fam == S.get("Family") else "")
        self.type = keep if keep in types else (types[0] if types else "")
        # rod diameter, or cable gauge when the family has no rod dropdown
        self.dd_param = ROD_PARAM
        opts = list(dropdown_options(doc, fam, ROD_PARAM))
        if not opts:
            cab = list(dropdown_options(doc, fam, CABLE_PARAM))
            if cab:
                self.dd_param, opts = CABLE_PARAM, cab
        self.rod_lbl.Text = "Cable gauge" if self.dd_param == CABLE_PARAM else "Rod diameter"
        keep_dd = (S.get("DropdownByFamily") or {}).get(fam)
        if keep_dd is None and fam == S.get("Family"):
            keep_dd = S.get("RodDiameter", "")
        keep_dd = keep_dd or ""
        if keep_dd and keep_dd not in opts:
            opts = [keep_dd] + opts
        self.rod_cb.ItemsSource = [LEAVE_ROD] + opts
        self.rod_cb.SelectedItem = keep_dd if keep_dd else LEAVE_ROD
        self.info_tb.Text = "{} : {}   |   {} pipe element(s) selected".format(
            fam, self.type, len(elems))
        if not opts:
            self.info_tb.Text += "\n(No rod diameter or cable gauge options found for this family.)"

    def ok_click(self, sender, args):
        self.ok = True
        self.family = str(self.family_cb.SelectedItem)
        self.width = str(self.width_cb.SelectedItem)
        r = str(self.rod_cb.SelectedItem) if self.rod_cb.SelectedItem else LEAVE_ROD
        self.rod = "" if r == LEAVE_ROD else r
        self.Close()

    def cancel_click(self, sender, args):
        self.Close()


opts = RunOptions()
opts.ShowDialog()
if not opts.ok:
    script.exit()
width_from = opts.width
use_insulation = width_from == OPT_INS
rod_choice = opts.rod
dd_param = opts.dd_param
family = opts.family
family_type = opts.type
symbol = get_symbol(family, family_type)
if symbol is None:
    forms.alert("Trapeze family '{}' : '{}' isn't loaded in this model.".format(family, family_type),
                exitscript=True)
# remember the choices as next run's defaults
S["Family"], S["Type"] = family, family_type
S.setdefault("TypeByFamily", {})[family] = family_type
S.setdefault("DropdownByFamily", {})[family] = rod_choice
if dd_param == ROD_PARAM:
    S["RodDiameter"] = rod_choice
try:
    hdh_trapeze.save(HERE, S)
except Exception:
    pass

# ---- collect horizontal fabrication straights
max_slope = math.sin(math.radians(MAX_SLOPE_DEG))
pipes = []
skipped_vertical = 0
for e in elems:
    if not is_pipe_straight(e):
        continue
    cs = end_conns(e)
    if cs is None:
        continue
    p0, p1 = cs[0].Origin, cs[1].Origin
    v = p1.Subtract(p0)
    length = v.GetLength()
    if length < 1e-6:
        continue
    d = v.Normalize()
    if abs(d.Z) > max_slope:
        skipped_vertical += 1
        continue
    try:
        dia = cs[0].Radius * 2.0
    except Exception:
        dia = 0.0
    r = outside_radius(e, d, length, dia)
    if use_insulation:
        r += insulation(e)
    pipes.append({"part": e, "conns": cs, "p0": p0, "p1": p1, "dir": d, "len": length,
                  "dia": dia, "r": r, "hubless": is_hubless(e)})

if not pipes:
    forms.alert("No horizontal MEP fabrication pipework in the selection.", exitscript=True)

# ---- bank direction = longest pipe; keep only pipes parallel to it
ref = max(pipes, key=lambda p: p["len"])
u = XYZ(ref["dir"].X, ref["dir"].Y, 0).Normalize()
vdir = XYZ(-u.Y, u.X, 0)
origin = ref["p0"]
cos_tol = math.cos(math.radians(PARALLEL_TOL_DEG))
bank, not_parallel = [], []
for p in pipes:
    flat = XYZ(p["dir"].X, p["dir"].Y, 0)
    if flat.GetLength() > 1e-6 and abs(flat.Normalize().DotProduct(u)) >= cos_tol:
        bank.append(p)
    else:
        not_parallel.append(p)


def s_of(pt):
    return pt.Subtract(origin).DotProduct(u)


def t_of(pt):
    return pt.Subtract(origin).DotProduct(vdir)


for p in bank:
    sa, sb = s_of(p["p0"]), s_of(p["p1"])
    za, zb = p["p0"].Z, p["p1"].Z
    if sa > sb:
        sa, sb, za, zb = sb, sa, zb, za
    p["s0"], p["s1"], p["z0"], p["z1"] = sa, sb, za, zb
    p["t"] = (t_of(p["p0"]) + t_of(p["p1"])) / 2.0


def z_center_at(p, s):
    if p["s1"] - p["s0"] < 1e-9:
        return p["z0"]
    k = (s - p["s0"]) / (p["s1"] - p["s0"])
    return p["z0"] + (p["z1"] - p["z0"]) * k


# ---- classify each pipe end: joint (pipe continues in line) or event (end of run,
#      branch fitting, elevation offset / change of direction)
def collinear_next(conn, p):
    """True if this end continues straight on (directly or through a 2-connector
    inline part like a coupling/reducer) into a collinear horizontal straight."""
    q = partner_of(conn)
    if q is None:
        return False, None
    owner = q.Owner
    nxt_conn = None
    if isinstance(owner, FabricationPart):
        try:
            straight = owner.IsAStraight()
        except Exception:
            straight = False
        if straight:
            nxt_conn = q
        else:
            others = [c for c in owner.ConnectorManager.Connectors]
            if len(others) != 2:
                return False, None                 # tee / wye / cross = branch
            far = [c for c in others if c.Origin.DistanceTo(q.Origin) > 1e-4]
            if not far:
                return False, None
            q2 = partner_of(far[0])
            if q2 is None or not isinstance(q2.Owner, FabricationPart):
                return False, None
            try:
                if not q2.Owner.IsAStraight():
                    return False, None
            except Exception:
                return False, None
            nxt_conn = q2
    if nxt_conn is None:
        return False, None
    nxt = nxt_conn.Owner
    cs = end_conns(nxt)
    if cs is None:
        return False, None
    nd = cs[1].Origin.Subtract(cs[0].Origin)
    if nd.GetLength() < 1e-6:
        return False, None
    nd = nd.Normalize()
    if abs(nd.DotProduct(p["dir"])) < cos_tol:
        return False, None                         # elbow / change of direction
    # same line: lateral and vertical offset at the joint must match
    if abs(t_of(nxt_conn.Origin) - t_of(conn.Origin)) > 0.05 or abs(nxt_conn.Origin.Z - conn.Origin.Z) > 0.05:
        return False, None                         # offset
    return True, (s_of(conn.Origin) + s_of(nxt_conn.Origin)) / 2.0


events = []       # s positions: end of run / branch / offset
joints = []       # (s, hubless) coupling positions
for p in bank:
    for c in p["conns"]:
        ok, js = collinear_next(c, p)
        if ok:
            joints.append((js, p["hubless"]))
        else:
            events.append(s_of(c.Origin))
cover_lo = min(p["s0"] for p in bank)
cover_hi = max(p["s1"] for p in bank)
events += [cover_lo, cover_hi]
events = sorted(set(round(e, 4) for e in events))

# ---- spacing = hanger rule of the smallest pipe selected
rules = read_hanger_rules()
smallest = min(bank, key=lambda p: p["dia"])
spacing = None
if S.get("UseHangerSpacing", True):
    spacing = spacing_for(rules, smallest["part"], smallest["dia"] * 12.0)
spacing_src = "hanger rule for smallest pipe ({:g}\" {})".format(
    round(smallest["dia"] * 12.0, 3), smallest["part"].ServiceName)
if not spacing:
    spacing = float(S.get("FallbackSpacing_ft", 8.0))
    spacing_src = "fallback spacing (no hanger rule matched the smallest pipe)"

MIN = float(S.get("MinDistance_in", 12.0)) * IN
HUB = float(S.get("HublessJointDistance_in", 14.0)) * IN
OFFJ = float(S.get("MinFromJoint_in", 3.0)) * IN
CLEAR = float(S.get("SideClearance_in", 3.375)) * IN
INC = float(S.get("WidthIncrement_in", 2.0))


def pipes_at(s):
    return [p for p in bank if p["s0"] + 1e-6 < s < p["s1"] - 1e-6]


def off_couplings(s, lo, hi):
    """Nudge a position off any coupling (MinFromJoint), staying inside [lo, hi]."""
    for js, _ in joints:
        if abs(s - js) < OFFJ:
            for cand in (js + OFFJ + 0.5 * IN, js - OFFJ - 0.5 * IN):
                if lo - 1e-6 <= cand <= hi + 1e-6:
                    return cand
    return s


positions = []
short_regions = 0
for a, b in zip(events[:-1], events[1:]):
    A, B = a + MIN, b - MIN
    mid = (a + b) / 2.0
    if not pipes_at(mid):
        continue                                   # nothing runs here
    if B < A:
        if b - a > 1.0:                            # (tiny gaps are just the fitting itself)
            short_regions += 1
        continue
    # (position, window lo, window hi): the window is how far a trapeze may slide
    # to get its rods clear of framing without breaking its rule
    pts = [(A, A, B), (B, A, B)] if B - A > 1 * IN else [((A + B) / 2.0, A, B)]
    # hubless cast iron: within HUB of each side of every joint (may only slide toward the joint)
    for js, hub in joints:
        if not hub or not (a < js < b):
            continue
        for side, lo, hi in ((js - HUB, js - HUB, js - OFFJ), (js + HUB, js + OFFJ, js + HUB)):
            if A - 1e-6 <= side <= B + 1e-6:
                pts.append((side, max(lo, A), min(hi, B)))
    pts = sorted(pts)
    merged = []
    for x in pts:
        if not merged or x[0] - merged[-1][0] > 1 * IN:
            merged.append(x)
        else:                                      # keep the tighter window
            m = merged[-1]
            merged[-1] = (m[0], max(m[1], x[1]), min(m[2], x[2]))
    filled = []
    for i, x in enumerate(merged):
        filled.append(x)
        if i + 1 < len(merged):
            gap = merged[i + 1][0] - x[0]
            if gap > spacing + 1e-6:
                n = int(math.ceil(gap / spacing - 1e-6))
                filled += [(x[0] + gap * k / float(n), A, B) for k in range(1, n)]
    for x, lo, hi in filled:
        x = off_couplings(x, A, B)
        if pipes_at(x):
            positions.append((x, lo, hi))
positions.sort()

# ---- elevation consistency (Upper End Top / Lower End Bottom Elevation)
for p in bank:
    p["top"] = param_value(p["part"], TOP_ELEV_PARAM)
    p["bot"] = param_value(p["part"], BOT_ELEV_PARAM)


def same(vals):
    vals = [x for x in vals if x is not None]
    return bool(vals) and (max(vals) - min(vals)) <= ELEV_TOL


def pipes_line_up(here):
    """Pipes sharing ONE trapeze: same Upper End Top OR same Lower End Bottom Elevation."""
    if len(here) < 2:
        return True
    return same([p["top"] for p in here]) or same([p["bot"] for p in here])


elev_mismatch = []     # (s, [pipes]) trapezes whose pipes don't line up

# ---- framing candidates around the bank
cands = []
framing_note = ""
if S.get("CheckFraming", True):
    xs, ys = [], []
    for p in bank:
        bb = p["part"].get_BoundingBox(None)
        if bb is not None:
            xs += [bb.Min.X, bb.Max.X]
            ys += [bb.Min.Y, bb.Max.Y]
    if xs:
        cands = framing_in_view(doc.ActiveView, (min(xs), min(ys), max(xs), max(ys)))
    framing_note = "Structural framing check: view '{}', {} structural framing members near the pipe.".format(
        ename(doc.ActiveView), len(cands))

existing = []                     # trapezes of either family already in the model
for _f in set(families + [family]):
    existing += existing_points(_f)
ROD_OFF = float(S.get("RodOffsetFromEnd_in", 1.1875)) * IN
MAX_SHIFT = float(S.get("MaxFramingShift_in", 12.0)) * IN
STEP = 1.0 * IN


def trapeze_geom(s):
    """(pipes, width_in, t_center, bottom_z, point, [rod points]) at s, or None."""
    here = pipes_at(s)
    if not here:
        return None
    t_lo = min(p["t"] - p["r"] for p in here)
    t_hi = max(p["t"] + p["r"] for p in here)
    width_in = (t_hi - t_lo) * 12.0 + 2 * CLEAR * 12.0
    width_in = math.ceil(width_in / INC - 1e-9) * INC
    t_c = (t_lo + t_hi) / 2.0
    bottom = min(z_center_at(p, s) - p["r"] for p in here)     # lowest pipe
    xy = origin.Add(u.Multiply(s)).Add(vdir.Multiply(t_c))
    pt = XYZ(xy.X, xy.Y, bottom)
    half = width_in * IN / 2.0 - ROD_OFF
    rods = [pt.Add(vdir.Multiply(half)), pt.Add(vdir.Multiply(-half))]
    return here, width_in, t_c, bottom, pt, rods


def rods_blocked(rods):
    hits = []
    for r in rods:
        try:
            h = framing_above(cands, r)
        except Exception:
            h = None
        if h:
            hits.append(h)
    return hits


def on_coupling(s):
    return any(abs(s - js) < OFFJ for js, _ in joints)


def choose_position(s, lo, hi, prev_final, nxt):
    """Slide the trapeze (up to MAX_SHIFT, inside its window, keeping spacing to its
    neighbours) until neither rod is under structural framing."""
    g = trapeze_geom(s)
    if g is None:
        return s, None, False, []
    if not cands:
        return s, g, False, []
    first_hits = rods_blocked(g[5])
    if not first_hits:
        return s, g, False, []
    k = 1
    while k * STEP <= MAX_SHIFT + 1e-9:
        for cand in (s + k * STEP, s - k * STEP):
            if cand < lo - 1e-6 or cand > hi + 1e-6 or on_coupling(cand):
                continue
            if prev_final is not None and cand - prev_final > spacing + 1e-6:
                continue
            if nxt is not None and nxt - cand > spacing + 1e-6:
                continue
            gc = trapeze_geom(cand)
            if gc is None:
                continue
            if not rods_blocked(gc[5]):
                return cand, gc, True, []
        k += 1
    return s, g, False, first_hits


shifted_count = [0]
under_framing = []
param_issues = set()
angle = math.atan2(u.Y, u.X) + math.radians(float(S.get("RotateDeg", 90.0)))

with revit.Transaction("Place Trapezes"):
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    prev_final = None
    for idx, (s0_, lo, hi) in enumerate(positions):
        nxt = positions[idx + 1][0] if idx + 1 < len(positions) else None
        s, g, shifted, rod_hits = choose_position(s0_, lo, hi, prev_final, nxt)
        if g is None:
            continue
        here, width_in, t_c, bottom, pt, rods = g
        prev_final = s
        if shifted:
            shifted_count[0] += 1
        if trapeze_here(pt, existing):
            report.append("SKIPPED at {:.2f} ft - a trapeze is already there (same tier)".format(s))
            continue
        try:
            lvl = level_below(pt.Z)
            at_level = XYZ(pt.X, pt.Y, lvl.ProjectElevation)   # family sits on its level
            inst = doc.Create.NewFamilyInstance(at_level, symbol, lvl, StructuralType.NonStructural)
            doc.Regenerate()
            bo = inst.LookupParameter("Base Offset")
            if bo is not None and not bo.IsReadOnly and abs(bo.AsDouble()) > 1e-6:
                bo.Set(0.0)
            ElementTransformUtils.RotateElement(
                doc, inst.Id, Line.CreateBound(at_level, at_level.Add(XYZ.BasisZ)), angle)
            wp = inst.LookupParameter(WIDTH_PARAM)
            if wp is None or wp.IsReadOnly:
                param_issues.add("'{}' {}".format(WIDTH_PARAM, "not found" if wp is None else "is read-only"))
            else:
                wp.Set(width_in * IN)
            be = inst.LookupParameter(BOTTOM_ELEV_PARAM)
            if be is None or be.IsReadOnly:
                param_issues.add("'{}' {}".format(BOTTOM_ELEV_PARAM, "not found" if be is None else "is read-only"))
            else:
                hl = doc.GetElement(inst.LevelId)
                be.Set(bottom - (hl.ProjectElevation if hl is not None else lvl.ProjectElevation))
            if rod_choice:
                problem = set_dropdown(doc, inst, dd_param, rod_choice)
                if problem:
                    param_issues.add(problem)
            if rod_hits:
                h = rod_hits[0]
                under_framing.append((inst, width_in, len(here), h[1], h[0]))
            existing.append(pt)                       # pt.Z = trapeze bottom
            placed.append(inst)
            placed_info.append((inst, pt, width_in, len(here)))
            if not pipes_line_up(here):
                elev_mismatch.append((inst, here))
        except Exception as ex:
            report.append("ERROR at {:.2f} ft along the run: {}".format(s, ex))

# ================================ REPORT ===============================
output.print_md("## Place Trapezes")
output.print_md("**Pipes in bank:** {}  |  **Trapezes placed:** {}  |  **Width from:** {}".format(
    len(bank), len(placed), width_from))
output.print_md("**Spacing:** {:g} ft - {}".format(round(spacing, 3), spacing_src))
if cands:
    output.print_md("Moved {} trapeze(s) along the run so the rods clear structural framing.".format(
        shifted_count[0]))
if not_parallel:
    output.print_md("Skipped {} pipe(s) not parallel to the run: {}".format(
        len(not_parallel), " ".join(output.linkify(p["part"].Id) for p in not_parallel)))
if skipped_vertical:
    output.print_md("Skipped {} vertical pipe(s).".format(skipped_vertical))
if short_regions:
    output.print_md("{} stretch(es) between ends/branches/offsets were shorter than 2 x {:g}in "
                    "and got no trapeze.".format(short_regions, MIN * 12))
for line in report:
    print(line)
for issue in sorted(param_issues):
    print("PARAMETER: " + issue)
if placed:
    output.print_md("**Placed:** " + output.linkify([p.Id for p in placed], title="Select all") + "  " +
                    " ".join(output.linkify(p.Id) for p in placed))
    try:
        uidoc.Selection.SetElementIds(List[ElementId]([p.Id for p in placed]))
    except Exception:
        pass
if framing_note:
    output.print_md("*{}*".format(framing_note))
if under_framing:
    output.print_md("### Trapezes with a rod still under structural framing (couldn't slide clear): {}".format(
        len(under_framing)))
    output.print_table(
        table_data=[[output.linkify(h[0].Id), "{:g}\"".format(h[1]), h[2], h[3], "{:.2f} ft".format(h[4])]
                    for h in under_framing],
        columns=["Trapeze", "Width", "Pipes", "Structural framing above", "Distance up"])

# ---- pop-ups after the run
# Offsets in the run are fine - each trapeze follows the pipes it sits under.
levels_in_run = sorted(set(round(p["bot"], 3) for p in bank if p["bot"] is not None))
if len(levels_in_run) > 1:
    output.print_md("Run has {} pipe elevations (offsets) - each trapeze is set to the pipes it "
                    "sits under: bottoms at {} ft".format(
                        len(levels_in_run), ", ".join("{:.4f}".format(x) for x in levels_in_run)))

if elev_mismatch:
    lines = []
    seen = set()
    output.print_md("### Trapezes where the pipes on it don't line up: {}".format(len(elev_mismatch)))
    for inst, here in elev_mismatch:
        output.print_md("Trapeze " + output.linkify(inst.Id) + " - pipes: " +
                        " ".join(output.linkify(p["part"].Id) for p in here))
        for p in here:
            if p["part"].Id.Value in seen:
                continue
            seen.add(p["part"].Id.Value)
            lines.append("{}  {:g}\" {}   top {}   bottom {}".format(
                p["part"].Id.Value, round(p["dia"] * 12, 3), p["part"].ServiceName,
                "{:.4f} ft".format(p["top"]) if p["top"] is not None else "?",
                "{:.4f} ft".format(p["bot"]) if p["bot"] is not None else "?"))
    forms.alert("{} trapeze(s) carry pipes that don't share the same Upper End Top Elevation or "
                "Lower End Bottom Elevation.\n\nThose trapezes were placed at the bottom of the "
                "LOWEST pipe on them. Clickable details are in the results window.\n\n".format(
                    len(elev_mismatch)) +
                "\n".join(lines[:12]) + ("\n..." if len(lines) > 12 else ""),
                title="Pipe elevations differ")

if under_framing:
    labels = {}
    for inst, w, n, frm, dist in under_framing:
        labels["Trapeze {}  |  {:g}\" wide, {} pipes  |  {}  ({:.2f} ft above)".format(
            inst.Id.Value, w, n, frm, dist)] = inst.Id
    picked = forms.SelectFromList.show(sorted(labels.keys()),
                                       title="Rods under structural framing ({})".format(len(labels)),
                                       multiselect=True, button_name="Select and Zoom",
                                       width=900, height=500)
    if picked:
        ids = List[ElementId]([labels[t] for t in picked])
        uidoc.Selection.SetElementIds(ids)
        uidoc.ShowElements(ids)
