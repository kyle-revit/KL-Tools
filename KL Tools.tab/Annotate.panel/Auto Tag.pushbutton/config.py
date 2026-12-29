# -*- coding: utf-8 -*-
"""Shift+Click: Auto Tag settings - tag per category, tag per family / type,
leader defaults. Saved in %APPDATA%\\pyRevit\\KL Tools (per user, all projects)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clr
for _asm in ("PresentationCore", "PresentationFramework", "WindowsBase",
             "System.Data.Common", "System.Data"):
    try:
        clr.AddReference(_asm)
    except Exception:
        pass

from System.Data import DataTable

from pyrevit import forms, revit

import autotag_layout as L
import autotag_revit as A

doc = revit.doc
NONE = u"(none)"


class SettingsWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, os.path.join(HERE, "SettingsWindow.xaml"))
        self.s = A.load_settings()
        self.symbols = A.tag_symbols(doc)
        self.cats = A.taggable_categories(doc, self.symbols)          # [(name, key)]
        # categories in the settings but without tags loaded here still show
        known = set(k for _, k in self.cats)
        for key in self.s.get("categories", {}):
            if key not in known:
                self.cats.append((key + u"  (no tags loaded)", key))
        self.cats.sort()
        self.key_of = dict((n, k) for n, k in self.cats)
        self.name_of = dict((k, n) for n, k in self.cats)
        self.current = None
        self.loading = False

        self.cat_lb.SelectionChanged += self.cat_changed
        self.tag_cb.SelectionChanged += self.cat_edit
        self.on_cb.Checked += self.cat_edit
        self.on_cb.Unchecked += self.cat_edit
        self.fill_cat_list()
        if self.cats:
            self.cat_lb.SelectedIndex = 0

        self.rcat_cb.ItemsSource = [n for n, _ in self.cats]
        self.rcat_cb.SelectionChanged += self.rcat_changed
        self.rfam_cb.SelectionChanged += self.rfam_changed
        self.fill_rules()

        self.leader_cb.ItemsSource = L.LEADER_MODES
        self.leader_cb.SelectedItem = self.s.get("leader", L.LEADER_NEEDED)
        self.maxlen_tb.Text = u"%g" % float(self.s.get("max_leader_in", 1.0))
        self.gap_tb.Text = u"%g" % float(self.s.get("gap_in", 0.0625))
        self.avoid_cb.IsChecked = bool(self.s.get("avoid_model", True))
        self.status_tb.Text = u"Settings file: %s" % A.settings_path()

    # ---------------- categories
    def fill_cat_list(self):
        sel = self.cat_lb.SelectedIndex
        items = []
        for name, key in self.cats:
            has = (self.s.get("categories", {}).get(key) or {}).get("tag")
            items.append((u"\u2713 " if has else u"    ") + name)
        self.loading = True
        self.cat_lb.ItemsSource = items
        self.cat_lb.SelectedIndex = sel
        self.loading = False

    def cat_changed(self, sender, args):
        if self.loading or self.cat_lb.SelectedIndex < 0:
            return
        name, key = self.cats[self.cat_lb.SelectedIndex]
        self.current = key
        c = self.s.setdefault("categories", {}).get(key) or {}
        opts = sorted(A.tag_options(doc, key, self.symbols).keys())
        tag = c.get("tag") or u""
        if tag and tag not in opts:
            opts = [tag] + opts
        self.loading = True
        self.cat_title.Text = name
        self.tag_cb.ItemsSource = [NONE] + opts
        self.tag_cb.SelectedItem = tag if tag else NONE
        self.on_cb.IsChecked = bool(c.get("on", True))
        self.loading = False

    def cat_edit(self, sender, args):
        if self.loading or self.current is None:
            return
        tag = str(self.tag_cb.SelectedItem) if self.tag_cb.SelectedItem else NONE
        cats = self.s.setdefault("categories", {})
        if tag == NONE:
            cats.pop(self.current, None)
        else:
            cats[self.current] = {"tag": tag, "on": bool(self.on_cb.IsChecked)}
        self.fill_cat_list()

    # ---------------- family / type rules
    def fill_rules(self):
        t = DataTable()
        for c in ("Category", "Family", "Type", "Tag"):
            t.Columns.Add(c)
        for o in self.s.get("overrides", []):
            t.Rows.Add(self.name_of.get(o.get("category"), o.get("category", u"")),
                       o.get("family", u""), o.get("type") or A.ANY_TYPE, o.get("tag", u""))
        self.rules_lv.ItemsSource = t.DefaultView

    def rcat_changed(self, sender, args):
        if self.rcat_cb.SelectedItem is None:
            return
        key = self.key_of[str(self.rcat_cb.SelectedItem)]
        self.fams = A.families_in_category(doc, key)
        self.rfam_cb.ItemsSource = sorted(self.fams.keys())
        self.rtype_cb.ItemsSource = []
        self.rtag_cb.ItemsSource = sorted(A.tag_options(doc, key, self.symbols).keys())

    def rfam_changed(self, sender, args):
        if self.rfam_cb.SelectedItem is None:
            return
        self.rtype_cb.ItemsSource = [A.ANY_TYPE] + self.fams.get(str(self.rfam_cb.SelectedItem), [])
        self.rtype_cb.SelectedIndex = 0

    def add_rule_click(self, sender, args):
        if None in (self.rcat_cb.SelectedItem, self.rfam_cb.SelectedItem, self.rtag_cb.SelectedItem):
            self.status_tb.Text = u"Pick a category, family and tag first."
            return
        typ = str(self.rtype_cb.SelectedItem) if self.rtype_cb.SelectedItem else A.ANY_TYPE
        rule = {"category": self.key_of[str(self.rcat_cb.SelectedItem)],
                "family": str(self.rfam_cb.SelectedItem),
                "type": u"" if typ == A.ANY_TYPE else typ,
                "tag": str(self.rtag_cb.SelectedItem)}
        rules = [o for o in self.s.get("overrides", [])
                 if not (o.get("category") == rule["category"] and o.get("family") == rule["family"]
                         and (o.get("type") or u"") == rule["type"])]
        rules.append(rule)
        self.s["overrides"] = rules
        self.fill_rules()
        self.status_tb.Text = u"Rule added: %s / %s -> %s" % (rule["family"], typ, rule["tag"])

    def remove_rule_click(self, sender, args):
        i = self.rules_lv.SelectedIndex
        if i < 0:
            return
        rules = list(self.s.get("overrides", []))
        del rules[i]
        self.s["overrides"] = rules
        self.fill_rules()

    # ---------------- buttons
    def save_click(self, sender, args):
        try:
            mx = float(self.maxlen_tb.Text.strip())
            gp = float(self.gap_tb.Text.strip())
            if mx < 0 or gp < 0:
                raise ValueError()
        except ValueError:
            self.status_tb.Text = u"Max leader length and clear space must be numbers (paper inches)."
            return
        self.s["leader"] = str(self.leader_cb.SelectedItem)
        self.s["max_leader_in"], self.s["gap_in"] = mx, gp
        self.s["avoid_model"] = bool(self.avoid_cb.IsChecked)
        try:
            A.save_settings(self.s)
        except Exception as ex:
            forms.alert(u"Could not save:\n%s" % ex)
            return
        self.Close()

    def reset_click(self, sender, args):
        if not forms.alert(u"Replace your Auto Tag settings with the defaults that come with KL "
                           u"Tools?\n\nYour current settings are kept as a backup:\n%s.bak"
                           % A.settings_path(), yes=True, no=True):
            return
        try:
            A.reset_settings()
        except Exception as ex:
            forms.alert(u"Could not reset:\n%s" % ex)
            return
        self.reopen = True
        self.Close()

    def cancel_click(self, sender, args):
        self.Close()


while True:
    w = SettingsWindow()
    w.reopen = False
    w.ShowDialog()
    if not w.reopen:
        break
