# -*- coding: utf-8 -*-
"""Cascade Tags.

Select tags in the active view; they are rearranged into a cascade: each
leader drops straight from its element to an elbow, then turns 90 degrees to
the tag. Rows step away from the elements one text height (+ gap) at a time.

Layouts: Split (left half reads left, right half reads right, deepest rows in
the middle), All heads left, All heads right.
"""
__title__ = 'Cascade\nTags'
__doc__ = ('Straighten selected tags into a cascade with 90-degree leaders.\n'
           'Select tags first or pick them after clicking.')

import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)

import clr
for _asm in ('PresentationCore', 'PresentationFramework', 'WindowsBase'):
    try:
        clr.AddReference(_asm)
    except Exception:
        pass
from System.Windows import Visibility

from Autodesk.Revit.DB import CategoryType, IndependentTag, LeaderEndCondition, XYZ
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType

from pyrevit import forms, revit, script

import cascade_layout as cl

doc = revit.doc
uidoc = revit.uidoc
view = doc.ActiveView if doc else None
HERE = os.path.dirname(__file__)

LAYOUT_KEYS = ['split', 'left', 'right']
DIRECTION_KEYS = ['auto', 'below', 'above']


# ======================================================================
class Settings(object):
    DEFAULTS = dict(layout='split', direction='auto', first=u'3/8',
                    row_gap=u'1/16', head_gap=u'1/16')

    def __init__(self):
        self.cfg = script.get_config()
        for k, v in self.DEFAULTS.items():
            try:
                setattr(self, k, self.cfg.get_option(k, v))
            except Exception:
                setattr(self, k, v)

    def save(self):
        for k in self.DEFAULTS:
            setattr(self.cfg, k, getattr(self, k))
        script.save_config()


class CascadeWindow(forms.WPFWindow):
    def __init__(self, s):
        forms.WPFWindow.__init__(self, os.path.join(HERE, 'CascadeWindow.xaml'))
        self.s = s
        self.accepted = False
        self.layout_cb.SelectedIndex = LAYOUT_KEYS.index(s.layout) \
            if s.layout in LAYOUT_KEYS else 0
        self.direction_cb.SelectedIndex = DIRECTION_KEYS.index(s.direction) \
            if s.direction in DIRECTION_KEYS else 0
        self.first_tb.Text = s.first
        self.rowgap_tb.Text = s.row_gap
        self.headgap_tb.Text = s.head_gap
        self.ok_btn.Click += self.on_ok
        self.cancel_btn.Click += lambda a, b: self.Close()

    def on_ok(self, sender, args):
        for label, tb in (('First row offset', self.first_tb),
                          ('Space between rows', self.rowgap_tb),
                          ('Gap, elbow to text', self.headgap_tb)):
            try:
                if cl.parse_paper_inches(tb.Text) < 0:
                    raise ValueError()
            except ValueError:
                self.error_tb.Text = u'%s: enter paper inches, e.g. 1/4 or 0.125.' % label
                self.error_tb.Visibility = Visibility.Visible
                return
        s = self.s
        s.layout = LAYOUT_KEYS[max(0, self.layout_cb.SelectedIndex)]
        s.direction = DIRECTION_KEYS[max(0, self.direction_cb.SelectedIndex)]
        s.first = self.first_tb.Text
        s.row_gap = self.rowgap_tb.Text
        s.head_gap = self.headgap_tb.Text
        self.accepted = True
        self.Close()


# ======================================================================
def is_annotation(el):
    if el is None:
        return False
    if isinstance(el, IndependentTag):
        return True
    try:
        return el.ViewSpecific and el.Category is not None and \
            el.Category.CategoryType == CategoryType.Annotation
    except Exception:
        return False


class AnnoFilter(ISelectionFilter):
    """Any annotation can be picked; non-tags are reported afterwards."""

    def AllowElement(self, el):
        return is_annotation(el)

    def AllowReference(self, ref, pt):
        return False


def describe(el):
    try:
        cat = el.Category.Name if el.Category is not None else u'?'
    except Exception:
        cat = u'?'
    return u'%s (%s)' % (cat, el.GetType().Name)


def get_annotations():
    picked = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
    picked = [e for e in picked if is_annotation(e)]
    if not picked:
        try:
            refs = uidoc.Selection.PickObjects(
                ObjectType.Element, AnnoFilter(),
                'Select the tags to cascade, then click Finish on the Options Bar.')
        except OperationCanceledException:
            return [], []
        picked = [doc.GetElement(r) for r in refs]
    tags = [e for e in picked if isinstance(e, IndependentTag)]
    others = [e for e in picked if not isinstance(e, IndependentTag)]
    return tags, others


# ======================================================================
class ViewFrame(object):
    """2D coordinates in the view plane: u along Right, v along Up."""

    def __init__(self, v):
        self.o = v.Origin
        self.r = v.RightDirection
        self.up = v.UpDirection
        self.n = v.ViewDirection

    def uvw(self, p):
        d = p.Subtract(self.o)
        return d.DotProduct(self.r), d.DotProduct(self.up), d.DotProduct(self.n)

    def xyz(self, u, v, w):
        return self.o.Add(self.r.Multiply(u)).Add(self.up.Multiply(v)).Add(self.n.Multiply(w))


class TagItem(object):
    """Everything the layout needs about one tag."""

    def __init__(self, tag, ref, frame, view):
        self.tag, self.ref = tag, ref
        # --- size of the tag text, measured with the leader switched off
        cond = tag.LeaderEndCondition
        free_end = None
        if tag.HasLeader and cond == LeaderEndCondition.Free:
            free_end = tag.GetLeaderEnd(ref)
        tag.HasLeader = False
        doc.Regenerate()
        bb = tag.get_BoundingBox(view)
        head = tag.TagHeadPosition
        us, vs = [], []
        for x in (bb.Min.X, bb.Max.X):
            for y in (bb.Min.Y, bb.Max.Y):
                for z in (bb.Min.Z, bb.Max.Z):
                    u, v, _ = frame.uvw(XYZ(x, y, z))
                    us.append(u)
                    vs.append(v)
        hu, hv, self.head_w = frame.uvw(head)
        self.head_v = hv
        self.half_w = (max(us) - min(us)) / 2.0
        self.half_h = (max(vs) - min(vs)) / 2.0
        # where the text centre sits relative to the tag head point
        self.c_off = ((max(us) + min(us)) / 2.0 - hu, (max(vs) + min(vs)) / 2.0 - hv)
        tag.HasLeader = True
        tag.LeaderEndCondition = cond
        if free_end is not None:
            tag.SetLeaderEnd(ref, free_end)
        doc.Regenerate()
        # --- leader attach point on the element
        if cond == LeaderEndCondition.Attached:
            tag.LeaderEndCondition = LeaderEndCondition.Free  # exposes the end point
            doc.Regenerate()
            end = tag.GetLeaderEnd(ref)
            tag.LeaderEndCondition = LeaderEndCondition.Attached
            doc.Regenerate()
        elif free_end is not None:
            end = free_end
        else:  # free leader just switched on: Revit placed a default end
            end = tag.GetLeaderEnd(ref)
        self.u, self.v, self.w = frame.uvw(end)


def cascade(tags, s):
    """Cascade tags, one group per owner view (a tag in a dependent view or
    on a sheet's viewport belongs to its own view, not the active one)."""
    groups = {}
    for t in tags:
        groups.setdefault(str(t.OwnerViewId), []).append(t)
    skipped, failed, done = [], [], 0
    with revit.Transaction('Cascade Tags', doc=doc):
        for vid, group in groups.items():
            v = doc.GetElement(group[0].OwnerViewId) or view
            frame = ViewFrame(v)
            scale = float(v.Scale) / 12.0  # paper inches -> model feet
            first = cl.parse_paper_inches(s.first) * scale
            row_gap = cl.parse_paper_inches(s.row_gap) * scale
            head_gap = cl.parse_paper_inches(s.head_gap) * scale
            items = []
            for t in group:
                try:
                    refs = list(t.GetTaggedReferences())
                    if len(refs) != 1:
                        skipped.append(u'Id %s tags %d elements' % (t.Id, len(refs)))
                        continue
                    items.append(TagItem(t, refs[0], frame, v))
                except Exception as ex:
                    failed.append(u'Id %s: %s' % (t.Id, ex))
            res = cl.layout(items, s.layout, s.direction, first, row_gap, head_gap)
            for it, (elbow, centre, side) in res.items():
                try:
                    head_u = centre[0] - it.c_off[0]
                    head_v = centre[1] - it.c_off[1]
                    it.tag.TagHeadPosition = frame.xyz(head_u, head_v, it.head_w)
                    it.tag.SetLeaderElbow(it.ref, frame.xyz(elbow[0], elbow[1], it.w))
                    done += 1
                except Exception as ex:
                    failed.append(u'Id %s: %s' % (it.tag.Id, ex))
    return done, skipped, failed


# ======================================================================
def main():
    if doc is None or view is None or doc.IsFamilyDocument:
        forms.alert('Open a project view first.', exitscript=True)
    tags, others = get_annotations()
    if others:
        kinds = {}
        for e in others:
            kinds[describe(e)] = kinds.get(describe(e), 0) + 1
        listing = u'\n'.join(u'  %d x %s' % (n, k) for k, n in sorted(kinds.items()))
        if not tags:
            forms.alert(u'None of the selected annotations are tags, so nothing can be '
                        u'cascaded yet. Selected:\n%s\n\nSend this list so support can '
                        u'be added.' % listing, title='Cascade Tags')
            return
        forms.alert(u'Only tags are cascaded. These will be left as they are:\n%s'
                    % listing, title='Cascade Tags')
    if not tags:
        return
    s = Settings()
    win = CascadeWindow(s)
    win.ShowDialog()
    if not win.accepted:
        return
    s.save()
    done, skipped, failed = cascade(tags, s)
    notes = []
    if skipped:
        notes.append(u'Skipped (multi-element tags): ' + u', '.join(skipped))
    if failed:
        notes.append(u'Failed:\n' + u'\n'.join(failed[:15]))
    if notes:
        forms.alert(u'Cascaded %d tag(s).\n\n%s' % (done, u'\n\n'.join(notes)),
                    title='Cascade Tags')


main()
