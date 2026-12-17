# -*- coding: utf-8 -*-
"""Place Seismic Braces on MEP fabrication pipe using the project's rule set.

Runs = straight pipe joined through couplings (and other inline fittings) and
straight through tees; elbows and elevation changes end a run. Transverse and longitudinal
braces are planned from the spacing table, placed next to fabrication hangers,
started south-west, flipped away from walls and slid clear of framing.
Existing braces that already satisfy the rules are kept.
"""
__title__ = 'Place Seismic\nBraces'
__doc__ = ('Place transverse and longitudinal seismic braces on fabrication pipe '
           'using the rules in Seismic Brace Settings (Shift+Click). Selected pipe or all pipe '
           'in the active view. Ends with a report you can zoom from.')

import math
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)

import clr
for _asm in ('PresentationCore', 'PresentationFramework', 'WindowsBase',
             'System.Data.Common', 'System.Data'):
    try:
        clr.AddReference(_asm)
    except Exception:
        pass
from System import Int64
from System.Collections.Generic import List
from System.Data import DataTable

from Autodesk.Revit.DB import ElementId, FabricationPart, FilteredElementCollector, Level
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType

from pyrevit import forms, revit

from seismic import geom, model, rules, store
from seismic.obstacles import Obstacles

doc = revit.doc
uidoc = revit.uidoc
view = doc.ActiveView if doc else None
FT = 1.0 / 12.0


# ======================================================================
class Report(object):
    def __init__(self):
        self.rows = []   # (severity, run, brace, message, [ids])

    def flag(self, run, brace, msg, ids):
        self.rows.append(('Flag', run, brace, msg, [str(i) for i in ids]))

    def note(self, run, brace, msg, ids):
        self.rows.append(('Note', run, brace, msg, [str(i) for i in ids]))


def to_eid(text):
    try:
        return ElementId(Int64(int(text)))
    except Exception:
        return ElementId(int(text))


class ReportWindow(forms.WPFWindow):
    def __init__(self, summary, report):
        forms.WPFWindow.__init__(self, os.path.join(_here, 'ReportWindow.xaml'))
        self.summary_tb.Text = summary
        self.report = report
        self.table = DataTable()
        for c in ('Severity', 'Run', 'Brace', 'Message', 'Ids'):
            self.table.Columns.Add(c)
        self.notes_cb.Checked += self.fill
        self.notes_cb.Unchecked += self.fill
        self.zoom_btn.Click += self.on_zoom
        self.select_btn.Click += self.on_select
        self.close_btn.Click += lambda a, b: self.Close()
        self.fill()

    def fill(self, *args):
        self.table.Rows.Clear()
        show_notes = bool(self.notes_cb.IsChecked)
        rows = sorted(self.report.rows, key=lambda r: (r[0] != 'Flag', r[1]))
        for sev, run, brace, msg, ids in rows:
            if sev == 'Note' and not show_notes:
                continue
            self.table.Rows.Add(sev, run, brace, msg, u','.join(ids))
        self.grid_dg.ItemsSource = self.table.DefaultView

    def _ids(self):
        ids = List[ElementId]()
        items = list(self.grid_dg.SelectedItems) or []
        for item in items:
            for t in (u'%s' % item['Ids']).split(u','):
                if t.strip():
                    ids.Add(to_eid(t.strip()))
        return ids

    def on_zoom(self, sender, args):
        ids = self._ids()
        if ids.Count:
            uidoc.Selection.SetElementIds(ids)
            uidoc.ShowElements(ids)

    def on_select(self, sender, args):
        ids = self._ids()
        if ids.Count:
            uidoc.Selection.SetElementIds(ids)
        self.Close()


# ======================================================================
class Cancelled(Exception):
    pass


class Progress(object):
    """Drives pyRevit's progress bar one phase at a time. Each phase restarts the
    bar; the title says what's happening. Raises Cancelled when the user clicks
    Cancel, which rolls back the open transaction."""

    def __init__(self, pb):
        self.pb = pb
        self.label = u''
        self.done = 0
        self.total = 1

    def phase(self, label, total):
        self.label = label
        self.done = 0
        self.total = max(1, int(total))
        self._show()

    def step(self, label=None):
        if label:
            self.label = label
        self.done = min(self.done + 1, self.total)
        self._show()

    def _show(self):
        try:
            self.pb.title = u'Place Seismic Braces - %s ({value} of {max_value})' % self.label
        except Exception:
            pass
        self.pb.update_progress(self.done, self.total)
        if self.pb.cancelled:
            raise Cancelled()


# ======================================================================
class PipeFilter(ISelectionFilter):
    def AllowElement(self, el):
        return model.resolve_pipe(el, doc) is not None

    def AllowReference(self, ref, pt):
        return False


def get_straights():
    opts = ['Selected pipe', 'All pipe in active view']
    pick = forms.CommandSwitchWindow.show(opts, message='Place seismic braces on:')
    if not pick:
        return None
    if pick == opts[1]:
        return [e for e in FilteredElementCollector(doc, view.Id).OfClass(FabricationPart)
                if model.is_pipe_straight(e)]
    sel = [model.resolve_pipe(doc.GetElement(i), doc) for i in uidoc.Selection.GetElementIds()]
    sel = [s for s in sel if s is not None]
    if not sel:
        try:
            refs = uidoc.Selection.PickObjects(ObjectType.Element, PipeFilter(),
                                               'Select fabrication pipe, then click Finish.')
        except OperationCanceledException:
            return None
        sel = [model.resolve_pipe(doc.GetElement(r), doc) for r in refs]
    out, seen = [], set()
    for s in sel:
        if s is not None and model.key(s) not in seen:
            seen.add(model.key(s))
            out.append(s)
    return out


# ======================================================================
class Placer(object):
    def __init__(self, s, report, area):
        self.s = s
        self.rep = report
        self.angle = float(s['brace_angle'])
        self.clear = rules.to_ft(s['clearance'])
        self.max_slide = rules.to_ft(s['max_slide'])
        self.def_depth = rules.to_ft(s['default_slab_depth'])
        self.levels = model.levels_sorted(doc)
        self.slabs = model.SlabFinder(doc, model.find_3d_view(doc, view))
        self.obstacles = Obstacles(doc, view, area)
        self.sym = {
            'T': model.find_symbol(doc, s['transverse_family'], s['transverse_type']),
            'L': model.find_symbol(doc, s['longitudinal_family'], s['longitudinal_type']),
        }
        self.axis_key = {'T': s['transverse_arm_axis'], 'L': s['longitudinal_arm_axis']}
        self.placed = {'T': 0, 'L': 0}
        self.local_arm = {}     # kind -> arm angle of an unrotated instance
        self._slab_cache = {}

    def clamp_r(self, run):
        ins = run.insulation if self.s['include_insulation'] else 0.0
        return run.od / 2.0 + ins

    def slab(self, run, s):
        """(underside z, thickness, found) above station s."""
        k = (id(run), round(s, 2))
        if k in self._slab_cache:
            return self._slab_cache[k]
        p = run.point(s)
        hit = self.slabs.above(p.X, p.Y, p.Z + self.clamp_r(run) + 0.01)
        if hit is not None:
            res = (hit[0], hit[1] if hit[1] else self.def_depth, True)
        else:
            base = model.base_level(doc, run, self.levels)
            top = model.level_above(base, self.levels) if base else None
            z = (top.ProjectElevation if top else p.Z + 10.0) - self.def_depth
            res = (z, self.def_depth, False)
        self._slab_cache[k] = res
        return res

    def rise(self, run, s):
        return self.slab(run, s)[0] - run.point(s).Z

    def rod_length(self, run, s):
        return self.slab(run, s)[0] - (run.point(s).Z + self.clamp_r(run))

    # ---------------------------------------------------------------
    def candidates(self, run, offset):
        out = []
        for h in run.hangers:
            out += [h + offset, h - offset]
        return [c for c in out if 0.0 <= c <= run.length]

    def place_station(self, run, kind, station):
        sides = geom.side_options((run.d.X, run.d.Y), kind == 'T')
        res = geom.find_spot(station, run.length,
                             lambda st: (run.point(st).X, run.point(st).Y, run.point(st).Z),
                             lambda st: self.rise(run, st), sides,
                             lambda a, b: self.obstacles.hits(a, b, self.clear),
                             self.angle, self.max_slide)
        st = res['station']
        p = run.point(st)
        base = model.base_level(doc, run, self.levels)
        top = model.level_above(base, self.levels) if base else None
        under, thick, found = self.slab(run, st)
        inst = model.place(doc, self.sym[kind], p.X, p.Y, base, 0.0)
        self.write_params(inst, run, base, top, under, thick, p)
        if kind not in self.local_arm:
            # learn which way this family's arm points, once per brace type
            doc.Regenerate()
            arm = model.measure_arm(inst)
            if arm is None:
                arm = geom.AXIS_VECTORS[self.axis_key[kind]]
                self.rep.note(run.label, 'Transverse' if kind == 'T' else 'Longitudinal',
                              u'Could not measure the brace arm; used the arm axis setting',
                              [inst.Id])
            self.local_arm[kind] = math.atan2(arm[1], arm[0])
        ang = math.atan2(res['side'][1], res['side'][0]) - self.local_arm[kind]
        if abs(ang) > 1e-9:
            model.rotate_about(doc, inst, ang)
        self.placed[kind] += 1
        name = 'Transverse' if kind == 'T' else 'Longitudinal'
        ids = [inst.Id, run.main.Id]
        if not found:
            self.rep.flag(run.label, name, u'No slab found above; used the level above '
                          u'minus the default slab depth', ids)
        if not res['clean']:
            what = u'; '.join(res['hits'][:3])
            self.rep.flag(run.label, name, u'Clashes with %s; no clear spot within the '
                          u'slide tolerance' % what, ids)
        else:
            what = u'; '.join(res['hits'][:2]) or u'a wall or framing'
            if res['side_index'] == 1:
                self.rep.note(run.label, name, u'Arm turned away from south-west to clear '
                              u'%s' % what, ids)
            if abs(res['slide']) > 1e-6:
                self.rep.note(run.label, name, u'Slid %.1f" to clear %s'
                              % (res['slide'] * 12, what), ids)
        return st

    def write_params(self, inst, run, base, top, under, thick, p):
        S = self.s
        sp = model.set_param
        sp(inst, 'Base Level', base.Id)
        sp(inst, 'Base Offset', 0.0)
        if top is not None:
            sp(inst, 'Top Level', top.Id)
            sp(inst, 'Top Offset', (under + thick) - top.ProjectElevation)
        sp(inst, 'CP_Middle Structural Depth', thick)
        sp(inst, 'Brace_Angle_Desired', math.radians(self.angle))
        sp(inst, 'Brace_Nominal_Diam_Desired', run.nominal * FT)
        sp(inst, 'CP_Hung Object Diameter', 2.0 * self.clamp_r(run))
        sp(inst, 'CP_Hung Object Bottom Elev', (p.Z - run.od / 2.0) - base.ProjectElevation)
        for name, src in (('CP_Service', ['CP_Service', 'Fabrication Service Name']),
                          ('CP_Service Abbv', ['CP_Service Abbv', 'Fabrication Service Abbreviation']),
                          ('CP_Service Name', ['CP_Service Name', 'Fabrication Service Name'])):
            v = model.text_param(run.main, src)
            if v:
                sp(inst, name, v)
        sp(inst, 'Area_of_Influence_Elongated', bool(S['aoi_elongated']))
        sp(inst, 'Area_of_Influence_Deck_Parallel', bool(S['aoi_parallel']))
        sp(inst, 'Area_of_Influence_Deck_Perpendicular', bool(S['aoi_perpendicular']))
        sp(inst, 'CP_Area of Influence Diameter', rules.to_ft(S['aoi_diameter']))
        sp(inst, 'CP_Area of Influence Height', rules.to_ft(S['aoi_height']))


# ======================================================================
def run_tool():
    s, saved = store.load(doc)
    try:
        rules.validate(s)
    except ValueError as ex:
        forms.alert(u'%s\n\nFix them in Seismic Brace Settings (Shift+Click Place Seismic Braces).' % ex, exitscript=True)
    if not saved:
        if not forms.alert('No seismic rule set is saved in this project yet, so the '
                           'placeholder defaults would be used. Shift+Click this button to set the '
                           'rules.\n\nContinue anyway?',
                           yes=True, no=True):
            return
    straights = get_straights()
    if not straights:
        return

    rep = Report()
    pts = [p for e in straights if model.axis(e) for p in model.axis(e)[:2]]
    xs = [p.X for p in pts] or [0.0]
    ys = [p.Y for p in pts] or [0.0]
    reach = 30.0   # ft: braces never reach further than this from the pipe
    pl = Placer(s, rep, (min(xs) - reach, min(ys) - reach, max(xs) + reach, max(ys) + reach))
    missing = [k for k in ('T', 'L') if pl.sym[k] is None]
    if missing:
        forms.alert(u'Brace family not loaded: %s. Load it or pick it in Seismic Brace '
                    u'Settings (Shift+Click this button).' % u', '.join(
                        s['transverse_family'] if k == 'T' else s['longitudinal_family']
                        for k in missing), exitscript=True)

    cancelled = False
    turned = 0
    active = []
    kept = 0
    try:
        with forms.ProgressBar(title=u'Place Seismic Braces', cancellable=True) as pb:
            prog = Progress(pb)
            prog.phase(u'Finding pipe runs', 4)
            runs, owner = model.build_runs(straights)
            prog.step()
            vertical = [r for r in runs if not r.horizontal]
            runs = [r for r in runs if r.horizontal]
            for r in vertical:
                rep.note(r.label, '-', u'Vertical riser skipped (no 4-way braces)', [r.main.Id])
            model.link_neighbors(runs, owner, doc)
            prog.step(u'Finding hangers')
            model.attach_hangers(doc, runs, owner, s.get('hanger_prefix', 'Hanger_'),
                                 (s['transverse_family'], s['longitudinal_family']))
            prog.step(u'Finding existing braces')
            tol = rules.to_ft(s['existing_tolerance'])
            existing, existing_list = model.existing_braces(
                doc, (s['transverse_family'], s['longitudinal_family']), runs, tol)
            prog.step()

            min_run = rules.to_ft(s['min_run_length'])
            min_rod = rules.to_ft(s['min_rod_length'])
            share = bool(s['shared_brace'])
            share_d = rules.to_ft(s['shared_max_from_turn'])

            # cancelling raises Cancelled inside the transaction, which rolls it back
            with revit.Transaction('Place Seismic Braces', doc=doc, log_errors=False):
                for sym in pl.sym.values():
                    if not sym.IsActive:
                        sym.Activate()
                doc.Regenerate()

                # ---- turn existing braces that point the wrong way (e.g. a longitudinal
                #      brace placed across the pipe)
                prog.phase(u'Checking existing braces', len(existing_list))
                for inst, kind, r, st in existing_list:
                    prog.step()
                    try:
                        arm = model.arm_direction(inst, pl.axis_key[kind])
                    except Exception:
                        arm = None
                    if arm is None:
                        continue
                    opts = geom.side_options((r.d.X, r.d.Y), kind == 'T')
                    if max(arm[0] * o[0] + arm[1] * o[1] for o in opts) > 0.99:
                        continue
                    ang = geom.rotation_angle(opts[0], '+X') - geom.rotation_angle(arm, '+X')
                    model.rotate_about(doc, inst, ang)
                    turned += 1
                    rep.note(r.label, 'Transverse' if kind == 'T' else 'Longitudinal',
                             u'Existing brace was turned the wrong way; rotated to match the pipe',
                             [inst.Id, r.main.Id])

                # ---- exemptions
                prog.phase(u'Checking runs (slab, rod length)', len(runs))
                for r in runs:
                    prog.step()
                    ids = [r.main.Id]
                    row = rules.match_rule(s['table'], r.material, r.nominal)
                    if row is None:
                        rep.note(r.label, '-', u'Exempt: %s %.3g" not in the spacing table'
                                 % (r.material or 'unknown material', r.nominal), ids)
                        continue
                    if r.length < min_run:
                        rep.note(r.label, '-', u'Exempt: run shorter than the minimum', ids)
                        continue
                    rod = pl.rod_length(r, r.length / 2.0)
                    if rod < min_rod:
                        rep.note(r.label, '-', u'Exempt: rod length %.1f" is under the minimum'
                                 % (rod * 12), ids)
                        continue
                    active.append((r, row))

                # ---- across a 90-degree turn one brace serves both legs: a longitudinal
                #      brace on one leg is a transverse brace for the pipe past the turn,
                #      and the reverse. Longitudinal braces (longer spacing) are planned
                #      first, then transverse braces use them at the turns.
                def shared(r, other_kind_by_run, as_kind):
                    out = []
                    if not share:
                        return out
                    for idx in (0, 1):
                        for nb, nst in r.end_neighbors[idx]:
                            if abs(nb.d.DotProduct(r.d)) > 0.1:
                                continue
                            near = [t for t in other_kind_by_run.get(nb, [])
                                    if abs(t - nst) <= share_d]
                            if near:
                                out.append(0.0 if idx == 0 else r.length)
                                rep.note(r.label, as_kind, u'Brace on %s at the turn also counts as '
                                         u'%s here' % (nb.label, as_kind.lower()),
                                         [r.main.Id, nb.main.Id])
                                break
                    return out

                existing_t = dict((r, existing[r]['T']) for r, _ in active)
                prog.phase(u'Placing longitudinal braces', len(active))
                braced_l = {}
                for r, row in active:
                    prog.step()
                    off = rules.to_ft(row['hanger_offset'])
                    l_sp, l_end = rules.to_ft(row['l_spacing']), rules.to_ft(row['l_end'])
                    ex = existing[r]['L']
                    anchors = list(ex) + shared(r, existing_t, 'Longitudinal')
                    new, issues = rules.plan(r.length, l_end, l_sp, pl.candidates(r, off), anchors)
                    final = [pl.place_station(r, 'L', st) for st in new]
                    kept += len(ex)
                    braced_l[r] = ex + final
                    for msg in issues:
                        rep.flag(r.label, 'Longitudinal', msg, [r.main.Id])
                    if not rules.gaps_ok(r.length, l_end, l_sp, anchors + final):
                        rep.flag(r.label, 'Longitudinal', u'Spacing rule not met after placement',
                                 [r.main.Id])

                prog.phase(u'Placing transverse braces', len(active))
                for r, row in active:
                    prog.step()
                    off = rules.to_ft(row['hanger_offset'])
                    t_sp, t_end = rules.to_ft(row['t_spacing']), rules.to_ft(row['t_end'])
                    ex = existing[r]['T']
                    anchors = list(ex) + shared(r, braced_l, 'Transverse')
                    new, issues = rules.plan(r.length, t_end, t_sp, pl.candidates(r, off), anchors)
                    final = [pl.place_station(r, 'T', st) for st in new]
                    kept += len(ex)
                    for msg in issues:
                        rep.flag(r.label, 'Transverse', msg, [r.main.Id])
                    if not rules.gaps_ok(r.length, t_end, t_sp, anchors + final):
                        rep.flag(r.label, 'Transverse', u'Spacing rule not met after placement',
                                 [r.main.Id])
    except Cancelled:
        cancelled = True
    if cancelled:
        forms.alert(u'Cancelled. Nothing was placed or changed (the whole run was undone).',
                    title=u'Place Seismic Braces')
        return

    flags = len([x for x in rep.rows if x[0] == 'Flag'])
    summary = (u'Placed %d transverse and %d longitudinal braces on %d run(s). '
               u'%d existing brace(s) kept. %d flag(s) need attention.'
               % (pl.placed['T'], pl.placed['L'], len(active), kept, flags))
    if turned:
        summary += u' Rotated %d existing brace(s) that were turned the wrong way.' % turned
    if not pl.slabs.ok:
        summary += u' No 3D view found, so slabs were not detected.'
    summary += u' Checked against %d wall/framing element(s) shown in this view.' % \
        pl.obstacles.count
    no_hangers = [r for r, _ in active if not r.hangers]
    if no_hangers:
        summary += u' %d run(s) have no hangers.' % len(no_hangers)
    ReportWindow(summary, rep).ShowDialog()


if doc is None or view is None or doc.IsFamilyDocument:
    forms.alert('Open a project view first.', exitscript=True)
run_tool()
