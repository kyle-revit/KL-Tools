# -*- coding: utf-8 -*-
"""
HDH Dusty - CP Hanger Desc  (run this FIRST, then Insert Type)

Runs on every MEP Fabrication Hanger visible in the ACTIVE view.

STEP 1 - CP_Hanger Description on the hanger (NaviateDBS_Family, any case):
    1. "#2 cable" and NOT "trapeze":
         G:<BIMrx_Hanger Size>:<NaviateDBS_ServiceAbbreviation>:<NaviateDBS_BottomOfPartElevation>
    2. "#2 cable" AND "trapeze":
         GTPZ:<NaviateDBS_BottomOfPartElevation>
    3. no "#2 cable":
         <Assembly Name>:<Item Number>:<NaviateDBS_BottomOfPartElevation>
    Any needed value missing/blank -> "Verify " in front.
    PICK POINT: if the hanger's Comments says PICK POINT, the hanger and its
    point(s) get PICK POINT (never Verify).

STEP 2 - Copy that text to CP_Hanger Description on the standalone BIMrx_Point
    at the top of each rod (within POINT_TOL_IN, 3D).
    Standard hanger = 1 point, trapeze = 2 points.
    Control / NOT IN USE points and nested points are never written.

Afterwards the matched BIMrx_Points are left selected and the issues window
opens (if there are issues).
"""
__title__ = "CP Hanger\nDesc"
__doc__ = ("Writes CP_Hanger Description on MEP Fabrication Hangers in the active view "
           "and copies it to the BIMrx_Point at each rod top. Run before Insert Type.")
__persistentengine__ = True     # keeps the modeless issues window working

from Autodesk.Revit.DB import (
    FilteredElementCollector, BuiltInCategory, FamilyInstance, LocationPoint,
    StorageType, Transaction, XYZ
)
import hdh_dusty as H

doc = __revit__.ActiveUIDocument.Document
uidoc = __revit__.ActiveUIDocument

# =============================== SETTINGS ====================================
TARGET_PARAM   = "CP_Hanger Description"     # on the hanger
POINT_PARAM    = "CP_Hanger Description"     # on the BIMrx_Point
P_FAMILY       = "NaviateDBS_Family"
P_HANGER_SIZE  = "BIMrx_Hanger Size"
P_SERVICE_ABBR = "NaviateDBS_ServiceAbbreviation"
P_BOTTOM_ELEV  = "NaviateDBS_BottomOfPartElevation"
P_ASSEMBLY     = "Assembly Name"
P_ITEM_NUMBER  = "Item Number"
KEY_CABLE      = "#2 cable"      # compared in lower case
KEY_TRAPEZE    = "trapeze"       # compared in lower case
SEP            = ":"
VERIFY         = "Verify "
POINT_TOL_IN   = 1.0             # rod top -> point max distance
PICK_POINT_KEY  = "PICK POINT"   # in hanger Comments (any case)
PICK_POINT_TEXT = "PICK POINT"
SHOW_ISSUES_WINDOW = True
# =============================================================================

POINT_TOL_FT = POINT_TOL_IN / 12.0


def param_text(el, name):
    """Parameter value as display text, or None if missing/blank."""
    p = el.LookupParameter(name)
    if p is None or not p.HasValue:
        return None
    if p.StorageType == StorageType.String:
        v = p.AsString()
    else:
        v = p.AsValueString()   # lengths formatted per Project Units
    if v is None:
        return None
    v = v.strip()
    return v if v else None


def build_text(el):
    """Return (text, needs_verify, rule, is_trapeze)."""
    family = param_text(el, P_FAMILY)
    elev = param_text(el, P_BOTTOM_ELEV)
    fam_lower = (family or "").lower()
    is_trapeze = KEY_TRAPEZE in fam_lower

    if KEY_CABLE in fam_lower and not is_trapeze:
        rule = 1
        size = param_text(el, P_HANGER_SIZE)
        abbr = param_text(el, P_SERVICE_ABBR)
        parts = ["G", size, abbr, elev]
        missing = size is None or abbr is None or elev is None
    elif KEY_CABLE in fam_lower and is_trapeze:
        rule = 2
        parts = ["GTPZ", elev]
        missing = elev is None
    else:
        rule = 3
        asm = param_text(el, P_ASSEMBLY)
        item = param_text(el, P_ITEM_NUMBER)
        parts = [asm, item, elev]
        missing = asm is None or item is None or elev is None or family is None

    text = SEP.join([p if p is not None else "" for p in parts])
    if missing:
        text = VERIFY + text
    return text, missing, rule, is_trapeze


def rod_positions(el):
    """XYZ of the top of each rod. Falls back to top-centre of the bounding box."""
    pts = []
    try:
        info = el.GetRodInfo()
        if info is not None:
            for i in range(info.RodCount):
                try:
                    pts.append(info.GetRodEndPosition(i))
                except Exception:
                    pass
    except Exception:
        pass
    if not pts:
        bb = el.get_BoundingBox(None)
        if bb is not None:
            pts.append(XYZ((bb.Min.X + bb.Max.X) * 0.5,
                           (bb.Min.Y + bb.Max.Y) * 0.5,
                           bb.Max.Z))
    return pts


def cell_key(x, y):
    return (int(x // POINT_TOL_FT), int(y // POINT_TOL_FT))


def collect_point_grid():
    """Standalone BIMrx_Points (whole model) keyed by plan cell."""
    grid = {}
    col = (FilteredElementCollector(doc)
           .OfCategory(BuiltInCategory.OST_GenericModel)
           .OfClass(FamilyInstance))
    for fi in col:
        if not H.is_bimrx_point(fi):
            continue
        if fi.SuperComponent is not None:
            continue        # nested in a seismic hanger / sleeve - Insert Type button
        if H.is_control_point(fi):
            continue        # control / NOT IN USE points are never written
        loc = fi.Location
        if not isinstance(loc, LocationPoint):
            continue
        p = loc.Point
        grid.setdefault(cell_key(p.X, p.Y), []).append((fi, p))
    return grid


def nearest_point(grid, rod_xyz, used_here):
    cx, cy = cell_key(rod_xyz.X, rod_xyz.Y)
    best, best_d = None, None
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for fi, p in grid.get((cx + dx, cy + dy), []):
                if fi.Id.Value in used_here:
                    continue
                d = p.DistanceTo(rod_xyz)
                if d <= POINT_TOL_FT and (best_d is None or d < best_d):
                    best, best_d = fi, d
    return best


# ================================ MAIN =======================================
view = doc.ActiveView
issues = []
log = []
point_ids = set()
ignored = 0
n_hangers = written = unchanged = points_written = n_verify = n_pick = 0
counts = {1: 0, 2: 0, 3: 0}


def add_issue(cat, eid, text):
    issues.append((cat, eid, text))


hangers = []
for e in FilteredElementCollector(doc, view.Id) \
        .OfCategory(BuiltInCategory.OST_FabricationHangers) \
        .WhereElementIsNotElementType():
    if not H.is_fab_hanger(e):
        continue
    if H.is_ignored(e):
        ignored += 1
        continue
    hangers.append(e)

if not hangers:
    from pyrevit import forms
    forms.alert("No MEP Fabrication Hangers found in the active view:\n%s" % view.Name,
                title="CP Hanger Desc")
    from pyrevit import script as _script
    _script.exit()

t = Transaction(doc, "HDH Dusty - CP Hanger Desc")
t.Start()
try:
    grid = collect_point_grid()
    point_owner = {}
    for el in hangers:
        eid = el.Id.Value
        n_hangers += 1
        try:
            target = el.LookupParameter(TARGET_PARAM)
            if target is None or target.IsReadOnly or target.StorageType != StorageType.String:
                add_issue("Parameter", eid, "Fab hanger - '%s' missing, read-only, or not text" % TARGET_PARAM)
                continue

            is_pick = PICK_POINT_KEY.upper() in H.norm(H.get_param_text(el, "Comments"))
            text, needs_verify, rule, is_trapeze = build_text(el)
            if is_pick:
                text, needs_verify = PICK_POINT_TEXT, False
                n_pick += 1
            else:
                counts[rule] += 1
            if needs_verify:
                n_verify += 1
                add_issue("CP Verify", eid, "CP_Hanger Description: %s" % text)

            if (target.AsString() or "") == text:
                unchanged += 1
            else:
                target.Set(text)
                written += 1

            # Points at the rod tops
            expected = 2 if is_trapeze else 1
            used_here = set()
            found = []
            for rod in rod_positions(el):
                pt = nearest_point(grid, rod, used_here)
                if pt is None:
                    continue
                pid = pt.Id.Value
                used_here.add(pid)
                found.append(pt)
                if pid in point_owner and point_owner[pid] != eid:
                    add_issue("Point match", pid, "Point matched to hangers %s and %s" % (
                        point_owner[pid], eid))
                point_owner[pid] = eid

            for pt in found:
                pp = pt.LookupParameter(POINT_PARAM)
                if pp is None or pp.IsReadOnly or pp.StorageType != StorageType.String:
                    add_issue("Parameter", pt.Id.Value, "No editable '%s'" % POINT_PARAM)
                    continue
                if (pp.AsString() or "") != text:
                    pp.Set(text)
                    points_written += 1
                point_ids.add(pt.Id.Value)

            if len(found) != expected:
                add_issue("Point count", eid, "Expected %d BIMrx_Point(s) at rod top, found %d" % (
                    expected, len(found)))
        except Exception as ex:
            add_issue("Error", eid, "CP_Hanger: %s" % ex)
    t.Commit()
except Exception as ex:
    if t.HasStarted() and not t.HasEnded():
        t.RollBack()
    from pyrevit import forms
    forms.alert("Nothing was changed.\n\n%s" % ex, title="CP Hanger Desc - error")
    raise

# ---------------- Report ----------------
n_sel = 0
try:
    n_sel = H.select_ids(uidoc, point_ids)
except Exception:
    pass

issues = H.sort_issues(issues)
print("View: %s" % view.Name)
print("Fab hangers: %d  |  Rule 1: %d  Rule 2 (trapeze): %d  Rule 3: %d  PICK POINT: %d"
      % (n_hangers, counts[1], counts[2], counts[3], n_pick))
print("Hangers written: %d  |  already correct: %d  |  Verify: %d"
      % (written, unchanged, n_verify))
print("Points written: %d  |  points left selected: %d" % (points_written, n_sel))
print("Ignored (%s): %d  |  Issues: %d"
      % (", ".join(H.IGNORE_FAMILY_KEYWORDS), ignored, len(issues)))

if SHOW_ISSUES_WINDOW and issues:
    H.show_issues_window(uidoc, issues, point_ids,
                         "CP Hanger Desc", "HDH_DUSTY_CP_ISSUES_FORM")
