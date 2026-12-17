# -*- coding: utf-8 -*-
"""Shift+click: trapeze settings."""
import os

import clr
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
import System.Windows

from pyrevit import revit, DB, forms
import hdh_trapeze
import kl_settings
from hdh_hangers import dropdown_options

ROD_PARAM = "CP_Rod Diameter Dropdown"
LEAVE = "(leave as family default)"

doc = revit.doc
HERE = os.path.dirname(__file__)
XAML = os.path.join(HERE, "settings.xaml")

NUMBERS = [("SideClearance_in", "clear_tb"), ("MinDistance_in", "min_tb"),
           ("FallbackSpacing_ft", "fallback_tb"), ("HublessJointDistance_in", "hub_tb"),
           ("WidthIncrement_in", "inc_tb"), ("MinFromJoint_in", "offj_tb"), ("RotateDeg", "rot_tb"),
           ("RodOffsetFromEnd_in", "rodoff_tb"), ("MaxFramingShift_in", "shift_tb")]
NOT_LOADED = "  (not loaded in this model)"


def ename(e):
    try:
        return DB.Element.Name.__get__(e)
    except Exception:
        return getattr(e, "Name", "")


def trapeze_families():
    gm = DB.ElementId(DB.BuiltInCategory.OST_GenericModel)
    out = {}
    for fam in DB.FilteredElementCollector(doc).OfClass(DB.Family):
        try:
            if not hdh_trapeze.is_trapeze_family(fam.Name):
                continue
            if fam.FamilyCategory is None or fam.FamilyCategory.Id != gm:
                continue
            out[fam.Name] = sorted(ename(doc.GetElement(i)) for i in fam.GetFamilySymbolIds())
        except Exception:
            pass
    return out


def fmt(v):
    return "{:g}".format(float(v))


class TrapezeSettings(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, XAML)
        self.data = hdh_trapeze.load(HERE)
        self.families = trapeze_families()
        fam = self.data.get("Family", "")
        names = sorted(self.families.keys())
        if fam and fam not in self.families:
            names = [fam + NOT_LOADED] + names
        self.fam_cb.ItemsSource = names
        if fam:
            self.fam_cb.SelectedItem = fam if fam in self.families else fam + NOT_LOADED
        self.fill_types(self.data.get("Type", ""))
        self.fill_rods(self.data.get("RodDiameter", ""))
        for key, name in NUMBERS:
            getattr(self, name).Text = fmt(self.data.get(key, hdh_trapeze.DEFAULTS[key]))
        self.usehanger_ck.IsChecked = bool(self.data.get("UseHangerSpacing", True))
        self.framing_ck.IsChecked = bool(self.data.get("CheckFraming", True))
        if self.families:
            self.status_tb.Text = "{} trapeze families (Hanger_G_Unitstrut...) loaded in this model.".format(
                len(self.families))
        else:
            self.status_tb.Text = ("No generic model families starting with Hanger_G_Unitstrut (or "
                                   "Hanger_G_Unistrut) are loaded. Load one, then reopen.")

    def selected_family(self):
        f = self.fam_cb.SelectedItem
        return str(f).replace(NOT_LOADED, "") if f else ""

    def fill_types(self, keep):
        types = list(self.families.get(self.selected_family(), []))
        if keep and keep not in types:
            types = [keep] + types
        self.type_cb.ItemsSource = types
        if keep:
            self.type_cb.SelectedItem = keep
        elif types:
            self.type_cb.SelectedIndex = 0

    def fill_rods(self, keep):
        fam = self.selected_family()
        opts = list(dropdown_options(doc, fam, ROD_PARAM)) if fam in self.families else []
        if keep and keep not in opts:
            opts = [keep] + opts
        self.rod_cb.ItemsSource = [LEAVE] + opts
        self.rod_cb.SelectedItem = keep if keep else LEAVE

    def family_changed(self, sender, args):
        self.fill_types("")
        self.fill_rods("")

    def extras_click(self, sender, args):
        show = self.extras_panel.Visibility != System.Windows.Visibility.Visible
        self.extras_panel.Visibility = (System.Windows.Visibility.Visible if show
                                        else System.Windows.Visibility.Collapsed)
        self.extras_btn.Content = u"Extras  ▾" if show else u"Extras  ▸"

    def save_click(self, sender, args):
        d = dict(self.data)
        d["Family"] = self.selected_family()
        d["Type"] = str(self.type_cb.SelectedItem) if self.type_cb.SelectedItem else ""
        for key, name in NUMBERS:
            try:
                d[key] = float(getattr(self, name).Text.strip())
            except ValueError:
                forms.alert("'{}' is not a number.".format(getattr(self, name).Text))
                return
        if d["WidthIncrement_in"] <= 0:
            forms.alert("Round width up to must be more than 0.")
            return
        rod = str(self.rod_cb.SelectedItem) if self.rod_cb.SelectedItem else ""
        d["RodDiameter"] = "" if rod == LEAVE else rod
        d["UseHangerSpacing"] = bool(self.usehanger_ck.IsChecked)
        d["CheckFraming"] = bool(self.framing_ck.IsChecked)
        try:
            hdh_trapeze.save(HERE, d)
        except Exception as e:
            forms.alert("Could not save settings:\n{}".format(e))
            return
        self.Close()

    def reset_click(self, sender, args):
        name = hdh_trapeze.SETTINGS_NAME
        path = hdh_trapeze.settings_path(HERE)
        if not forms.alert("Replace your trapeze settings with the defaults that come with KL Tools?\n\n"
                           "Your current settings are kept as a backup:\n{}.bak".format(path),
                           yes=True, no=True):
            return
        try:
            kl_settings.reset_to_default(name, os.path.join(HERE, name))
        except Exception as e:
            forms.alert("Could not reset:\n{}".format(e))
            return
        self.reopen = True     # reopen the window so every field shows the defaults
        self.Close()

    def cancel_click(self, sender, args):
        self.Close()


while True:
    win = TrapezeSettings()
    win.reopen = False
    win.ShowDialog()
    if not win.reopen:
        break
