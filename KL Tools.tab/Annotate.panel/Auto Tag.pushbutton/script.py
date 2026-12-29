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
    LocationPoint, Reference, SpatialElementTag, TagOrientation, TextNote, ViewPlan, XYZ,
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
    occupied, segments = obstacles(vx, scale)

    issues = []
    missing = {}          # (category, family) -> [count, first element id]
    new_tags = []
    counts = {"placed": 0, "skipped": 0, "clear": 0}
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
                    res = L.choose_spot([a for a, _ in anchors], w, h, occupied, segments,
                                        win.leader, max_leader, gap)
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
                    occupied.append(res["rect"])
                    if res["segment"]:
                        segments.append(res["segment"])
                    new_tags.append(tag.Id.Value)
                    counts["placed"] += 1
                    if res["ok"]:
                        counts["clear"] += 1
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

    summary = (u"Placed %d tag(s), %d clear of other tags and annotation. %d already tagged "
               u"(skipped)." % (counts["placed"], counts["clear"], counts["skipped"]))
    if not issues:
        forms.alert(summary, title="Auto Tag")
        return
    order = {"Overlap": 0, "No tag": 1, "No tag set": 2, "Error": 3}
    issues.sort(key=lambda it: order.get(it[0], 9))
    H.show_issues_window(uidoc, issues, new_tags, u"Auto Tag - " + summary, FORM_KEY,
                         all_label="Select all new tags")


main()
