# -*- coding: utf-8 -*-
"""Check Hanger Spacing - checks MEP Fabrication Hanger spacing on selected
fabrication pipe against the plumbing code table in hanger_spacing_rules.csv.

For each straight run of selected pipe (couplings and straight-through tees
don't break a run; elbows and elevation changes do):
  - gaps between consecutive hangers <= max spacing for the material + size
  - run ends: hanger-to-hanger distance across an elbow/fitting to the next
    selected run <= max spacing; an end with no selected run beyond it needs
    its last hanger within max spacing of the end
  - runs with no hangers at all are flagged if longer than the max spacing
  - cast iron (rows with EndMax_in): a hanger within 18" of each joint;
    pieces over 4' need EACH joint supported, shorter pieces every other joint
Only MEP Fabrication Hangers count (fabrication trapezes included): hosted on
the run, or with the pipe sitting in/on them, so a trapeze carrying several
pipes counts for each pipe. Between two trapezes that carry several pipes the
SMALLEST pipe on both sets the max spacing.

Afterwards hangers with issues are colored red and pipe missing a hanger
orange in the active view, and a list opens where you can select / zoom to
each issue. Shift+Click: edit rules, reset rules, clear the colors.
"""
__title__ = "Check Hanger\nSpacing"
__doc__ = ("Check MEP Fabrication Hanger spacing on selected fabrication pipe against the "
           "plumbing code table (max spacing by material and size; cast iron joints). Issues "
           "are colored in the view and listed so you can zoom to each one.\n\n"
           "Shift+Click: edit spacing rules / clear issue colors.")
__persistentengine__ = True      # keeps the modeless issues window working

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from Autodesk.Revit.DB import (
    BuiltInCategory, ConnectorType, ElementId, FabricationConfiguration, FabricationPart,
    FilteredElementCollector, MEPSystem, XYZ,
)
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType

from pyrevit import forms, revit

import kl_settings
import hdh_dusty as H
import spacing_rules as S
import spacing_colors as C

doc = revit.doc
uidoc = revit.uidoc
view = doc.ActiveView if doc else None

RULES_NAME = "hanger_spacing_rules.csv"
RULES_SEED = os.path.join(HERE, RULES_NAME)
FORM_KEY = "KL_HANGER_SPACING_ISSUES_FORM"

COLLINEAR = math.cos(math.radians(1.0))
HORIZONTAL_MAX_DZ = 0.05          # ~3 deg: sloped drain pipe still counts as horizontal
HANGER_TOL = 2.0 / 12.0           # hanger box must reach within 2" of the pipe centreline
SEAT_MAX = 6.0 / 12.0             # pipe bottom must sit within 6" of the hanger's bottom
                                  # (in a clevis - not a pipe the rod passes)
TRAPEZE_SEAT_MAX = 12.0 / 12.0    # trapezes: pipe bottom within 12" above the strut bottom
                                  # (insulation, saddles and shields raise the pipe)
TRAPEZE_TOL = 3.0 / 12.0          # trapezes: plan / below-strut tolerance
NEAR_MISS_FT = 1.0                # trapezes this close in height that don't count are reported
NEIGHBOR_DEPTH = 4                # fittings walked through to find the next run

PIPEWORK = ElementId(BuiltInCategory.OST_FabricationPipework)
HANGERS = ElementId(BuiltInCategory.OST_FabricationHangers)


# ======================================================================
# element helpers
# ======================================================================
def key(el):
    return el.Id.Value


def cat_is(el, cid):
    try:
        return el.Category is not None and el.Category.Id == cid
    except Exception:
        return False


def is_pipe_straight(el):
    try:
        return (isinstance(el, FabricationPart) and cat_is(el, PIPEWORK)
                and not el.IsAHanger() and el.IsAStraight())
    except Exception:
        return False


def is_fab_hanger(el):
    """MEP Fabrication Hanger, trapezes included. Some fabrication trapezes
    answer IsAHanger() = False, so the category decides as well."""
    if not isinstance(el, FabricationPart):
        return False
    try:
        if el.IsAHanger():
            return True
    except Exception:
        pass
    return cat_is(el, HANGERS)


def is_trapeze(el):
    """A fabrication hanger whose name says trapeze, e.g.
    'Trapeze - Galv 1.625 Strut - #2 Cable'."""
    try:
        return any("trapeze" in (t or u"").lower() for t in H.name_texts(el))
    except Exception:
        return False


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


def collinear(d1, d2):
    return abs(d1.DotProduct(d2)) >= COLLINEAR


def conn_along(c, d):
    try:
        return collinear(c.CoordinateSystem.BasisZ, d)
    except Exception:
        return False


def is_pass_through(el, d):
    """Coupling / reducer (2 ends in line) or a tee/wye whose main run is in line."""
    if not isinstance(el, FabricationPart) or is_fab_hanger(el):
        return False
    try:
        if el.IsAStraight():
            return False
    except Exception:
        return False
    ends = connectors(el)
    if len(ends) < 2:
        return False
    along = [c for c in ends if conn_along(c, d)]
    return len(along) >= 2 if len(ends) >= 3 else len(along) == 2


def material_name(part):
    try:
        cfg = FabricationConfiguration.GetFabricationConfiguration(part.Document)
        name = cfg.GetMaterialName(part.Material)
        if name:
            return name
    except Exception:
        pass
    return u""


def nominal_in(part):
    try:
        v = S.parse_size(part.Size)
        if v:
            return v
    except Exception:
        pass
    ends = connectors(part)
    try:
        return ends[0].Radius * 2 * 12 if ends else None
    except Exception:
        return None


# ======================================================================
# runs
# ======================================================================
class Run(object):
    def __init__(self, straights):
        self.straights = straights
        self.ids = set(key(s) for s in straights)
        a0, b0, d = axis(straights[0])
        ends = []
        for s in straights:
            a, b, _ = axis(s)
            ends += [a, b]
        st = sorted(ends, key=lambda p: p.Subtract(a0).DotProduct(d))
        self.p0, self.p1 = st[0], st[-1]
        self.length = self.p0.DistanceTo(self.p1)
        self.d = self.p1.Subtract(self.p0).Normalize() if self.length > 1e-9 else d
        self.main = max(straights, key=lambda s: axis(s)[0].DistanceTo(axis(s)[1]))
        self.material = material_name(self.main)
        self.size = nominal_in(self.main)
        self.pieces = []
        for s in straights:
            a, b, _ = axis(s)
            self.pieces.append((self.station(a), self.station(b), key(s)))
        self.hangers = []          # sorted [(station, hanger id)]
        self.neighbors = {0: [], 1: []}
        self.rule = None           # this pipe's own row (joints, material)
        try:
            self.radius = max(c.Radius for c in connectors(self.main))
        except Exception:
            self.radius = 0.0
        self.label = u"Pipe %s" % self.main.Id.Value

    @property
    def horizontal(self):
        return abs(self.d.Z) <= HORIZONTAL_MAX_DZ

    def station(self, p):
        return p.Subtract(self.p0).DotProduct(self.d)

    def point(self, s):
        return self.p0.Add(self.d.Multiply(s))

    def end_point(self, i):
        return self.p0 if i == 0 else self.p1

    def piece_at(self, station):
        best, bd = None, None
        for s0, s1, pid in self.pieces:
            a, b = min(s0, s1), max(s0, s1)
            dist = 0.0 if a <= station <= b else min(abs(station - a), abs(station - b))
            if bd is None or dist < bd:
                best, bd = pid, dist
        return best


def walk_run(start, allowed):
    _, _, d = axis(start)
    run, seen, stack = [start], set([key(start)]), [start]
    while stack:
        cur = stack.pop()
        fitting = not is_pipe_straight(cur)
        for c in connectors(cur):
            if fitting and not conn_along(c, d):
                continue                       # branch outlet of a tee
            for o in linked(c):
                k = key(o)
                if k in seen:
                    continue
                if is_pipe_straight(o):
                    ax = axis(o)
                    if k in allowed and ax and collinear(ax[2], d):
                        seen.add(k)
                        run.append(o)
                        stack.append(o)
                elif is_pass_through(o, d):
                    seen.add(k)
                    stack.append(o)
    return run


def build_runs(straights):
    allowed = set(key(s) for s in straights)
    runs, owner = [], {}
    for s in straights:
        if key(s) in owner or axis(s) is None:
            continue
        r = Run(walk_run(s, allowed))
        for k in r.ids:
            owner[k] = r
        runs.append(r)
    return runs, owner


def link_neighbors(runs, owner):
    """For each run end, the other selected runs reached through the end fitting."""
    for r in runs:
        for idx in (0, 1):
            ep = r.end_point(idx)
            best, end_conn = None, None
            for s in r.straights:
                for c in connectors(s):
                    dd = c.Origin.DistanceTo(ep)
                    if best is None or dd < best:
                        best, end_conn = dd, c
            if end_conn is None:
                continue
            found, seen = [], set(r.ids)
            stack = [(o, 0) for o in linked(end_conn)]
            while stack:
                o, depth = stack.pop()
                k = key(o)
                if k in seen or depth > NEIGHBOR_DEPTH:
                    continue
                seen.add(k)
                if is_pipe_straight(o):
                    other = owner.get(k)
                    if other is not None and other is not r:
                        oi = 0 if other.p0.DistanceTo(ep) <= other.p1.DistanceTo(ep) else 1
                        found.append((other, oi))
                    continue
                if isinstance(o, FabricationPart) and not is_fab_hanger(o):
                    for c in connectors(o):
                        for o2 in linked(c):
                            stack.append((o2, depth + 1))
            r.neighbors[idx] = found


# ======================================================================
# hangers
# ======================================================================
def all_hangers():
    """[(hanger, bounding box, host id or None, is trapeze)]"""
    out = []
    for h in FilteredElementCollector(doc).OfCategory(
            BuiltInCategory.OST_FabricationHangers).WhereElementIsNotElementType():
        if not is_fab_hanger(h):
            continue
        bb = h.get_BoundingBox(None)
        if bb is None:
            continue
        host = None
        try:
            host = h.GetHostedInfo().HostId.Value
        except Exception:
            pass
        out.append((h, bb, host, is_trapeze(h)))
    return out


def attach_hangers(runs, owner, hangers):
    """Put each hanger on the runs it supports: hosted on the run, or the pipe
    sits in it (clevis) / on it (trapeze strut). Returns near misses - hangers
    right by a pipe that didn't count - as [(hanger id, run, reason)]."""
    pad = max(HANGER_TOL, TRAPEZE_TOL) + 0.5
    boxes = [(r, min(r.p0.X, r.p1.X) - pad, min(r.p0.Y, r.p1.Y) - pad,
              max(r.p0.X, r.p1.X) + pad, max(r.p0.Y, r.p1.Y) + pad) for r in runs]
    misses = []
    for h, bb, host, trap in hangers:
        c = bb.Min.Add(bb.Max).Multiply(0.5)
        hosted = owner.get(host) if host is not None else None
        tol = TRAPEZE_TOL if trap else HANGER_TOL
        seat = TRAPEZE_SEAT_MAX if trap else SEAT_MAX
        for r, x0, y0, x1, y1 in boxes:
            if bb.Max.X < x0 or bb.Min.X > x1 or bb.Max.Y < y0 or bb.Min.Y > y1:
                continue
            st = r.station(c)
            if st < -tol or st > r.length + tol:
                continue
            stc = max(0.0, min(r.length, st))
            if r is hosted:
                r.hangers.append((stc, h.Id.Value))
                continue
            q = r.point(stc)
            in_plan = (bb.Min.X - tol <= q.X <= bb.Max.X + tol and
                       bb.Min.Y - tol <= q.Y <= bb.Max.Y + tol)
            bottom = q.Z - r.radius
            rise = bottom - bb.Min.Z           # pipe bottom above the hanger's bottom
            if in_plan and -tol <= rise <= seat:
                r.hangers.append((stc, h.Id.Value))
                continue
            # a trapeze right over/under the pipe that just misses the height test
            # (e.g. a thick saddle) is reported so it can be checked by eye; pipes
            # on other tiers of a rack are well outside this band and stay quiet
            if trap and in_plan and (seat < rise <= seat + NEAR_MISS_FT or
                                     -tol - NEAR_MISS_FT <= rise < -tol):
                where = (u"%s above" % S.fmt_ft(rise)) if rise > 0 else \
                    (u"%s below" % S.fmt_ft(-rise))
                misses.append((h.Id.Value, r, u"pipe bottom is %s the trapeze bottom "
                               u"(counted up to %s above)" % (where, S.fmt_ft(seat))))
    for r in runs:
        seen, uniq = set(), []
        for s_, i in sorted(r.hangers):
            if i not in seen:
                seen.add(i)
                uniq.append((s_, i))
        r.hangers = uniq
    counted = dict((id(r), set(i for _, i in r.hangers)) for r in runs)
    return [(hid, r, why) for hid, r, why in misses if hid not in counted[id(r)]]


def trapeze_map(runs):
    """{hanger id: [runs it supports]}. A fabrication trapeze carrying several
    pipes appears under each of them."""
    out = {}
    for r in runs:
        for _, hid in r.hangers:
            out.setdefault(hid, []).append(r)
    return out


def span_rule(r, ia, ib, carried):
    """Max spacing for the span between hangers ia and ib on run r.
    When both are trapezes that also carry other pipes, the SMALLEST pipe on
    both sets the spacing - but a pipe's own code limit is never exceeded
    (e.g. 4" cast iron sharing trapezes with 2" steel stays at 10', not 12').
    Returns (spacing, run whose limit was used if it isn't r, else None)."""
    own = r.rule["spacing"]
    both = [o for o in carried.get(ia, [r]) if o in carried.get(ib, [r])]
    if r not in both:
        both.append(r)
    gov = min(both, key=lambda m: (m.size if m.size is not None else 999, m.rule["spacing"]))
    if gov is not r and gov.rule["spacing"] < own - 1e-6:
        return gov.rule["spacing"], gov
    return own, None


# ======================================================================
# selection
# ======================================================================
class PickFilter(ISelectionFilter):
    def AllowElement(self, el):
        return isinstance(el, FabricationPart) or _is_insulation(el)

    def AllowReference(self, ref, pt):
        return False


def _is_insulation(el):
    try:
        return el.Category is not None and "Insulation" in el.Category.Name \
            and hasattr(el, "HostElementId")
    except Exception:
        return False


def straights_from(elements):
    out, seen = [], set()

    def add(p):
        if p is not None and is_pipe_straight(p) and key(p) not in seen:
            seen.add(key(p))
            out.append(p)

    for el in elements:
        if el is None:
            continue
        if is_pipe_straight(el):
            add(el)
        elif is_fab_hanger(el):
            try:
                add(doc.GetElement(el.GetHostedInfo().HostId))
            except Exception:
                pass
        elif _is_insulation(el):
            try:
                add(doc.GetElement(el.HostElementId))
            except Exception:
                pass
    return out


def get_selection():
    pre = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    pipes = straights_from(pre)
    if pipes:
        return pipes
    try:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, PickFilter(),
            "Select fabrication pipe to check (click or drag a window; hangers, fittings "
            "and insulation are fine too), then click Finish.")
    except OperationCanceledException:
        return None
    return straights_from([doc.GetElement(r) for r in refs])


# ======================================================================
# checks
# ======================================================================
CAT_ORDER = ["Spacing", "Across fitting", "Run end", "Joint", "No hangers"]


def check(runs):
    carried = trapeze_map(runs)
    issues = []            # (category, element id, text)
    red, orange = set(), set()
    ends_done = set()
    gaps_done = set()

    def add(cat, eid, text):
        issues.append((cat, eid, text))

    for r in runs:
        rule = r.rule
        sp = rule["spacing"]
        lbl = u"%s (%s %s)" % (r.label, r.material or u"?", fmt_size(r.size))

        if not r.hangers:
            if r.length > sp + 1e-6 or rule["end_max"] is not None:
                add("No hangers", r.main.Id.Value,
                    u"%s: no hangers on %s of pipe (max %s)" % (
                        lbl, S.fmt_ft(r.length), S.fmt_ft(sp)))
                orange.update(pid for _, _, pid in r.pieces)
            continue

        for (sa, ia), (sb, ib) in zip(r.hangers, r.hangers[1:]):
            gap = sb - sa
            span_sp, gov = span_rule(r, ia, ib, carried)
            if gap <= span_sp + 1e-6 or (ia, ib) in gaps_done:
                continue                   # ok, or the same two trapezes already reported
            gaps_done.add((ia, ib))
            why = u""
            if gov is not None:
                why = u" - trapezes also carry %s %s, the smallest pipe sets the spacing" % (
                    gov.material or u"?", fmt_size(gov.size))
            add("Spacing", ib, u"%s: %s between hangers %s and %s (max %s%s)" % (
                lbl, S.fmt_ft(gap), ia, ib, S.fmt_ft(span_sp), why))
            red.update([ia, ib])

        g0, g1 = S.end_gaps(r.length, r.hangers)
        for idx, gap, hid in ((0, g0, r.hangers[0][1]), (1, g1, r.hangers[-1][1])):
            nbs = [(o, oi) for o, oi in r.neighbors[idx] if o.rule is not None and o.hangers]
            if not nbs:
                if gap > sp + 1e-6:
                    add("Run end", hid, u"%s: %s from the pipe end to hanger %s (max %s)" % (
                        lbl, S.fmt_ft(gap), hid, S.fmt_ft(sp)))
                    red.add(hid)
                continue
            for o, oi in nbs:
                pair = frozenset([(id(r), idx), (id(o), oi)])
                if pair in ends_done:
                    continue
                ends_done.add(pair)
                og = S.end_gaps(o.length, o.hangers)[oi]
                ohid = o.hangers[0][1] if oi == 0 else o.hangers[-1][1]
                link = r.end_point(idx).DistanceTo(o.end_point(oi))
                total = S.cross_gap(gap, og, link)
                if (hid, ohid) in gaps_done or (ohid, hid) in gaps_done:
                    continue
                mx = min(sp, o.rule["spacing"])
                if total > mx + 1e-6:
                    add("Across fitting", hid, u"%s: about %s from hanger %s to hanger %s "
                        u"across the fitting to %s (max %s)" % (
                            lbl, S.fmt_ft(total), hid, ohid, o.label, S.fmt_ft(mx)))
                    red.update([hid, ohid])
                    gaps_done.add((hid, ohid))

        if rule["end_max"] is not None:
            joints = S.joints_from_pieces(r.pieces)
            for j, why, near, pid in S.joint_issues(joints, r.hangers, rule["end_max"],
                                                    rule["each_joint_over"]):
                other = [p for p in sorted(set(j["pieces"])) if p != pid]
                if why == "every_other":
                    where = u"Joint between pipes %s" % u" and ".join(
                        str(p) for p in sorted(set(j["pieces"])))
                    need = u"short pieces need every other joint supported"
                    dist = (u"nearest hanger %s away" % S.fmt_ft(near)) if near is not None \
                        else u"no hanger on the run"
                else:
                    where = u"End of pipe %s %s" % (
                        pid, (u"at the joint with pipe %s" % other[0]) if other
                        else u"(at a fitting or open end)")
                    need = (u"pipe over %s needs a hanger within %s of each end"
                            % (S.fmt_ft(rule["each_joint_over"]), S.fmt_ft(rule["end_max"]))
                            if rule["each_joint_over"] is not None
                            else u"each pipe end needs a hanger")
                    dist = (u"nearest hanger on this pipe %s from the end" % S.fmt_ft(near)) \
                        if near is not None else u"no hanger on this pipe"
                add("Joint", pid, u"%s (%s %s): %s - %s" % (
                    where, r.material or u"", fmt_size(r.size), dist, need))
                orange.add(pid)

    issues.sort(key=lambda it: (CAT_ORDER.index(it[0]) if it[0] in CAT_ORDER else 99))
    return issues, red, orange


def fmt_size(v):
    """1.5 -> 1 1/2"   0.75 -> 3/4"   4 -> 4"  (nearest 1/8")."""
    if v is None:
        return u'?"'
    eighths = int(round(v * 8))
    whole, num = divmod(eighths, 8)
    den = 8
    while num and num % 2 == 0:
        num //= 2
        den //= 2
    if not num:
        return u'%d"' % whole
    return (u'%d %d/%d"' % (whole, num, den)) if whole else (u'%d/%d"' % (num, den))


# ======================================================================
def main():
    if doc is None or doc.IsFamilyDocument:
        forms.alert("Open a project view first.", exitscript=True)
    rules_path = kl_settings.user_file(RULES_NAME, RULES_SEED)
    try:
        rules = S.load_rules(rules_path)
    except Exception as ex:
        forms.alert(u"Could not read the spacing rules:\n%s\n\n%s\n\nShift+Click this button to "
                    u"edit or reset them." % (rules_path, ex), exitscript=True)

    straights = get_selection()
    if straights is None:
        return
    if not straights:
        forms.alert("No MEP Fabrication pipework in the selection.", exitscript=True)

    runs, owner = build_runs(straights)
    vertical = [r for r in runs if not r.horizontal]
    runs = [r for r in runs if r.horizontal]
    not_checked = []
    for r in runs:
        r.rule = S.match_rule(rules, r.material, r.size)
        if r.rule is None:
            not_checked.append(r)
    checked = [r for r in runs if r.rule is not None]
    link_neighbors(checked, dict((k, r) for r in checked for k in r.ids))
    misses = attach_hangers(checked, owner, all_hangers())

    issues, red, orange = check(checked)

    with revit.Transaction("Check Hanger Spacing - colors", doc=doc):
        C.clear(doc, view)
        n_col = C.apply(doc, view, red, orange) if issues else 0

    n_h = sum(len(r.hangers) for r in checked)
    summary = (u"Checked %d run(s), %d hanger(s): %d issue(s)."
               % (len(checked), n_h, len(issues)))
    if issues:
        summary += u" %d element(s) colored in this view (hangers red, pipe orange)." % n_col
    extra = []
    if not_checked:
        mats = sorted(set(u"%s %s" % (r.material or u"?", fmt_size(r.size)) for r in not_checked))
        extra.append(u"%d run(s) not in the spacing table, not checked: %s"
                     % (len(not_checked), u", ".join(mats[:8]) + (u" ..." if len(mats) > 8 else u"")))
    if vertical:
        extra.append(u"%d vertical run(s) skipped (only horizontal spacing is checked)."
                     % len(vertical))

    if not issues and not misses:
        forms.alert(summary + (u"\n\n" + u"\n".join(extra) if extra else u""),
                    title="Check Hanger Spacing")
        return
    for hid, r, why in misses:
        issues.append(("Not counted", hid, u"Hanger %s by %s was not counted as supporting it: %s"
                       % (hid, r.label, why)))
    for line in extra:
        issues.append(("Not checked", None, line))
    all_ids = sorted(set(i for r in checked for _, i in r.hangers))
    H.show_issues_window(uidoc, issues, all_ids, u"Check Hanger Spacing - " + summary,
                         FORM_KEY, all_label="Select all checked hangers")


main()
