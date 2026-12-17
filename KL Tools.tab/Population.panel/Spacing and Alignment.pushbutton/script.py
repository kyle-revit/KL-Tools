# -*- coding: utf-8 -*-
"""Spacing and Alignment for MEP fabrication parts.

Elevation Alignment : align runs to the top/bottom of a stationary run, an
                      edge, a reference plane, or an offset from level.
Run Spacing         : edge-to-edge (gap) or center-to-center (equal or
                      dynamic grid) spacing outward from a stationary run.
"""
__title__ = 'Spacing and\nAlignment'
__doc__ = ('Align the elevation and/or spacing of selected fabrication part runs.\n'
           'Selected parts that connect to each other move together as one run, '
           'with their connected fittings; connections to unselected pipes are broken.')

import os
import sys

# helper package lives next to this script (no extension-level lib folder)
_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)

import clr
# Revit 2025+ runs on .NET 8: reference WPF / data assemblies explicitly.
for _asm in ('PresentationCore', 'PresentationFramework', 'WindowsBase',
             'System.Data.Common', 'System.Data'):
    try:
        clr.AddReference(_asm)
    except Exception:
        pass
from System.Data import DataTable
from System.Windows import Visibility
from System.Collections.Generic import List

from Autodesk.Revit.DB import ElementId, XYZ
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ObjectType

from pyrevit import forms, revit, script

from fabalign import ops
from fabalign.grid import SpacingGrid
from fabalign.runs import (BOTTOM_PARAM, TOP_PARAM, FabPartFilter, RefPlaneFilter,
                           build_runs, cluster_parts, current_mid, end_elevation, is_fab_straight,
                           move_blockers, move_runs, resolve_fab)
from fabalign.units import ROUNDING_OPTIONS, format_inches, parse_inches

doc = revit.doc
uidoc = revit.uidoc
HERE = os.path.dirname(__file__)
FT = 1.0 / 12.0

TARGETS = ['Run', 'Edge', 'Offset', 'Reference Plane']


class CancelledByUser(Exception):
    pass


# ======================================================================
# Settings (persisted in the pyRevit user config)
# ======================================================================
class Settings(object):
    DEFAULTS = dict(
        do_elev=True, do_space=False, target='Run', align_top=True,
        offset=u"10' 0\"", target_offset=u'0"',
        space_mode='edge', center_mode='equal', gap=u'1"', spacing=u'3"',
        padding=u'1"', rounding=0.0, multi_rows=False, continuous=False,
        insulation=False, report=False, with_fittings=True, run_trapeze=False, grid=u'',
    )

    def __init__(self):
        self.cfg = script.get_config()
        for k, v in self.DEFAULTS.items():
            try:
                val = self.cfg.get_option(k, v)
            except Exception:
                val = v
            if isinstance(v, bool) and not isinstance(val, bool):
                val = (u'%s' % val).lower() == 'true'
            elif isinstance(v, float):
                try:
                    val = float(val)
                except (TypeError, ValueError):
                    val = v
            setattr(self, k, val)
        self.grid_obj = SpacingGrid.deserialize(self.grid)

    def save(self):
        self.grid = self.grid_obj.serialize()
        for k in self.DEFAULTS:
            setattr(self.cfg, k, getattr(self, k))
        script.save_config()

    # parsed values in feet
    def ft(self, name):
        return parse_inches(getattr(self, name)) * FT


# ======================================================================
# Dialogs
# ======================================================================
class GridWindow(forms.WPFWindow):
    def __init__(self, grid):
        forms.WPFWindow.__init__(self, os.path.join(HERE, 'GridWindow.xaml'))
        self.result = None
        self.table = DataTable()
        self.table.Columns.Add('Nominal')
        self.table.Columns.Add('OD')
        self._fill(grid.rows)
        self.grid_dg.ItemsSource = self.table.DefaultView
        self.ok_btn.Click += self.on_ok
        self.cancel_btn.Click += lambda s, e: self.Close()
        self.import_btn.Click += self.on_import
        self.export_btn.Click += self.on_export
        self.reset_btn.Click += lambda s, e: self._fill(SpacingGrid().rows)

    def _fill(self, rows):
        self.table.Rows.Clear()
        for nom, od in rows:
            self.table.Rows.Add(nom, od)

    def _rows(self):
        self.grid_dg.CommitEdit()
        self.grid_dg.CommitEdit()
        out = []
        for row in self.table.Rows:
            if str(row.RowState) == 'Deleted':
                continue
            vals = [u'' if row[c] is None or str(row[c]) == '' else u'%s' % row[c]
                    for c in ('Nominal', 'OD')]
            out.append(tuple(vals))
        return out

    def _validated(self):
        try:
            return SpacingGrid(self._rows())
        except ValueError as ex:
            forms.alert(str(ex), title='Spacing Grid')
            return None

    def on_import(self, sender, args):
        path = forms.pick_file(file_ext='csv')
        if not path:
            return
        rows = SpacingGrid.read_csv(path)
        if not rows:
            forms.alert('No valid "nominal, outside diameter" rows found in the file.')
            return
        self._fill(rows)

    def on_export(self, sender, args):
        grid = self._validated()
        if grid is None:
            return
        path = forms.save_file(file_ext='csv', default_name='spacing_grid')
        if path:
            grid.export_csv(path)

    def on_ok(self, sender, args):
        grid = self._validated()
        if grid is not None:
            self.result = grid
            self.Close()


class MainWindow(forms.WPFWindow):
    def __init__(self, settings):
        forms.WPFWindow.__init__(self, os.path.join(HERE, 'MainWindow.xaml'))
        self.s = settings
        self.accepted = False
        self.grid_obj = settings.grid_obj

        for label, val in ROUNDING_OPTIONS:
            self.rounding_cb.Items.Add(label)
        vals = [v for _, v in ROUNDING_OPTIONS]
        self.rounding_cb.SelectedIndex = vals.index(settings.rounding) \
            if settings.rounding in vals else 0

        self.mode_elev_cb.IsChecked = bool(settings.do_elev)
        self.mode_space_cb.IsChecked = bool(settings.do_space)
        self.target_cb.SelectedIndex = TARGETS.index(settings.target) \
            if settings.target in TARGETS else 0
        self.align_top_rb.IsChecked = bool(settings.align_top)
        self.align_bottom_rb.IsChecked = not settings.align_top
        # one textbox, two remembered values: level offset / offset from target
        self._offsets = {'level': settings.offset, 'target': settings.target_offset}
        self._offset_key = None
        self.edge_rb.IsChecked = settings.space_mode == 'edge'
        self.center_rb.IsChecked = settings.space_mode == 'center'
        self.equal_rb.IsChecked = settings.center_mode == 'equal'
        self.dynamic_rb.IsChecked = settings.center_mode == 'dynamic'
        self.gap_tb.Text = settings.gap
        self.spacing_tb.Text = settings.spacing
        self.padding_tb.Text = settings.padding
        self.multi_rows_cb.IsChecked = bool(settings.multi_rows)
        self.continuous_cb.IsChecked = bool(settings.continuous)
        self.insulation_cb.IsChecked = bool(settings.insulation)
        self.report_cb.IsChecked = bool(settings.report)
        self.fittings_cb.IsChecked = bool(settings.with_fittings)
        self.trapeze_path = find_trapeze_script()
        self.trapeze_cb.IsChecked = bool(settings.run_trapeze) and bool(self.trapeze_path)
        if not self.trapeze_path:
            self.trapeze_cb.IsEnabled = False
            self.trapeze_cb.ToolTip = 'Place Trapeze button not found in this extension.'
        else:
            self.trapeze_cb.ToolTip = ('After the pipes are moved, they are selected and Place '
                                       'Trapeze runs on them (its own options window opens).')

        for ctrl in (self.mode_elev_cb, self.mode_space_cb):
            ctrl.Checked += self.refresh
            ctrl.Unchecked += self.refresh
        for ctrl in (self.edge_rb, self.center_rb, self.equal_rb, self.dynamic_rb,
                     self.align_top_rb, self.align_bottom_rb):
            ctrl.Checked += self.refresh
        self.target_cb.SelectionChanged += self.refresh
        self.configure_btn.Click += self.on_configure
        self.ok_btn.Click += self.on_ok
        self.cancel_btn.Click += lambda s, e: self.Close()
        self.refresh()

    def refresh(self, *args):
        self.elev_group.IsEnabled = bool(self.mode_elev_cb.IsChecked)
        self.space_group.IsEnabled = bool(self.mode_space_cb.IsChecked)
        key = 'level' if self.target_cb.SelectedIndex == TARGETS.index('Offset') else 'target'
        if key != self._offset_key:
            if self._offset_key is not None:
                self._offsets[self._offset_key] = self.offset_tb.Text
            self._offset_key = key
            self.offset_tb.Text = self._offsets[key]
        if key == 'level':
            self.offset_lbl.Text = 'Elevation:'
            self.offset_hint.Text = u'  = %s' % (
                TOP_PARAM if self.align_top_rb.IsChecked else BOTTOM_PARAM)
        else:
            self.offset_lbl.Text = 'Offset:'
            self.offset_hint.Text = '  from target (+ up / - down)'
        center = bool(self.center_rb.IsChecked)
        self.gap_tb.IsEnabled = not center
        self.equal_rb.IsEnabled = self.dynamic_rb.IsEnabled = center
        dyn = center and bool(self.dynamic_rb.IsChecked)
        self.spacing_tb.IsEnabled = center and not dyn
        self.padding_tb.IsEnabled = self.configure_btn.IsEnabled = dyn
        self.rounding_cb.IsEnabled = (not center) or dyn

    def on_configure(self, sender, args):
        win = GridWindow(self.grid_obj)
        win.ShowDialog()
        if win.result is not None:
            self.grid_obj = win.result

    def _error(self, msg):
        self.error_tb.Text = msg
        self.error_tb.Visibility = Visibility.Visible

    def on_ok(self, sender, args):
        s = self.s
        s.do_elev = bool(self.mode_elev_cb.IsChecked)
        s.do_space = bool(self.mode_space_cb.IsChecked)
        if not (s.do_elev or s.do_space):
            return self._error('Tick Apply Elevation Alignment, Apply Run Spacing, or both.')
        s.target = TARGETS[max(0, self.target_cb.SelectedIndex)]
        s.align_top = bool(self.align_top_rb.IsChecked)
        self._offsets[self._offset_key] = self.offset_tb.Text
        s.offset = self._offsets['level']
        s.target_offset = self._offsets['target']
        s.space_mode = 'center' if self.center_rb.IsChecked else 'edge'
        s.center_mode = 'dynamic' if self.dynamic_rb.IsChecked else 'equal'
        s.gap = self.gap_tb.Text
        s.spacing = self.spacing_tb.Text
        s.padding = self.padding_tb.Text
        s.rounding = ROUNDING_OPTIONS[max(0, self.rounding_cb.SelectedIndex)][1]
        s.multi_rows = bool(self.multi_rows_cb.IsChecked)
        s.continuous = bool(self.continuous_cb.IsChecked)
        s.insulation = bool(self.insulation_cb.IsChecked)
        s.report = bool(self.report_cb.IsChecked)
        s.with_fittings = bool(self.fittings_cb.IsChecked)
        s.run_trapeze = bool(self.trapeze_cb.IsChecked) and bool(self.trapeze_path)
        s.grid_obj = self.grid_obj

        # validate the fields that apply
        checks = []
        if s.do_elev:
            if s.target == 'Offset':
                checks.append(('Elevation', 'offset', None))
            else:
                checks.append(('Offset', 'target_offset', None))
        if s.do_space:
            if s.space_mode == 'edge':
                checks.append(('Gap', 'gap', 0.0))
            elif s.center_mode == 'equal':
                checks.append(('Spacing', 'spacing', 1e-9))
            else:
                checks.append(('Padding', 'padding', 0.0))
        for label, attr, minimum in checks:
            try:
                v = parse_inches(getattr(s, attr))
            except ValueError:
                return self._error(u'%s: enter a length such as 1 1/2" or 0\' 6".' % label)
            if minimum is not None and v < minimum:
                return self._error(u'%s must be %s.' % (
                    label, 'greater than zero' if minimum > 0 else 'zero or more'))
        self.accepted = True
        self.Close()


# ======================================================================
# Picking
# ======================================================================
def _pick(func, *args):
    try:
        return func(*args)
    except OperationCanceledException:
        raise CancelledByUser()


LAST_PICK = {'picked': 0, 'skipped': [], 'was_stationary': 0}
LAST_PASS = {'parts': []}    # pipe straights of the last pass (for Place Trapeze)


# ======================================================================
# Hand-off to the Place Trapeze button
# ======================================================================
TRAPEZE_BUTTON = 'Place Trapeze.pushbutton'


def find_trapeze_script():
    """script.py of the Place Trapeze button in this extension, or None."""
    root = _here
    while root and not root.lower().endswith('.extension'):
        parent = os.path.dirname(root)
        if parent == root:
            return None
        root = parent
    if not root:
        return None
    for dirpath, dirnames, filenames in os.walk(root):
        if os.path.basename(dirpath) == TRAPEZE_BUTTON and 'script.py' in filenames:
            return os.path.join(dirpath, 'script.py')
    return None


def run_trapeze(parts):
    """Select the pipes and run Place Trapeze on them as if its button was clicked."""
    path = find_trapeze_script()
    if not path:
        forms.alert('Place Trapeze button not found in this extension.',
                    title='Spacing and Alignment')
        return
    ids = List[ElementId]()
    seen = set()
    for p in parts:
        try:
            if p is None or not p.IsValidObject or str(p.Id) in seen:
                continue
        except Exception:
            continue
        seen.add(str(p.Id))
        ids.Add(p.Id)
    if not ids.Count:
        return
    uidoc.Selection.SetElementIds(ids)
    folder = os.path.dirname(path)
    ext_lib = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(folder))), 'lib')
    for d in (folder, ext_lib):
        if os.path.isdir(d) and d not in sys.path:
            sys.path.insert(0, d)
    import codecs
    with codecs.open(path, 'r', 'utf-8') as f:
        code = f.read()
    g = {'__name__': '__main__', '__file__': path, '__shiftclick__': False,
         '__builtins__': __builtins__}
    try:
        exec(compile(code, path, 'exec'), g)
    except SystemExit:
        pass    # Place Trapeze was cancelled or stopped with a message
    except Exception as ex:
        forms.alert(u'Place Trapeze failed:\n%s' % ex, title='Spacing and Alignment')


def pick_stationary():
    ref = _pick(uidoc.Selection.PickObject, ObjectType.Element,
                FabPartFilter(doc, straights_only=True),
                'Select the STATIONARY run (a fabrication straight or its insulation). '
                'ESC to stop.')
    part = resolve_fab(doc.GetElement(ref), doc)
    if not is_fab_straight(part):
        raise ValueError('The stationary selection must be a fabrication straight.')
    return part


PRESELECTED = {'ids': []}   # element ids selected before the button was clicked


def take_preselection():
    """Remember the current selection (fabrication parts, fittings or their
    insulation) so the first pass uses it instead of prompting."""
    ids = []
    for i in uidoc.Selection.GetElementIds():
        if resolve_fab(doc.GetElement(i), doc) is not None:
            ids.append(i)
    PRESELECTED['ids'] = ids
    return len(ids)


def pick_movers(exclude_id=None, prompt=None):
    """Parts to move: the preselection (first pass only), else picked by
    clicking or dragging a window. Picking hosted insulation selects its pipe;
    picking both the pipe and its insulation counts once."""
    from_presel = bool(PRESELECTED['ids'])
    if from_presel:
        elems = [doc.GetElement(i) for i in PRESELECTED['ids']]
        PRESELECTED['ids'] = []
    else:
        refs = _pick(uidoc.Selection.PickObjects, ObjectType.Element, FabPartFilter(doc),
                     prompt or 'Select the pipe and fittings to align - click, or drag a '
                               'window (pipe, fittings or insulation) - then click Finish.')
        elems = [doc.GetElement(r) for r in refs]
    elems = [e for e in elems if e is not None]
    parts, seen = [], set()
    LAST_PICK['picked'] = len(elems)
    LAST_PICK['skipped'] = []
    LAST_PICK['was_stationary'] = 0
    for el in elems:
        part = resolve_fab(el, doc)
        if part is None:
            try:
                cat = el.Category.Name if el.Category else el.GetType().Name
            except Exception:
                cat = '?'
            LAST_PICK['skipped'].append(u'Id %s (%s)' % (el.Id, cat))
            continue
        key = str(part.Id)
        if exclude_id is not None and part.Id == exclude_id:
            if not from_presel:     # a preselection may include it: just skip it
                LAST_PICK['was_stationary'] += 1
            continue
        if key in seen:
            continue
        seen.add(key)
        parts.append(part)
    if from_presel and exclude_id is not None and parts:
        # the preselection may hold the rest of the stationary run: leave the
        # parts connected to the stationary straight where they are
        st = doc.GetElement(exclude_id)
        for comp in cluster_parts(parts + [st]):
            if any(p.Id == exclude_id for p in comp):
                drop = set(str(p.Id) for p in comp)
                parts = [p for p in parts if str(p.Id) not in drop]
                break
    return parts


def pick_edge_z():
    ref = _pick(uidoc.Selection.PickObject, ObjectType.Edge,
                'Select the target EDGE (e.g. underside of a beam in a section view).')
    if ref.GlobalPoint is not None:
        return ref.GlobalPoint.Z
    el = doc.GetElement(ref)
    edge = el.GetGeometryObjectFromReference(ref)
    crv = edge.AsCurve()
    return max(crv.GetEndPoint(0).Z, crv.GetEndPoint(1).Z)


def pick_ref_plane_z():
    ref = _pick(uidoc.Selection.PickObject, ObjectType.Element, RefPlaneFilter(),
                'Select the target horizontal REFERENCE PLANE.')
    plane = doc.GetElement(ref)
    if abs(plane.Normal.Z) < 0.999:
        raise ValueError('The reference plane must be horizontal '
                         '(pick it in a section or elevation view).')
    return plane.BubbleEnd.Z


# ======================================================================
# One alignment pass
# ======================================================================
def _check_runs(stationary, runs, need_horizontal):
    problems = []
    for r in runs + ([stationary] if stationary else []):
        if ops.is_vertical(r):
            problems.append(u'Vertical runs are not supported: %s' % r)
        elif need_horizontal and not ops.is_horizontal(r):
            problems.append(u'Elevation alignment needs horizontal runs: %s' % r)
    if stationary is not None:
        for r in runs:
            if not ops.is_parallel(stationary, r):
                problems.append(u'Not parallel to the stationary run: %s' % r)
    elif runs:
        for r in runs[1:]:
            if not ops.is_parallel(runs[0], r):
                problems.append(u'Selected runs are not parallel: %s' % r)
    if problems:
        raise ValueError(u'All selected runs must be parallel.\n\n' + u'\n'.join(problems[:10]))


def _size_notes(runs):
    fallback = [r for r in runs if r.size_source in ('parameter', 'connector')]
    if not fallback:
        return []
    return [u'%d run(s) had a size not found in the spacing grid; their own outside '
            u'diameter was used (e.g. %s).' % (len(fallback), fallback[0])]


def _apply(moves, title):
    """Move runs in one transaction, then check each run really moved.
    Returns warning lines."""
    moves = [(r, d) for r, d in moves if d.GetLength() > ops.MOVE_TOL]
    for r, d in moves:
        r.note = u'requested move (in): x %.3f, y %.3f, z %.3f' % (d.X * 12, d.Y * 12, d.Z * 12)
    if not moves:
        return []
    with revit.Transaction(title, doc=doc):
        _, failed = move_runs(doc, moves)
    out = [u'Could not move %s: %s' % (r, ex) for r, ex in failed]
    failed_runs = set(id(r) for r, _ in failed)
    for r, d in moves:
        if id(r) in failed_runs:
            r.note += u' | FAILED'
            continue
        now = current_mid(r)
        if now is None:
            continue
        exp = (r.start_mid[0] + d.X, r.start_mid[1] + d.Y, r.start_mid[2] + d.Z)
        err = max(abs(now[i] - exp[i]) for i in range(3))
        if err > 1.0 / 12 / 32:  # more than 1/32"
            why = move_blockers(r) or [u'Revit did not apply the move']
            r.note += u' | NOT MOVED as expected (off by %.3f in): %s' % (err * 12, u'; '.join(why))
            out.append(u'%s did not move as expected: %s.' % (r, u'; '.join(why)))
        else:
            r.note += u' | moved OK'
    return out


def _report(s, stationary, runs, dz, warnings):
    """Detailed per-run report in the pyRevit output window."""
    output = script.get_output()
    output.print_md('## Spacing and Alignment report')
    output.print_md('Picked %d element(s); %d not fabrication parts/insulation: %s' % (
        LAST_PICK['picked'], len(LAST_PICK['skipped']),
        ', '.join(LAST_PICK['skipped']) or '-'))
    if stationary is not None:
        output.print_md('**Stationary (reference, not moved):** %s - Size %s, insulation %.3f in'
                        % (stationary, getattr(stationary.straight, 'Size', '?'),
                           stationary.insulation * 12))
    rows = []
    for r in runs:
        try:
            size = r.straight.Size
        except Exception:
            size = '?'
        top_p = end_elevation(r, True)
        bot_p = end_elevation(r, False)
        rows.append([
            ', '.join(str(p.Id) for p in r.parts), size,
            '%.3f' % (r.insulation * 12),
            '-' if top_p is None else format_inches(top_p * 12),
            '-' if bot_p is None else format_inches(bot_p * 12),
            '%.3f' % (dz.get(r, 0.0) * 12), r.note or 'no move needed'])
    output.print_table(rows, columns=['Part Ids', 'Size', 'Insul (in)',
                                      'Upper End Top (after)', 'Lower End Bottom (after)',
                                      'dZ (in)', 'Result'])
    for w in warnings:
        output.print_md('- %s' % w)


def build_stationary(part, s):
    runs, _ = build_runs([part], s.grid_obj, s.insulation)
    if not runs:
        raise ValueError('The stationary part has no usable straight geometry.')
    return runs[0]


def do_pass(s):
    """One alignment pass: elevation and/or spacing, applied as one undo step."""
    LAST_PASS['parts'] = []
    need_stationary = s.do_space or (s.do_elev and s.target == 'Run')
    stationary = None
    if need_stationary:
        st_part = pick_stationary()
        parts = pick_movers(st_part.Id)
        stationary = build_stationary(st_part, s)
    else:
        parts = pick_movers()
    exclude = [str(stationary.straight.Id)] if stationary is not None else []
    runs, warnings = build_runs(parts, s.grid_obj, s.insulation,
                                with_fittings=s.with_fittings, exclude_keys=exclude)
    if LAST_PICK['was_stationary']:
        warnings.append(u'%d of your selections were the stationary run itself (the '
                        u'first pick, or its insulation). The stationary run is the '
                        u'reference and never moves: %s.' % (LAST_PICK['was_stationary'],
                                                             stationary))
    if not runs:
        return warnings
    _check_runs(stationary, runs, need_horizontal=s.do_elev)

    dz, dl, axis = {}, {}, (0.0, 0.0, 0.0)

    # ---- elevation
    if s.do_elev:
        align_top = s.align_top
        if s.target == 'Offset':
            # Set Upper End Top / Lower End Bottom Elevation to the value.
            # Those parameters exclude insulation, so with Include Insulation
            # ticked the outside of the insulation is placed at the value.
            pname = TOP_PARAM if align_top else BOTTOM_PARAM
            target = s.ft('offset')
            missing = []
            for r in runs:
                cur = end_elevation(r, align_top)
                if cur is None:
                    missing.append(r)
                    continue
                ins = r.insulation if s.insulation else 0.0
                param_target = target - ins if align_top else target + ins
                dz[r] = param_target - cur
            if missing:
                warnings.append(u'%d run(s) have no "%s" parameter; their elevation '
                                u'was not changed (e.g. %s).' % (len(missing), pname, missing[0]))
        else:
            toff = s.ft('target_offset')
            if s.target == 'Run':
                dz = ops.elevation_to_run(stationary, runs, align_top, s.multi_rows, toff)
            elif s.target == 'Edge':
                dz = ops.elevation_to_z(runs, pick_edge_z() + toff, align_top)
            else:
                dz = ops.elevation_to_z(runs, pick_ref_plane_z() + toff, align_top)
        for r, d in dz.items():
            ops.shift_z(r, d)  # spacing rows use the new elevations

    # ---- spacing
    if s.do_space:
        n = ops.lateral_axis(stationary.direction)
        for r in [stationary] + runs:
            r.set_lateral_axis(n)
        rounding = s.rounding * FT
        if s.space_mode == 'edge':
            fn = ops.make_spacing_fn('edge', s.ft('gap'), rounding)
        elif s.center_mode == 'equal':
            fn = ops.make_spacing_fn('equal', s.ft('spacing'))
        else:
            fn = ops.make_spacing_fn('dynamic', s.ft('padding'), rounding)
            warnings += _size_notes([stationary] + runs)
        dl, stacked, axis = ops.spacing_deltas(stationary, runs, fn, s.multi_rows)
        if stacked:
            warnings.append(u'%d run(s) directly above/below the stationary run were '
                            u'not spaced (stacked runs).' % len(stacked))

    moves = []
    for r in runs:
        lat = dl.get(r, 0.0)
        moves.append((r, XYZ(axis[0] * lat, axis[1] * lat, dz.get(r, 0.0))))
    title = ' + '.join(t for t, on in (('Elevation Alignment', s.do_elev),
                                       ('Run Spacing', s.do_space)) if on)
    warnings += _apply(moves, title)
    pipes = [stationary.straight] if stationary is not None else []
    for r in runs:
        pipes += [p for p in r.parts if is_fab_straight(p)]
    LAST_PASS['parts'] = pipes
    if s.report:
        _report(s, stationary, runs, dz, warnings)
    return warnings


def run_command(s):
    """Run one pass, or keep going until ESC with Continuous Alignment."""
    while True:
        try:
            warnings = do_pass(s)
        except CancelledByUser:
            return
        except ValueError as ex:
            forms.alert(u'%s' % ex, title='Spacing and Alignment')
            warnings = None
        except Exception as ex:  # Revit API failure: report and stop this command
            forms.alert(u'Alignment failed:\n%s' % ex, title='Spacing and Alignment')
            return
        if warnings:
            forms.alert(u'\n'.join(warnings), title='Spacing and Alignment')
        if warnings is not None and s.run_trapeze and LAST_PASS['parts']:
            run_trapeze(LAST_PASS['parts'])
            LAST_PASS['parts'] = []
        if not s.continuous:
            return


# ======================================================================
def main():
    if doc is None or doc.IsFamilyDocument:
        forms.alert('Open a project document first.', exitscript=True)
    settings = Settings()
    take_preselection()
    while True:  # dialog reappears after each pass until Cancel
        win = MainWindow(settings)
        n = len(PRESELECTED['ids'])
        if n:
            win.presel_tb.Text = (u'%d preselected part(s) will be used as the runs to move. '
                                  u'Pick the stationary run when asked.' % n)
            win.presel_tb.Visibility = Visibility.Visible
        win.ShowDialog()
        if not win.accepted:
            break
        settings.save()
        run_command(settings)


main()
