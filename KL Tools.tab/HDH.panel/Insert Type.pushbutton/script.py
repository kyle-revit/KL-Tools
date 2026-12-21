# -*- coding: utf-8 -*-
"""
HDH Dusty - Insert Type  (run AFTER CP Hanger Desc)

Runs on these elements in the ACTIVE view:
  - Seismic_ISAT_SeismicSupport_Conduit_SI   (Part A)
  - Sleeve_Floor_Generic_Round               (sleeves)
  - BIMrx_Points on MEP Fabrication hangers, nested in other pipe
    accessories, or standalone                (Part B)
Families matching IGNORE_FAMILY_KEYWORDS (lib/hdh_dusty.py) are skipped.

PART A - Seismic hangers
  A1  TS_Point_Description by type:  1/2 -> SEISMIC 1/2" DDI+,  5/8 -> SEISMIC 5/8" DDI+
  A2  Nested BIMrx_Point: BIMrx_Point Description -> Insert Type, Comments,
      CP_Hanger Description (BEAM CLAMP prefix if a beam clamp is within CLAMP_TOL_IN)

SLEEVES
  TS_Point_Description = CAN <TS_Diameter> W X <TS_Height> H
  Nested BIMrx_Point: BIMrx_Point Description -> Insert Type, Comments

PART B - BIMrx_Points (Insert Type from BIMrx_Point Description, Comments = same text)
  1  BEAM CLAMP flag if Insert Type / Comments / chart already says it
  2  SEISMIC 1/2" / 5/8" DDI+ phrase
  3  CAN descriptions and SAME_AS_DESCRIPTION_WORDS groups written as-is
  4  Chart lookup, then CHART_KEYWORDS (#2 cable -> GRIPPLE), otherwise VERIFY
  Beam clamp within CLAMP_TOL_IN of the point's hanger -> "BEAM CLAMP " in front,
  DDI+ / INSERT removed.

LEFT AS IS (nothing written, never VERIFY)
  - CONTROL POINT / NOT IN USE points (lib/hdh_dusty.py)
  - Points whose Insert Type AND Comments both contain an EXEMPT_IF_INSERT_AND_COMMENTS
    text (EMBED UNISTRUT RISER SUPPORT, TD-1 CORNER CONFIRM DEPRESSION,
    18" x 18" BLOCKOUT CORNER) - these need no BIMrx_Point Description

A progress bar shows each part; Cancel undoes the whole run (nothing is changed).
"""
__title__ = "Insert\nType"
__doc__ = ("Writes Insert Type and Comments on BIMrx_Points (chart rules, seismic, sleeves, "
           "beam clamp) in the active view. Run after CP Hanger Desc.")
__persistentengine__ = True     # keeps the modeless issues window working

import re
import math
from Autodesk.Revit.DB import (
    BuiltInCategory, FamilyInstance, StorageType, FilteredElementCollector,
    BoundingBoxIntersectsFilter, BoundingBoxContainsPointFilter, Outline, XYZ,
    Options, ViewDetailLevel, Solid, Mesh, GeometryInstance, Transaction
)
import hdh_dusty as H
from hdh_dusty import norm, family_name, type_name, is_family, find_param, \
    get_text, get_param_text, set_text, cat_id, point_location

doc = __revit__.ActiveUIDocument.Document
uidoc = __revit__.ActiveUIDocument

# =============================== SETTINGS ====================================
# ---- Part A: seismic hangers ----
HOST_FAMILY = "Seismic_ISAT_SeismicSupport_Conduit_SI"
TYPE_MAP = [                      # (text found in the type name, value to write)
    ('1/2', 'SEISMIC 1/2" DDI+'),
    ('5/8', 'SEISMIC 5/8" DDI+'),
]
HOST_PARAM      = "TS_Point_Description"
SEISMIC_TARGETS = ["Insert Type", "Comments", "CP_Hanger Description"]

# ---- Sleeves (CAN points) ----
SLEEVE_FAMILY     = "Sleeve_Floor_Generic_Round"
SLEEVE_DIA        = "TS_Diameter"
SLEEVE_HEIGHT     = "TS_Height"
SLEEVE_FORMAT     = 'CAN {dia} W X {height} H'
SLEEVE_TARGETS    = ["Insert Type", "Comments"]
USE_PROJECT_UNITS = False       # False = inches with fractions (4 1/2"), True = as Revit shows
INCH_ROUNDING     = 16          # nearest 1/16"

# Description parameter on the BIMrx_Point - first one found is used
DESC_PARAMS = ["BIMrx_Point Description", "Description"]

# ---- Beam clamp proximity ----
BEAM_CLAMP_FAMILY   = "Steel_ISAT-BC#5_SeismicSupport_BeamClamp"
CLAMP_TOL_IN        = 1.0     # hanger-to-beam-clamp distance that triggers the prefix
HANGER_MATCH_TOL_IN = 2.0     # how close a BIMrx_Point must be to a hanger to belong to it
SAMPLE_STEP_IN      = 1.0     # spacing of sample points along geometry edges
BEAM_CLAMP_PREFIX   = "BEAM CLAMP "
PREFIX_PARAMS       = ["Insert Type", "Comments", "CP_Hanger Description"]

# ---- Part B: Insert Type rules ----
WRITE_PARAM     = "Insert Type"
COPY_INSERT_TO  = ["Comments"]      # always get the same text as Insert Type
BEAM_CLAMP_TEXT = "BEAM CLAMP"
VERIFY_TEXT     = "VERIFY"

# Points left as is when BOTH Insert Type and Comments contain one of these
# (no BIMrx_Point Description needed, never VERIFY)
EXEMPT_IF_INSERT_AND_COMMENTS = [
    "EMBED UNISTRUT RISER SUPPORT",
    "TD-1 CORNER CONFIRM DEPRESSION",
    '18" x 18" BLOCKOUT CORNER',
]

# Descriptions where Insert Type = the description itself
# (CAN entries are not needed here, the CAN rule handles them)
SAME_AS_DESCRIPTION = [
    '2"-FD2-CAST-IN PLACE',
    '4"-AD1-CAST-IN-PLACE',
    '4"-DD1-CAST-IN PLACE',
    '18" x 18" BLOCKOUT CORNER',
    'BEAM CLAMP CANTILEVER',
    'EMBED UNISTRUT RISER SUPPORT',
    'PD-2-CAST-IN-PLACE',
    'TD-1 CORNER CONFIRM DEPRESSION',
    'RD/OFD-1 (SD CENTER)',
    'RD/OFD-1 (OFD CENTER)',
    'RD/ODF-1 (OFD CENTER)',     # same item, ODF spelling
]

# Any description containing ALL the words in a group -> Insert Type = the description itself
SAME_AS_DESCRIPTION_WORDS = [
    ("BLOCKOUT", "CORNER"),
]

# Used when a description is NOT in the chart (checked in order)
CHART_KEYWORDS = [
    (r"#\s*2\s*CABLE", "GRIPPLE"),     # any #2 cable hanger
]

# Descriptions where Insert Type differs
CHART_OTHER = {
    'Fig 141 - NFPA Swivel Ring Hanger #2 Cable':   'GRIPPLE',
    'Fig 141F - NFPA Swivel Ring Hanger 0.375':     'DDI+ 3/8" INSERT',
    'Fig 141F - NFPA Swivel Ring Hanger #2 Cable':  'GRIPPLE',
    'Fig 151 - Swivel Ring Hanger #2 Cable':        'GRIPPLE',
    'Fig 151F - Swivel Ring Hanger #2 Cable':       'GRIPPLE',
    'Fig 451 - Clevis Hanger 0.375':                'DDI+ 3/8" INSERT',
    'Fig 451 - Clevis Hanger 0.500':                'DDI+ 1/2" INSERT',
    'Fig 451 - Clevis Hanger 0.625':                'DDI+ 5/8" INSERT',
    'Fig 451F - Clevis Hanger 0.375':               'DDI+ 3/8" INSERT',
    'Fig 451F - Clevis Hanger 0.500':               'DDI+ 1/2" INSERT',
    'Fig 455 Clevis wShield 0.375':                 'DDI+ 3/8" INSERT',
    'Fig 521 LRD - Galv .375':                      'DDI+ 3/8" INSERT',
    'Fig 521 LRD - Galv .500':                      'DDI+ 1/2" INSERT',
    'Fig 521 LRD - Galv .625':                      'DDI+ 5/8" INSERT',
    'ISAT-LRD .500':                                'DDI+ 1/2" INSERT',
    'MW-SPC - Plain .500':                          'DDI+ 1/2" INSERT',
    'MW-SPC - Plain .625':                          'DDI+ 5/8" INSERT',
    'Seismic Trapeze - 1.625 Strut - .500 Rod':     'DDI+ 5/8" INSERT',
    'Trapeze - Galv 1.625 Strut - #2 Cable':        'GRIPPLE',
    'Trapeze - Galv 1.625 Strut - .375 Rod':        'DDI+ 3/8" INSERT',
    'Trapeze - Galv 1.625 Strut - .500 Rod':        'DDI+ 1/2" INSERT',
    'Trapeze - Galv .8125 Strut - #2 Cable':        'GRIPPLE',
    'Trapeze - Galv .8125 Strut - .375 Rod':        'DDI+ 3/8" INSERT',
}

SHOW_ISSUES_WINDOW = True
# =============================================================================

CLAMP_TOL        = CLAMP_TOL_IN / 12.0
HANGER_MATCH_TOL = HANGER_MATCH_TOL_IN / 12.0
SAMPLE_STEP      = SAMPLE_STEP_IN / 12.0

CHART = {}
for _d in SAME_AS_DESCRIPTION:
    CHART[norm(_d)] = _d
for _d, _v in CHART_OTHER.items():
    CHART[norm(_d)] = _v

CAN_PATTERN = re.compile(r"\bCAN\b")
SEISMIC_PATTERN = re.compile(r'SEISMIC\s*(1/2|5/8)\s*"?\s*DDI\s*\+')


# ------------------------------ TEXT HELPERS ---------------------------------
def seismic_phrase(text):
    m = SEISMIC_PATTERN.search(norm(text))
    if m:
        return 'SEISMIC %s" DDI+' % m.group(1)
    return None


def strip_ddi(value):
    v = value or ""
    if re.search(r"DDI\s*\+", v, re.I):
        v = re.sub(r"DDI\s*\+", " ", v, flags=re.I)
        v = re.sub(r"\bINSERT\b", " ", v, flags=re.I)
    return re.sub(r"\s+", " ", v).strip()


def add_clamp_prefix(value):
    v = strip_ddi(value)
    if BEAM_CLAMP_TEXT in v.upper():
        return v
    return (BEAM_CLAMP_PREFIX + v).strip()


def is_exempt(e):
    """True when Insert Type AND Comments both contain an exempt text."""
    it = norm(get_param_text(e, "Insert Type"))
    cm = norm(get_param_text(e, "Comments"))
    for key in EXEMPT_IF_INSERT_AND_COMMENTS:
        k = norm(key)
        if k and k in it and k in cm:
            return True
    return False


def _gcd(a, b):
    while b:
        a, b = b, a % b
    return a


def fmt_inches(inches):
    """12.5 -> 12 1/2"   4.0 -> 4"   0.75 -> 3/4\""""
    total = int(round(inches * INCH_ROUNDING))
    whole, num = divmod(total, INCH_ROUNDING)
    if num == 0:
        return '%d"' % whole
    g = _gcd(num, INCH_ROUNDING)
    num, den = num // g, INCH_ROUNDING // g
    if whole == 0:
        return '%d/%d"' % (num, den)
    return '%d %d/%d"' % (whole, num, den)


def length_text(e, name):
    p, _ = find_param(e, name)
    if p is None or not p.HasValue:
        return None
    if p.StorageType == StorageType.Double:
        if USE_PROJECT_UNITS:
            return p.AsValueString()
        return fmt_inches(p.AsDouble() * 12.0)
    return get_text(p) or None


def get_description(e):
    for name in DESC_PARAMS:
        p, _ = find_param(e, name)
        if p is not None:
            return get_text(p), name
    return "", None


def nested_bimrx_points(inst, found=None):
    if found is None:
        found = []
    for sid in inst.GetSubComponentIds():
        sub = doc.GetElement(sid)
        if isinstance(sub, FamilyInstance):
            if H.is_bimrx_point(sub):
                found.append(sub)
            nested_bimrx_points(sub, found)
    return found


# ---------------------------- GEOMETRY HELPERS -------------------------------
GEO_OPT = Options()
GEO_OPT.DetailLevel = ViewDetailLevel.Fine
GEO_OPT.ComputeReferences = False
GEO_OPT.IncludeNonVisibleObjects = False
_geo_cache = {}


def _collect_geo(geom, solids, meshes):
    if geom is None:
        return
    for g in geom:
        if isinstance(g, Solid):
            if g.Faces.Size > 0:
                solids.append(g)
        elif isinstance(g, Mesh):
            meshes.append(g)
        elif isinstance(g, GeometryInstance):
            _collect_geo(g.GetInstanceGeometry(), solids, meshes)


def geo_data(e):
    key = e.Id.Value
    if key in _geo_cache:
        return _geo_cache[key]
    solids, meshes, pts = [], [], []
    try:
        _collect_geo(e.get_Geometry(GEO_OPT), solids, meshes)
    except Exception:
        pass
    for s in solids:
        for edge in s.Edges:
            try:
                c = edge.AsCurve()
                n = max(2, int(math.ceil(c.Length / SAMPLE_STEP)))
                for i in range(n + 1):
                    pts.append(c.Evaluate(float(i) / n, True))
            except Exception:
                pass
    for m in meshes:
        for v in m.Vertices:
            pts.append(v)
    data = {"solids": solids, "points": pts, "bb": e.get_BoundingBox(None)}
    _geo_cache[key] = data
    return data


def in_bb(p, bb, tol):
    return (bb.Min.X - tol <= p.X <= bb.Max.X + tol and
            bb.Min.Y - tol <= p.Y <= bb.Max.Y + tol and
            bb.Min.Z - tol <= p.Z <= bb.Max.Z + tol)


def bb_overlap(a, b, tol):
    return (a.Min.X - tol <= b.Max.X and b.Min.X - tol <= a.Max.X and
            a.Min.Y - tol <= b.Max.Y and b.Min.Y - tol <= a.Max.Y and
            a.Min.Z - tol <= b.Max.Z and b.Min.Z - tol <= a.Max.Z)


def expanded_outline(bb, tol):
    d = XYZ(tol, tol, tol)
    return Outline(bb.Min.Subtract(d), bb.Max.Add(d))


def min_dist(pt, solids, stop_at=0.0):
    best = None
    for s in solids:
        for f in s.Faces:
            try:
                r = f.Project(pt)
            except Exception:
                r = None
            if r is not None and (best is None or r.Distance < best):
                best = r.Distance
                if best <= stop_at:
                    return best
        for edge in s.Edges:
            try:
                r = edge.AsCurve().Project(pt)
            except Exception:
                r = None
            if r is not None and (best is None or r.Distance < best):
                best = r.Distance
                if best <= stop_at:
                    return best
    return best


def elements_near(da, db, tol):
    if da["bb"] is None or db["bb"] is None:
        return False
    if not bb_overlap(da["bb"], db["bb"], tol):
        return False
    for src, dst in ((da, db), (db, da)):
        for pt in src["points"]:
            if not in_bb(pt, dst["bb"], tol):
                continue
            if dst["solids"]:
                d = min_dist(pt, dst["solids"], tol)
                if d is not None and d <= tol:
                    return True
            else:
                for q in dst["points"]:
                    if pt.DistanceTo(q) <= tol:
                        return True
    return False


_clamp_cache = {}


def clamps_near(h):
    key = h.Id.Value
    if key in _clamp_cache:
        return _clamp_cache[key]
    hits = []
    d = geo_data(h)
    if d["bb"] is not None:
        col = FilteredElementCollector(doc) \
            .OfCategory(BuiltInCategory.OST_PipeAccessory) \
            .WhereElementIsNotElementType() \
            .WherePasses(BoundingBoxIntersectsFilter(expanded_outline(d["bb"], CLAMP_TOL)))
        for c in col:
            if c.Id.Value == key or not is_family(c, BEAM_CLAMP_FAMILY):
                continue
            if elements_near(d, geo_data(c), CLAMP_TOL):
                hits.append(c.Id.Value)
    _clamp_cache[key] = hits
    return hits


def parent_hangers(pt_elem):
    p = point_location(pt_elem)
    if p is None:
        return []
    found = []
    pf = BoundingBoxContainsPointFilter(p, HANGER_MATCH_TOL)
    for cat in (BuiltInCategory.OST_FabricationHangers, BuiltInCategory.OST_PipeAccessory):
        col = FilteredElementCollector(doc).OfCategory(cat) \
            .WhereElementIsNotElementType().WherePasses(pf)
        for h in col:
            if h.Id == pt_elem.Id:
                continue
            if cat == BuiltInCategory.OST_PipeAccessory and not is_family(h, HOST_FAMILY):
                continue
            if H.is_ignored(h):
                continue
            d = geo_data(h)
            if d["solids"]:
                dist = min_dist(p, d["solids"], 0.0)
                if dist is None or dist > HANGER_MATCH_TOL:
                    continue
            found.append(h)
    return found


def bimrx_points_near(h):
    d = geo_data(h)
    if d["bb"] is None:
        return []
    col = FilteredElementCollector(doc) \
        .OfCategory(BuiltInCategory.OST_GenericModel) \
        .WhereElementIsNotElementType() \
        .WherePasses(BoundingBoxIntersectsFilter(expanded_outline(d["bb"], HANGER_MATCH_TOL)))
    found = []
    for g in col:
        if not H.is_bimrx_point(g):
            continue
        p = point_location(g)
        if p is None or not in_bb(p, d["bb"], HANGER_MATCH_TOL):
            continue
        if d["solids"]:
            dist = min_dist(p, d["solids"], 0.0)
            if dist is None or dist > HANGER_MATCH_TOL:
                continue
        found.append(g)
    return found


def beam_clamp_check(pt_elem, known_parents=()):
    parents = list(known_parents)
    ids = set(h.Id.Value for h in parents)
    for h in parent_hangers(pt_elem):
        if h.Id.Value not in ids:
            parents.append(h)
            ids.add(h.Id.Value)
    hits = []
    for h in parents:
        for cid in clamps_near(h):
            hits.append("%s->%s" % (h.Id.Value, cid))
    return len(parents), hits


# ----------------------------- PART B RULES ----------------------------------
def insert_type_rules(e):
    """Returns (param, value, message, text_flag). param is None when skipped."""
    out_p, _ = find_param(e, WRITE_PARAM)
    if out_p is None or out_p.IsReadOnly or out_p.StorageType != StorageType.String:
        return None, None, "SKIPPED - '%s' missing, read-only, or not text" % WRITE_PARAM, False

    desc, _      = get_description(e)
    chart_result = CHART.get(norm(desc))
    insert_txt   = get_param_text(e, "Insert Type")
    comments_txt = get_param_text(e, "Comments")

    text_flag = (BEAM_CLAMP_TEXT in insert_txt.upper() or
                 BEAM_CLAMP_TEXT in comments_txt.upper() or
                 (chart_result is not None and BEAM_CLAMP_TEXT in chart_result.upper()))

    phrase = seismic_phrase(desc) or seismic_phrase(insert_txt)
    if phrase:
        return out_p, phrase, phrase, text_flag

    if desc and CAN_PATTERN.search(norm(desc)):
        return out_p, desc, desc, text_flag

    if desc:
        nd = norm(desc)
        for words in SAME_AS_DESCRIPTION_WORDS:
            if all(w.upper() in nd for w in words):
                return out_p, desc, desc, text_flag

    if chart_result is None and desc:
        nd = norm(desc)
        for pattern, value in CHART_KEYWORDS:
            if re.search(pattern, nd):
                return out_p, value, value, text_flag
    if chart_result is None:
        return out_p, VERIFY_TEXT, "VERIFY (description: '%s')" % desc, text_flag
    return out_p, chart_result, chart_result, text_flag


# ================================ MAIN =======================================
view = doc.ActiveView
issues = []
done_ids = set()
queued_ids = set()
generic_queue = []
known_parents = {}
hosts = []
ignored = 0
n_hosts = n_seismic_pts = n_generic = n_prefixed = n_sleeves = n_left = 0


def add_issue(cat, eid, text):
    issues.append((cat, eid, text))


def queue_point(g, parent=None):
    gid = g.Id.Value
    if parent is not None:
        known_parents.setdefault(gid, []).append(parent)
    if gid not in queued_ids:
        queued_ids.add(gid)
        generic_queue.append(g)


def leave_as_is(e):
    return H.is_control_point(e) or is_exempt(e)


# ---- Collect elements in the active view ----
elements = []
for e in FilteredElementCollector(doc, view.Id) \
        .OfCategory(BuiltInCategory.OST_FabricationHangers) \
        .WhereElementIsNotElementType():
    if H.is_ignored(e):
        ignored += 1
        continue
    elements.append(e)
for e in FilteredElementCollector(doc, view.Id) \
        .OfCategory(BuiltInCategory.OST_PipeAccessory) \
        .WhereElementIsNotElementType():
    if not isinstance(e, FamilyInstance):
        continue
    if H.is_ignored(e):
        ignored += 1
        continue
    if is_family(e, HOST_FAMILY) or is_family(e, SLEEVE_FAMILY) or nested_bimrx_points(e):
        elements.append(e)
for e in FilteredElementCollector(doc, view.Id) \
        .OfCategory(BuiltInCategory.OST_GenericModel) \
        .WhereElementIsNotElementType():
    if isinstance(e, FamilyInstance) and e.SuperComponent is None and H.is_bimrx_point(e):
        elements.append(e)

if not elements:
    from pyrevit import forms, script as _script
    forms.alert("Nothing to process in the active view:\n%s" % view.Name, title="Insert Type")
    _script.exit()

class Cancelled(Exception):
    pass


class Progress(object):
    """pyRevit progress bar, one phase at a time. Raises Cancelled when the
    user clicks Cancel; the open transaction is then rolled back."""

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
            self.pb.title = u"Insert Type - %s ({value} of {max_value})" % self.label
        except Exception:
            pass
        self.pb.update_progress(self.done, self.total)
        if self.pb.cancelled:
            raise Cancelled()


from pyrevit import forms as _forms
_pb = _forms.ProgressBar(title=u"Insert Type", cancellable=True)
_pb.__enter__()                 # shown now; closed in the finally below
prog = Progress(_pb)
cancelled = False

t = Transaction(doc, "HDH Dusty - Insert Type")
t.Start()
try:
    # ---------------- PART A1: seismic hosts, sleeves, hangers ----------------
    prog.phase(u"Hangers, seismic and sleeves", len(elements))
    for e in elements:
        prog.step()
        eid = e.Id.Value
        if is_family(e, HOST_FAMILY):
            tname = type_name(e)
            value = None
            for key, val in TYPE_MAP:
                if key in tname:
                    value = val
                    break
            if value is None:
                add_issue("Seismic", eid, "Type '%s' not in the seismic map" % tname)
                continue
            try:
                res = set_text(e, HOST_PARAM, value)
                if "OK" in res:
                    n_hosts += 1
                    hosts.append((e, value, SEISMIC_TARGETS, True, "SEISMIC"))
                else:
                    add_issue("Seismic", eid, res)
            except Exception as ex:
                add_issue("Error", eid, "Seismic: %s" % ex)
        elif cat_id(e) == H.GENERIC_MODEL_ID:
            queue_point(e)
        elif cat_id(e) == H.FAB_HANGER_ID:
            try:
                pts = bimrx_points_near(e)
                if pts:
                    for p in pts:
                        queue_point(p, parent=e)
                else:
                    add_issue("No point", eid, "Fab hanger - no BIMrx_Point within %s\"" % HANGER_MATCH_TOL_IN)
            except Exception as ex:
                add_issue("Error", eid, "Fab hanger: %s" % ex)
        elif is_family(e, SLEEVE_FAMILY):
            expected = None
            try:
                dia = length_text(e, SLEEVE_DIA)
                hgt = length_text(e, SLEEVE_HEIGHT)
                if dia is None or hgt is None:
                    add_issue("Sleeve", eid, "Missing %s or %s" % (SLEEVE_DIA, SLEEVE_HEIGHT))
                else:
                    value = SLEEVE_FORMAT.format(dia=dia, height=hgt)
                    res = set_text(e, HOST_PARAM, value)
                    if "OK" in res:
                        n_sleeves += 1
                        expected = value
                    else:
                        add_issue("Sleeve", eid, res)
            except Exception as ex:
                add_issue("Error", eid, "Sleeve: %s" % ex)
            hosts.append((e, expected, SLEEVE_TARGETS, False, "SLEEVE"))
        elif isinstance(e, FamilyInstance):
            for p in nested_bimrx_points(e):
                queue_point(p, parent=e)

    if hosts:
        doc.Regenerate()     # push host values down into the nested BIMrx_Points

    # ---------------- PART A2: nested BIMrx_Points ----------------
    prog.phase(u"Seismic and sleeve points", len(hosts))
    for host, expected, targets, check_clamp, tag in hosts:
        prog.step()
        hid = host.Id.Value
        points = nested_bimrx_points(host)
        if not points:
            add_issue("No point", hid, "%s - no nested BIMrx_Point" % tag.title())
            continue
        for pt in points:
            pid = pt.Id.Value
            try:
                if leave_as_is(pt):
                    done_ids.add(pid)
                    n_left += 1
                    continue
                desc, src = get_description(pt)
                if src is None or not desc:
                    if expected is None:
                        add_issue("Description", pid, "%s point - BIMrx_Point Description is empty" % tag.title())
                        done_ids.add(pid)
                        continue
                    desc = expected
                elif expected is not None and desc != expected:
                    add_issue("Description", pid, "%s point - '%s' = '%s', expected '%s'" % (
                        tag.title(), src, desc, expected))

                hits = []
                if check_clamp:
                    _, hits = beam_clamp_check(pt, known_parents=[host])
                results = []
                for name in targets:
                    val = add_clamp_prefix(desc) if (hits and name in PREFIX_PARAMS) else desc
                    results.append(set_text(pt, name, val))
                if hits:
                    n_prefixed += 1
                for r in results:
                    if "OK" not in r:
                        add_issue("Parameter", pid, "%s point - %s" % (tag.title(), r))
                done_ids.add(pid)
                if all("OK" in r for r in results):
                    n_seismic_pts += 1
            except Exception as ex:
                add_issue("Error", pid, "%s point: %s" % (tag.title(), ex))

    # ---------------- PART B: BIMrx_Point Insert Type rules ----------------
    prog.phase(u"BIMrx_Points", len(generic_queue))
    for e in generic_queue:
        prog.step()
        eid = e.Id.Value
        if eid in done_ids:
            continue
        try:
            if leave_as_is(e):
                n_left += 1
                continue
            out_p, value, msg, text_flag = insert_type_rules(e)
            if out_p is None:
                add_issue("Parameter", eid, msg)
                continue
            _, hits = beam_clamp_check(e, known_parents=known_parents.get(eid, []))
            if hits or text_flag:
                value = add_clamp_prefix(value)
                n_prefixed += 1
            out_p.Set(value)
            for name in COPY_INSERT_TO:
                r = set_text(e, name, value)
                if "OK" not in r:
                    add_issue("Parameter", eid, r)
            if VERIFY_TEXT in value.upper():
                d, _ = get_description(e)
                add_issue("VERIFY", eid, "Insert Type VERIFY - description '%s' not in chart" % d
                          if d else "Insert Type VERIFY - BIMrx_Point Description is empty")
            n_generic += 1
        except Exception as ex:
            add_issue("Error", eid, "Insert Type: %s" % ex)
    t.Commit()
except Cancelled:
    if t.HasStarted() and not t.HasEnded():
        t.RollBack()
    cancelled = True
except Exception as ex:
    if t.HasStarted() and not t.HasEnded():
        t.RollBack()
    _pb.__exit__(None, None, None)
    from pyrevit import forms
    forms.alert("Nothing was changed.\n\n%s" % ex, title="Insert Type - error")
    raise
finally:
    try:
        _pb.__exit__(None, None, None)
    except Exception:
        pass

if cancelled:
    from pyrevit import forms, script as _script
    forms.alert("Cancelled. Nothing was changed.", title="Insert Type")
    _script.exit()

# ---------------- Report ----------------
point_ids = set(done_ids) | set(queued_ids)
n_sel = 0
try:
    n_sel = H.select_ids(uidoc, point_ids)
except Exception:
    pass

issues = H.sort_issues(issues)
print("View: %s  |  Elements: %d" % (view.Name, len(elements)))
print("Seismic hosts: %d  |  Seismic/Sleeve points written: %d  |  Sleeves: %d"
      % (n_hosts, n_seismic_pts, n_sleeves))
print("Other BIMrx_Points processed: %d  |  BEAM CLAMP prefixed: %d" % (n_generic, n_prefixed))
print("Left as is (control / NOT IN USE / exempt): %d  |  Ignored (%s): %d"
      % (n_left, ", ".join(H.IGNORE_FAMILY_KEYWORDS), ignored))
print("BIMrx_Points left selected: %d  |  Issues: %d" % (n_sel, len(issues)))

if SHOW_ISSUES_WINDOW and issues:
    H.show_issues_window(uidoc, issues, point_ids,
                         "Insert Type", "HDH_DUSTY_INSERT_ISSUES_FORM")
