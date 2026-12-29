# -*- coding: utf-8 -*-
"""Auto Tag - places tags in the active plan view, by category or on the
selected elements, keeping tags and leaders clear of each other, of existing
tags and of other annotation (text, dimensions, generic annotations, room tags).

Which tag: a family/type rule from the settings first, else the category's tag.
Elements that already have that tag type in the view are skipped.
Leader: None, When needed (only if no clear spot right at the element), Always;
leaders are never longer than the max length (paper inches).
Tags that can't get a clear spot are placed at the least-crowded spot and listed
at the end, where each can be selected and zoomed to. Cancel undoes everything.
Shift+Click: settings (tag per category, tag per family / type, defaults).
"""
__title__ = "Auto\nTag"
__doc__ = ("Place tags in the active plan view by category or on selected elements, keeping "
           "tags and leaders clear of each other and of existing annotation. Optional leaders "
           "with a max length. Problem spots are listed at the end to select and zoom.\n\n"
           "Shift+Click: tag per category, tag per family/type, defaults.")
__persistentengine__ = True      # keeps the modeless issues window working

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clr
for _asm in ("PresentationCore", "PresentationFramework", "WindowsBase"):
    try:
        clr.AddReference(_asm)
    except Exception:
        pass
import System
from System.Windows import Visibility
from System.Windows.Controls import CheckBox

from Autodesk.Revit.DB import (
    AnnotationSymbol, CategoryType, Dimension, ElementId, FabricationPart,
    FilteredElementCollector, IndependentTag, LeaderEndCondition, LocationCurve,
    Line, LocationPoint, Reference, RevitLinkInstance, SpatialElementTag, TagOrientation,
    TextNote, ViewPlan, Wall, XYZ,
)

from pyrevit import forms, revit, script

import hdh_dusty as H
import autotag_layout as L
import autotag_revit as A

doc = revit.doc
uidoc = revit.uidoc
view = doc.ActiveView if doc else None
FORM_KEY = "KL_AUTO_TAG_ISSUES_FORM"
OBSTACLE_CLASSES = (IndependentTag, TextNote, Dimension, AnnotationSymbol, SpatialElementTag)
# model categories tags may sit on (big hosts / non-physical things)
MODEL_SKIP = set([
    "OST_Floors", "OST_Ceilings", "OST_Roofs", "OST_Rooms", "OST_MEPSpaces", "OST_Areas",
    "OST_Levels", "OST_Grids", "OST_RvtLinks", "OST_Topography", "OST_Toposolid", "OST_Mass",
    "OST_Site", "OST_Lines", "OST_CLines", "OST_Cameras", "OST_SectionBox", "OST_HVAC_Zones",
    "OST_Parts", "OST_IOSModelGroups", "OST_VolumeOfInterest", "OST_PointClouds",
    "OST_RasterImages", "OST_ImportObjectStyles", "OST_ReferencePoints", "OST_PipeSegments",
])
MODEL_MAX_PAPER_IN = 8.0      # boxes bigger than this on paper are treated as hosts and ignored


# ======================================================================
# view coordinates
# ======================================================================
class ViewXY(object):
    """Model point <-> 2D (right, up) in the view plane, in feet."""

    def __init__(self, v):
        self.o = v.Origin
        self.r = v.RightDirection
        self.u = v.UpDirection
        self.n = v.ViewDirection

    def to2d(self, p):
        d = p.Subtract(self.o)
        return (d.DotProduct(self.r), d.DotProduct(self.u))

    def to3d(self, xy, like):
        """2D point back to the model, keeping the depth of `like`."""
        depth = like.Subtract(self.o).DotProduct(self.n)
        return self.o.Add(self.r.Multiply(xy[0])).Add(self.u.Multiply(xy[1])).Add(
            self.n.Multiply(depth))

    def rect(self, bb):
        """2D box around a model bounding box (all 8 corners projected)."""
        if bb is None:
            return None
        xs, ys = [], []
        for x in (bb.Min.X, bb.Max.X):
            for y in (bb.Min.Y, bb.Max.Y):
                for z in (bb.Min.Z, bb.Max.Z):
                    a, b = self.to2d(XYZ(x, y, z))
                    xs.append(a)
                    ys.append(b)
        return (min(xs), min(ys), max(xs), max(ys))


# ======================================================================
# elements
# ======================================================================
def is_model_element(e):
    try:
        return e is not None and e.Category is not None and \
            e.Category.CategoryType == CategoryType.Model and not e.ViewSpecific
    except Exception:
        return False


def element_line(e):
    """(p0, p1) model points along a line-based element, else None."""
    try:
        if isinstance(e, FabricationPart) and e.IsAStraight():
            ends = [c.Origin for c in e.ConnectorManager.Connectors]
            if len(ends) >= 2:
                return ends[0], ends[1]
    except Exception:
        pass
    try:
        loc = e.Location
        if isinstance(loc, LocationCurve):
            c = loc.Curve
            return c.GetEndPoint(0), c.GetEndPoint(1)
    except Exception:
        pass
    return None


def anchors_for(e, vx):
    """[(2D anchor, model point)] places on the element a tag can point at."""
    line = element_line(e)
    if line is not None:
        p0, p1 = line
        a0, a1 = vx.to2d(p0), vx.to2d(p1)
        out = []
        for xy in L.anchors_along(a0, a1, 5):
            t = 0.0
            dd = (a1[0] - a0[0]) ** 2 + (a1[1] - a0[1]) ** 2
            if dd > 1e-12:
                t = ((xy[0] - a0[0]) * (a1[0] - a0[0]) + (xy[1] - a0[1]) * (a1[1] - a0[1])) / dd
            out.append((xy, p0.Add(p1.Subtract(p0).Multiply(t))))
        return out
    try:
        loc = e.Location
        if isinstance(loc, LocationPoint):
            return [(vx.to2d(loc.Point), loc.Point)]
    except Exception:
        pass
    bb = e.get_BoundingBox(view)
    if bb is None:
        return []
    c = bb.Min.Add(bb.Max).Multiply(0.5)
    return [(vx.to2d(c), c)]


def tagged_pairs():
    """{(element id, tag type id)} already tagged in this view."""
    out = set()
    for t in FilteredElementCollector(doc, view.Id).OfClass(IndependentTag):
        try:
            tid = t.GetTypeId().Value
            for eid in t.GetTaggedLocalElementIds():
                out.add((eid.Value, tid))
        except Exception:
            continue
    return out


def view_annotation():
    for cls in OBSTACLE_CLASSES:
        try:
            for e in FilteredElementCollector(doc, view.Id).OfClass(cls):
                yield e
        except Exception:
            continue


def obstacles(vx, scale):
    """(occupied boxes, leader segments) of the annotation already in the view."""
    rects, segs = [], []
    head_w, head_h = 2.0 * scale / 12.0, 0.25 * scale / 12.0   # paper 2" x 1/4" around a head
    for e in view_annotation():
        r = vx.rect(e.get_BoundingBox(view))
        if r is None:
            continue
        if isinstance(e, IndependentTag):
            head = None
            try:
                head = vx.to2d(e.TagHeadPosition)
            except Exception:
                pass
            if e.HasLeader and head is not None:
                end = None
                try:
                    for ref in e.GetTaggedReferences():
                        try:
                            end = vx.to2d(e.GetLeaderEnd(ref))
                        except Exception:
                            el = doc.GetElement(ref.ElementId)
                            bb = el.get_BoundingBox(view) if el is not None else None
                            if bb is not None:
                                end = vx.to2d(bb.Min.Add(bb.Max).Multiply(0.5))
                        break
                except Exception:
                    pass
                if end is not None:
                    segs.append((end, head))
                    # the tag's box includes its leader: keep just the area around the head
                    w = min(r[2] - r[0], head_w)
                    hh = min(r[3] - r[1], head_h)
                    r = L.rect_at(head, w, hh) if L.point_in_rect(head, r) else r
        rects.append(r)
    return rects, segs


def _half_width(e, a0, a1, r):
    """Half the plan width of a line element (model feet)."""
    hw = None
    try:
        if isinstance(e, Wall):
            hw = e.Width / 2.0
    except Exception:
        pass
    if hw is None:
        try:
            for c in e.ConnectorManager.Connectors:
                try:
                    hw = c.Radius
                except Exception:
                    hw = max(c.Width, c.Height) / 2.0
                break
        except Exception:
            pass
        if hw is not None:
            try:
                if isinstance(e, FabricationPart) and e.HasInsulation:
                    hw += e.InsulationThickness
            except Exception:
                pass
    if hw is None and r is not None:
        # from the plan box: W = |ux| L + |uy| 2hw, H = |uy| L + |ux| 2hw
        dx, dy = a1[0] - a0[0], a1[1] - a0[1]
        ln = (dx * dx + dy * dy) ** 0.5
        ux, uy = abs(dx) / ln, abs(dy) / ln
        W, Hh = r[2] - r[0], r[3] - r[1]
        if abs(uy * uy - ux * ux) > 0.3:
            hw = (W * uy - Hh * ux) / (2.0 * (uy * uy - ux * ux))
    if hw is None or hw <= 0:
        hw = 0.1
    return hw


def model_shape(e, vx):
    """The element's footprint in the view: ("b", (p0, p1, hw), id) or ("r", rect, id)."""
    r = None
    try:
        r = vx.rect(e.get_BoundingBox(view))
    except Exception:
        pass
    line = None
    try:
        if isinstance(e, FabricationPart):
            line = element_line(e)
        else:
            loc = e.Location
            if isinstance(loc, LocationCurve) and isinstance(loc.Curve, Line):
                line = element_line(e)
    except Exception:
        line = None
    if line is not None:
        a0, a1 = vx.to2d(line[0]), vx.to2d(line[1])
        if (a1[0] - a0[0]) ** 2 + (a1[1] - a0[1]) ** 2 > 1e-6:
            return ("b", (a0, a1, _half_width(e, a0, a1, r)), e.Id.Value)
    if r is None:
        return None
    return ("r", r, e.Id.Value)


def model_obstacles(vx, scale):
    """Shapes of the model elements shown in this view (not linked models)."""
    out = []
    big = MODEL_MAX_PAPER_IN * scale / 12.0
    for e in FilteredElementCollector(doc, view.Id).WhereElementIsNotElementType():
        try:
            if not is_model_element(e) or isinstance(e, RevitLinkInstance):
                continue
            if A.bic_name(e.Category) in MODEL_SKIP:
                continue
        except Exception:
            continue
        sh = model_shape(e, vx)
        if sh is None:
            continue
        if sh[0] == "r" and (sh[1][2] - sh[1][0] > big or sh[1][3] - sh[1][1] > big):
            continue
        out.append(sh)
    return out


# ======================================================================
# run window
# ======================================================================
class RunWindow(forms.WPFWindow):
    def __init__(self, settings, n_selected, cat_counts):
        forms.WPFWindow.__init__(self, os.path.join(HERE, "RunWindow.xaml"))
        self.ok = False
        self.s = settings
        self.sel_rb.Content = "Selected elements (%d)" % n_selected
        self.sel_rb.IsEnabled = n_selected > 0
        self.boxes = []
        for name, key, n, on in cat_counts:
            cb = CheckBox()
            cb.Content = u"%s  (%d)" % (name, n)
            cb.IsChecked = bool(on)
            cb.Tag = key
            cb.Margin = System.Windows.Thickness(0, 2, 0, 2)
            self.cat_panel.Children.Add(cb)
            self.boxes.append(cb)
        if not cat_counts:
            from System.Windows.Controls import TextBlock
            tb = TextBlock()
            tb.Text = ("No categories with a tag set are in this view. Shift+Click Auto Tag "
                       "to pick a tag for each category.")
            tb.TextWrapping = System.Windows.TextWrapping.Wrap
            self.cat_panel.Children.Add(tb)
        (self.sel_rb if n_selected else self.cat_rb).IsChecked = True
        self.sel_rb.Checked += self.refresh
        self.cat_rb.Checked += self.refresh
        self.leader_cb.ItemsSource = L.LEADER_MODES
        self.leader_cb.SelectedItem = settings.get("leader") if settings.get("leader") in \
            L.LEADER_MODES else L.LEADER_NEEDED
        self.leader_cb.SelectionChanged += self.refresh
        self.maxlen_tb.Text = u"%g" % float(settings.get("max_leader_in", 1.0))
        self.avoid_cb.IsChecked = bool(settings.get("avoid_model", True))
        self.info_tb.Text = (u"View: %s (1:%d). Elements that already have their tag type in "
                             u"this view are skipped." % (view.Name, view.Scale))
        self.refresh()

    def refresh(self, *args):
        self.cat_panel.IsEnabled = bool(self.cat_rb.IsChecked)
        self.maxlen_tb.IsEnabled = str(self.leader_cb.SelectedItem) != L.LEADER_NONE

    def ok_click(self, sender, args):
        try:
            mx = float(self.maxlen_tb.Text.strip())
            if mx < 0:
                raise ValueError()
        except ValueError:
            self.error_tb.Text = "Max leader length: enter a number of paper inches, e.g. 1 or 0.75."
            self.error_tb.Visibility = Visibility.Visible
            return
        self.by_category = bool(self.cat_rb.IsChecked)
        self.categories = [str(cb.Tag) for cb in self.boxes if cb.IsChecked]
        if self.by_category and not self.categories:
            self.error_tb.Text = "Tick at least one category."
            self.error_tb.Visibility = Visibility.Visible
            return
        self.leader = str(self.leader_cb.SelectedItem)
        self.max_leader_in = mx
        self.avoid_model = bool(self.avoid_cb.IsChecked)
        self.ok = True
        self.Close()

    def cancel_click(self, sender, args):
        self.Close()


# ======================================================================
# progress
# ======================================================================
class Cancelled(Exception):
    pass


class Progress(object):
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
            self.pb.title = u"Auto Tag - %s ({value} of {max_value})" % self.label
        except Exception:
            pass
        self.pb.update_progress(self.done, self.total)
        if self.pb.cancelled:
            raise Cancelled()


# ======================================================================
def main():
    if doc is None or not isinstance(view, ViewPlan):
        forms.alert("Open a floor or ceiling plan first. Auto Tag works in plan views.",
                    title="Auto Tag", exitscript=True)
    S = A.load_settings()
    symbols = A.tag_symbols(doc)

    selected = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    selected = [e for e in selected if is_model_element(e)]

    # categories with a tag set, and how many of their elements are in this view
    cat_counts = []
    names = dict((k, n) for n, k in A.taggable_categories(doc, symbols))
    for key, c in sorted(S.get("categories", {}).items()):
        if not c.get("tag") or A.bic(key) is None:
            continue
        n = FilteredElementCollector(doc, view.Id).OfCategory(A.bic(key)) \
            .WhereElementIsNotElementType().GetElementCount()
        if n:
            cat_counts.append((names.get(key, key), key, n, c.get("on", True)))

    win = RunWindow(S, len(selected), cat_counts)
    win.ShowDialog()
    if not win.ok:
        return
    S["leader"], S["max_leader_in"] = win.leader, win.max_leader_in
    S["avoid_model"] = win.avoid_model
    try:
        A.save_settings(S)
    except Exception:
        pass

    targets = []          # (element, category key)
    if win.by_category:
        for key in win.categories:
            for e in FilteredElementCollector(doc, view.Id).OfCategory(A.bic(key)) \
                    .WhereElementIsNotElementType():
                if is_model_element(e) and getattr(e, "SuperComponent", None) is None:
                    targets.append((e, key))
    else:
        for e in selected:
            targets.append((e, A.bic_name(e.Category)))

    scale = float(view.Scale)
    max_leader = win.max_leader_in * scale / 12.0
    gap = float(S.get("gap_in", 0.0625)) * scale / 12.0
    vx = ViewXY(view)
    already = tagged_pairs()
    rects, segs = obstacles(vx, scale)
    grid = L.Grid(1.0 * scale / 12.0)                 # 1" paper cells
    for r in rects:
        grid.add("occ", r, r)
    for sg in segs:
        grid.add("seg", sg, (min(sg[0][0], sg[1][0]), min(sg[0][1], sg[1][1]),
                             max(sg[0][0], sg[1][0]), max(sg[0][1], sg[1][1])))
    if win.avoid_model:
        for sh in model_obstacles(vx, scale):
            grid.add("model", sh, L.shape_bbox(sh))

    issues = []
    missing = {}          # (category, family) -> [count, first element id]
    new_tags = []
    counts = {"placed": 0, "skipped": 0, "clear": 0, "on_model": 0}
    label_cache = {}

    def symbol_for(label, key):
        k = (label, key)
        if k not in label_cache:
            label_cache[k] = A.tag_options(doc, key, symbols).get(label)
        return label_cache[k]

    pb = forms.ProgressBar(title=u"Auto Tag", cancellable=True)
    pb.__enter__()
    prog = Progress(pb)
    cancelled = False
    try:
        with revit.Transaction("Auto Tag", doc=doc, log_errors=False):
            prog.phase(u"Placing tags", len(targets))
            for e, key in targets:
                prog.step()
                label = A.tag_for(S, key, e)
                if not label:
                    fam, _ = A.element_family_type(e)
                    m = missing.setdefault((e.Category.Name, fam), [0, e.Id.Value])
                    m[0] += 1
                    continue
                sym = symbol_for(label, key)
                if sym is None:
                    issues.append(("No tag", e.Id.Value, u"Tag '%s' isn't loaded or can't tag %s"
                                   % (label, e.Category.Name)))
                    continue
                if (e.Id.Value, sym.Id.Value) in already:
                    counts["skipped"] += 1
                    continue
                anchors = anchors_for(e, vx)
                if not anchors:
                    issues.append(("Error", e.Id.Value, u"Couldn't find where the element is "
                                                         u"in this view"))
                    continue
                try:
                    if not sym.IsActive:
                        sym.Activate()
                    ref = Reference(e)
                    tag = IndependentTag.Create(doc, sym.Id, view.Id, ref, False,
                                                TagOrientation.Horizontal, anchors[0][1])
                    doc.Regenerate()
                    r = vx.rect(tag.get_BoundingBox(view))
                    head3 = tag.TagHeadPosition
                    head = vx.to2d(head3)
                    w, h = r[2] - r[0], r[3] - r[1]
                    off = ((r[0] + r[2]) / 2.0 - head[0], (r[1] + r[3]) / 2.0 - head[1])
                    pts = [a for a, _ in anchors]
                    own = model_shape(e, vx) if win.avoid_model else None
                    reach = max_leader + w + h + 2 * gap
                    if own is not None:
                        ob = L.shape_bbox(own)
                        reach += max(ob[2] - ob[0], ob[3] - ob[1]) / 2.0
                    region = (min(p[0] for p in pts) - reach, min(p[1] for p in pts) - reach,
                              max(p[0] for p in pts) + reach, max(p[1] for p in pts) + reach)
                    near = grid.query(region)
                    model = None
                    if win.avoid_model:
                        model = [m for m in near.get("model", []) if m[2] != e.Id.Value]
                    res = L.choose_spot(pts, w, h, near.get("occ", []), near.get("seg", []),
                                        win.leader, max_leader, gap, model=model, own=own)
                    new_head = (res["center"][0] - off[0], res["center"][1] - off[1])
                    tag.TagHeadPosition = vx.to3d(new_head, head3)
                    if res["leader"]:
                        tag.HasLeader = True
                        anchor3 = anchors[0][1]
                        for a2, p3 in anchors:
                            if res["segment"] and a2 == res["segment"][0]:
                                anchor3 = p3
                                break
                        try:
                            tag.LeaderEndCondition = LeaderEndCondition.Free
                            tag.SetLeaderEnd(ref, anchor3)
                        except Exception:
                            pass       # attached leader: Revit picks the end on the element
                    grid.add("occ", res["rect"], res["rect"])
                    if res["segment"]:
                        sg = res["segment"]
                        grid.add("seg", sg, (min(sg[0][0], sg[1][0]), min(sg[0][1], sg[1][1]),
                                             max(sg[0][0], sg[1][0]), max(sg[0][1], sg[1][1])))
                    new_tags.append(tag.Id.Value)
                    counts["placed"] += 1
                    if res["ok"]:
                        counts["clear"] += 1
                    elif not res.get("on_annotation"):
                        counts["on_model"] += 1
                        issues.append(("On element", tag.Id.Value, u"%s on %s %s: no spot off the "
                                       u"model elements%s - clear of other tags, but sits on an "
                                       u"element, check it" % (
                                           label, e.Category.Name, e.Id.Value,
                                           u"" if win.leader == L.LEADER_NONE else
                                           u" within the %g\" max leader length"
                                           % win.max_leader_in)))
                    else:
                        why = (u"no clear spot right at the element (leader is off)"
                               if win.leader == L.LEADER_NONE else
                               u"no clear spot within the %g\" max leader length"
                               % win.max_leader_in)
                        issues.append(("Overlap", tag.Id.Value, u"%s on %s %s: %s - placed at "
                                       u"the least crowded spot, check it" % (
                                           label, e.Category.Name, e.Id.Value, why)))
                except Cancelled:
                    raise
                except Exception as ex:
                    issues.append(("Error", e.Id.Value, u"Couldn't tag: %s" % ex))
    except Cancelled:
        cancelled = True
    finally:
        try:
            pb.__exit__(None, None, None)
        except Exception:
            pass
    if cancelled:
        forms.alert("Cancelled. No tags were placed.", title="Auto Tag")
        return

    for (cat, fam), (n, first) in sorted(missing.items()):
        issues.append(("No tag set", first, u"%d %s element(s)%s have no tag set - Shift+Click "
                       u"Auto Tag to pick one" % (n, cat, (u" of '%s'" % fam) if fam else u"")))

    summary = (u"Placed %d tag(s), %d clear of other tags and annotation%s. %d already tagged "
               u"(skipped)." % (counts["placed"], counts["clear"],
                                u" and model elements" if win.avoid_model else u"",
                                counts["skipped"]))
    if not issues:
        forms.alert(summary, title="Auto Tag")
        return
    order = {"Overlap": 0, "On element": 1, "No tag": 2, "No tag set": 3, "Error": 4}
    issues.sort(key=lambda it: order.get(it[0], 9))
    H.show_issues_window(uidoc, issues, new_tags, u"Auto Tag - " + summary, FORM_KEY,
                         all_label="Select all new tags")


main()
