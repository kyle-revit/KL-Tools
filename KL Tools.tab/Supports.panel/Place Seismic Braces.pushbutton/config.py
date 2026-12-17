# -*- coding: utf-8 -*-
"""Seismic Brace Settings (Shift+Click Place Seismic Braces): the project's
bracing rule set.

Saved in the Revit model (one rule set per project). Export / Import as a
.json file to reuse on other projects.
"""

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
from System.Data import DataTable
from System.Windows import Visibility

from pyrevit import forms, revit

from seismic import model, rules, store

doc = revit.doc
SEP = u' : '


class SettingsWindow(forms.WPFWindow):
    def __init__(self, settings, saved):
        forms.WPFWindow.__init__(self, os.path.join(_here, 'SettingsWindow.xaml'))
        self.saved = False
        self.status_tb.Text = (u'Rule set saved in this project.' if saved else
                               u'No rule set saved in this project yet - showing placeholder '
                               u'defaults. Replace the spacing values with the manufacturer\'s.')
        self.families = [f + SEP + t for f, t in model.generic_model_families(doc)]
        for cb in (self.t_family_cb, self.l_family_cb):
            for f in self.families:
                cb.Items.Add(f)
        for cb in (self.t_axis_cb, self.l_axis_cb):
            for a in rules.ARM_AXES:
                cb.Items.Add(a)
        self.table = DataTable()
        for k, _ in rules.TABLE_COLUMNS:
            self.table.Columns.Add(k)
        self.table_dg.ItemsSource = self.table.DefaultView
        self.load(settings)
        self.save_btn.Click += self.on_save
        self.cancel_btn.Click += lambda a, b: self.Close()
        self.import_btn.Click += self.on_import
        self.export_btn.Click += self.on_export
        self.reset_btn.Click += lambda a, b: self.load(rules.merged(None))

    # ------------------------------------------------------------------
    def _pick_family(self, cb, fam, typ):
        want = fam + SEP + typ
        if want not in self.families:
            cb.Items.Add(want + u'  (not loaded)')
            cb.SelectedIndex = cb.Items.Count - 1
        else:
            cb.SelectedIndex = list(cb.Items).index(want)

    def load(self, s):
        self._pick_family(self.t_family_cb, s['transverse_family'], s['transverse_type'])
        self._pick_family(self.l_family_cb, s['longitudinal_family'], s['longitudinal_type'])
        self.t_axis_cb.SelectedIndex = rules.ARM_AXES.index(s['transverse_arm_axis'])
        self.l_axis_cb.SelectedIndex = rules.ARM_AXES.index(s['longitudinal_arm_axis'])
        self.angle_tb.Text = u'%s' % s['brace_angle']
        self.min_rod_tb.Text = s['min_rod_length']
        self.min_run_tb.Text = s['min_run_length']
        self.share_cb.IsChecked = bool(s['shared_brace'])
        self.share_tb.Text = s['shared_max_from_turn']
        self.slide_tb.Text = s['max_slide']
        self.clear_tb.Text = s['clearance']
        self.depth_tb.Text = s['default_slab_depth']
        self.exist_tb.Text = s['existing_tolerance']
        self.ins_cb.IsChecked = bool(s['include_insulation'])
        self.prefix_tb.Text = s.get('hanger_prefix', u'Hanger_')
        self.aoi_elong_cb.IsChecked = bool(s['aoi_elongated'])
        self.aoi_par_cb.IsChecked = bool(s['aoi_parallel'])
        self.aoi_perp_cb.IsChecked = bool(s['aoi_perpendicular'])
        self.aoi_dia_tb.Text = s['aoi_diameter']
        self.aoi_h_tb.Text = s['aoi_height']
        self.table.Rows.Clear()
        for row in s['table']:
            self.table.Rows.Add(*[row.get(k, u'') for k, _ in rules.TABLE_COLUMNS])

    def _family(self, cb):
        text = (u'%s' % cb.SelectedItem).replace(u'  (not loaded)', u'')
        fam, _, typ = text.partition(SEP)
        return fam, typ

    def collect(self):
        self.table_dg.CommitEdit()
        self.table_dg.CommitEdit()
        rows = []
        for r in self.table.Rows:
            if str(r.RowState) == 'Deleted':
                continue
            vals = dict((k, u'' if r[k] is None or str(r[k]) == '' else (u'%s' % r[k]).strip())
                        for k, _ in rules.TABLE_COLUMNS)
            if any(vals[k] for k, _ in rules.TABLE_COLUMNS[1:]):
                rows.append(vals)
        tf, tt = self._family(self.t_family_cb)
        lf, lt = self._family(self.l_family_cb)
        s = rules.merged({
            'transverse_family': tf, 'transverse_type': tt,
            'longitudinal_family': lf, 'longitudinal_type': lt,
            'transverse_arm_axis': self.t_axis_cb.SelectedItem,
            'longitudinal_arm_axis': self.l_axis_cb.SelectedItem,
            'brace_angle': self.angle_tb.Text.strip(),
            'min_rod_length': self.min_rod_tb.Text, 'min_run_length': self.min_run_tb.Text,
            'shared_brace': bool(self.share_cb.IsChecked),
            'shared_max_from_turn': self.share_tb.Text,
            'max_slide': self.slide_tb.Text, 'clearance': self.clear_tb.Text,
            'default_slab_depth': self.depth_tb.Text,
            'existing_tolerance': self.exist_tb.Text,
            'include_insulation': bool(self.ins_cb.IsChecked),
            'hanger_prefix': self.prefix_tb.Text.strip(),
            'aoi_elongated': bool(self.aoi_elong_cb.IsChecked),
            'aoi_parallel': bool(self.aoi_par_cb.IsChecked),
            'aoi_perpendicular': bool(self.aoi_perp_cb.IsChecked),
            'aoi_diameter': self.aoi_dia_tb.Text, 'aoi_height': self.aoi_h_tb.Text,
            'table': rows,
        })
        return rules.validate(s)

    def _error(self, msg):
        self.error_tb.Text = msg
        self.error_tb.Visibility = Visibility.Visible

    # ------------------------------------------------------------------
    def on_save(self, sender, args):
        try:
            s = self.collect()
        except ValueError as ex:
            return self._error(u'%s' % ex)
        try:
            store.save(doc, s)
        except Exception as ex:
            return self._error(u'Could not save to the project: %s' % ex)
        self.saved = True
        self.Close()

    def on_export(self, sender, args):
        try:
            s = self.collect()
        except ValueError as ex:
            return self._error(u'%s' % ex)
        path = forms.save_file(file_ext='json', default_name='seismic_brace_rules')
        if path:
            store.export_file(path, s)

    def on_import(self, sender, args):
        path = forms.pick_file(file_ext='json')
        if not path:
            return
        try:
            self.load(store.import_file(path))
        except Exception as ex:
            self._error(u'Could not import %s:\n%s' % (path, ex))


if doc is None or doc.IsFamilyDocument:
    forms.alert('Open a project first.', exitscript=True)
_settings, _saved = store.load(doc)
_win = SettingsWindow(_settings, _saved)
_win.ShowDialog()
if _win.saved:
    try:
        forms.toast('Seismic brace rules saved to this project.', title='Seismic Brace Settings')
    except Exception:
        pass
