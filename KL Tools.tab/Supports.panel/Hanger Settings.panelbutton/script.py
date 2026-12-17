# -*- coding: utf-8 -*-
"""Edit the hanger rules used by Place Hangers, with dropdowns for the
'Hanger_' generic model families loaded in this model."""
__author__ = "HDH Plumbing"
__doc__ = ("Edit hanger_settings.csv: pick the hanger family and type from the "
           "Hanger_ generic model families in this model, and set spacing rules.")

import os
import codecs
import csv

import clr
clr.AddReference("PresentationCore")
clr.AddReference("PresentationFramework")
import System.Windows

from pyrevit import revit, DB, forms, script
from hdh_hangers import DROPDOWN_PARAMS, dropdown_options, applicable
import kl_settings

doc = revit.doc
HERE = os.path.dirname(__file__)
XAML = os.path.join(HERE, "settings.xaml")
# Rules live in %APPDATA%\\pyRevit\\KL Tools so extension updates never overwrite them;
# the copy in the Place Hangers button folder only seeds that file the first time.
DEFAULT_FILE = os.path.join(os.path.dirname(HERE), "Place Hangers.pushbutton", "hanger_settings.csv")
SETTINGS_FILE = kl_settings.user_file("hanger_settings.csv", DEFAULT_FILE)
FAMILY_PREFIX = "Hanger_"

COLUMNS = ["ServiceContains", "MaterialContains", "MinSize_in", "MaxSize_in", "Family", "Type",
           "MaxSpacing_ft", "EndDistance_in", "BothEnds", "MinFromJoint_in", "ShortPipe_in",
           "MinHangerGap_in", "ZRef", "SizeParam", "RotateDeg", "RodDiameter", "CableGauge", "Notes"]

# column -> textbox name
TEXT_FIELDS = [("ServiceContains", "svc_tb"), ("MaxSize_in", "max_tb"),
               ("MaxSpacing_ft", "spacing_tb"), ("EndDistance_in", "end_tb"),
               ("MinFromJoint_in", "minjoint_tb"), ("ShortPipe_in", "short_tb"),
               ("MinHangerGap_in", "gap_tb"), ("RotateDeg", "rotate_tb"), ("Notes", "notes_tb")]
NOT_LOADED = "  (not loaded in this model)"

NEW_RULE = {"ServiceContains": "", "MaterialContains": "", "MinSize_in": "0", "MaxSize_in": "99",
            "Family": "", "Type": "", "MaxSpacing_ft": "10", "EndDistance_in": "12",
            "BothEnds": "Yes", "MinFromJoint_in": "3", "ShortPipe_in": "0",
            "MinHangerGap_in": "12", "ZRef": "BOTTOM", "SizeParam": "CP_Hung Object Diameter", "RotateDeg": "0",
            "RodDiameter": "", "CableGauge": "",
            "Notes": "New rule"}


KNOWN_MATERIALS = ["Copper", "Cast Iron"]     # always offered in the Material dropdown


def material_options():
    """'' (any) + known materials + pipe materials in the fabrication configuration."""
    names = []
    try:
        cfg = DB.FabricationConfiguration.GetFabricationConfiguration(doc)
        for mid in cfg.GetAllMaterials(None):
            n = cfg.GetMaterialName(mid) or ""
            try:
                g = cfg.GetMaterialGroup(mid) or ""
            except Exception:
                g = ""
            if n and (not g or "pipe" in g.lower()):
                names.append(n)
    except Exception:
        pass
    out = [""] + KNOWN_MATERIALS
    for n in sorted(set(names)):
        if n not in out:
            out.append(n)
    return out


def ename(e):
    try:
        return DB.Element.Name.__get__(e)
    except Exception:
        return getattr(e, "Name", "")


# ------------------------------------------------------------ model data
def hanger_families():
    """{familyName: [typeNames]} for Generic Model families named Hanger_..."""
    gm = DB.ElementId(DB.BuiltInCategory.OST_GenericModel)
    out = {}
    for fam in DB.FilteredElementCollector(doc).OfClass(DB.Family):
        try:
            if not fam.Name.startswith(FAMILY_PREFIX):
                continue
            if fam.FamilyCategory is None or fam.FamilyCategory.Id != gm:
                continue
            types = sorted(ename(doc.GetElement(i)) for i in fam.GetFamilySymbolIds())
            out[fam.Name] = types
        except Exception:
            pass
    return out


def family_param_names(family_name):
    """Parameter names to offer for SizeParam: from a placed instance if there is one,
    otherwise the type parameters."""
    names = set()
    for fi in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance):
        try:
            if fi.Symbol.FamilyName == family_name:
                for p in fi.Parameters:
                    if not p.IsReadOnly:
                        names.add(p.Definition.Name)
                break
        except Exception:
            pass
    if not names:
        for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
            if s.FamilyName == family_name:
                for p in s.Parameters:
                    names.add(p.Definition.Name)
                break
    return sorted(names)


# ------------------------------------------------------------ csv
def load_rules():
    rows = []
    if os.path.exists(SETTINGS_FILE):
        with codecs.open(SETTINGS_FILE, "r", "utf-8-sig") as f:
            for r in csv.DictReader(f):
                row = dict(NEW_RULE)
                for k, v in r.items():
                    if k:
                        row[str(k).strip()] = (v or "").strip()
                rows.append(row)
    return rows


def save_rules(rows):
    with codecs.open(SETTINGS_FILE, "w", "utf-8-sig") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(COLUMNS)
        for r in rows:
            w.writerow([r.get(c, "") for c in COLUMNS])


def rule_label(i, r):
    who = r.get("ServiceContains") or r.get("MaterialContains") or "(any)"
    if r.get("ServiceContains") and r.get("MaterialContains"):
        who = "{} + {}".format(r["ServiceContains"], r["MaterialContains"])
    fam = r.get("Family") or "?"
    if fam.startswith("HANGER_FAMILY"):
        fam = "-- pick family --"
    extra = r.get("RodDiameter") or r.get("CableGauge") or ""
    if extra:
        extra = "  [" + extra.split(":")[-1].strip() + "]"
    return u"{:>2}. {:<14} up to {:>5}in  {:>6} ft  {}{}".format(
        i + 1, who[:14], r.get("MaxSize_in", ""),
        r.get("MaxSpacing_ft", ""), fam, extra)


# ------------------------------------------------------------ window
class SettingsWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, XAML)
        self.rules = load_rules()
        self.families = hanger_families()
        self.current = -1
        self.busy = False
        self.mat_cb.ItemsSource = material_options()
        for r in self.rules:
            r["MinSize_in"] = "0"     # min size is always 0: smaller sizes are separate rules higher in the list
        self.both_cb.ItemsSource = ["Yes", "No"]
        self.zref_cb.ItemsSource = ["BOTTOM", "CENTER"]
        self.refresh_list(0)
        if self.families:
            self.status("{} Hanger_ families loaded in this model. Settings file: {}".format(
                len(self.families), SETTINGS_FILE))
        else:
            self.status("No generic model families starting with '{}' are loaded in this "
                        "model. Load them, then reopen this window.".format(FAMILY_PREFIX))

    # ---- helpers
    def status(self, text):
        self.status_tb.Text = text

    def refresh_list(self, select_index=None):
        self.busy = True
        self.rule_list.ItemsSource = [rule_label(i, r) for i, r in enumerate(self.rules)]
        self.busy = False
        if select_index is not None and self.rules:
            idx = max(0, min(select_index, len(self.rules) - 1))
            self.busy = True
            self.rule_list.SelectedIndex = idx
            self.busy = False
            self.show_rule(idx)

    def set_family_items(self, family, type_name):
        names = sorted(self.families.keys())
        if family and family not in self.families:
            names = [family + NOT_LOADED] + names
        self.busy = True
        self.fam_cb.ItemsSource = names
        if family:
            self.fam_cb.SelectedItem = family if family in self.families else family + NOT_LOADED
        else:
            self.fam_cb.SelectedIndex = -1
        self.busy = False
        self.set_type_items(family, type_name)

    def set_type_items(self, family, type_name):
        types = list(self.families.get(family, []))
        if type_name and type_name not in types:
            types = [type_name] + types
        self.type_cb.ItemsSource = types
        if type_name:
            self.type_cb.SelectedItem = type_name
        elif types:
            self.type_cb.SelectedIndex = 0
        params = family_param_names(family) if family in self.families else []
        self.sizeparam_cb.ItemsSource = params

    def set_dropdowns(self, family, rod, cable):
        """Rod diameter (Hanger_B) / cable gauge (Hanger_G) option lists for this family."""
        for col, cb, value in (("RodDiameter", self.rod_cb, rod), ("CableGauge", self.cable_cb, cable)):
            d = DROPDOWN_PARAMS[col]
            on = bool(family) and family.startswith(d["prefix"]) and family in self.families
            cb.IsEnabled = on
            if not on:
                cb.ItemsSource = []
                cb.SelectedIndex = -1
                continue
            opts = list(dropdown_options(doc, family, d["param"]))
            if not value:
                value = d["default"]
            if value and value not in opts:
                opts = [value] + opts
            cb.ItemsSource = opts
            if value:
                cb.SelectedItem = value
            else:
                cb.SelectedIndex = -1

    def selected_family(self):
        f = self.fam_cb.SelectedItem
        return str(f).replace(NOT_LOADED, "") if f else ""

    def show_rule(self, idx):
        self.current = idx
        r = self.rules[idx]
        for col, name in TEXT_FIELDS:
            getattr(self, name).Text = r.get(col, "")
        self.mat_cb.Text = r.get("MaterialContains", "")
        fam = r.get("Family", "")
        if fam.startswith("HANGER_FAMILY"):
            fam = ""
        typ = r.get("Type", "")
        if typ.startswith("HANGER_TYPE"):
            typ = ""
        self.set_family_items(fam, typ)
        self.set_dropdowns(fam, r.get("RodDiameter", ""), r.get("CableGauge", ""))
        self.both_cb.SelectedItem = "Yes" if r.get("BothEnds", "").lower() in ("yes", "y", "true", "1") else "No"
        self.zref_cb.SelectedItem = "CENTER" if r.get("ZRef", "").upper() == "CENTER" else "BOTTOM"
        self.sizeparam_cb.Text = r.get("SizeParam", "")

    def commit(self):
        """Copy the editor fields back into the current rule."""
        if self.current < 0 or self.current >= len(self.rules):
            return
        r = self.rules[self.current]
        for col, name in TEXT_FIELDS:
            r[col] = getattr(self, name).Text.strip()
        r["MaterialContains"] = (self.mat_cb.Text or "").strip()
        r["MinSize_in"] = "0"
        r["Family"] = self.selected_family()
        r["Type"] = str(self.type_cb.SelectedItem) if self.type_cb.SelectedItem else ""
        r["BothEnds"] = str(self.both_cb.SelectedItem or "No")
        r["ZRef"] = str(self.zref_cb.SelectedItem or "BOTTOM")
        r["SizeParam"] = (self.sizeparam_cb.Text or "").strip()
        cols = applicable(r["Family"])
        r["RodDiameter"] = str(self.rod_cb.SelectedItem) if ("RodDiameter" in cols and self.rod_cb.SelectedItem) else ""
        r["CableGauge"] = str(self.cable_cb.SelectedItem) if ("CableGauge" in cols and self.cable_cb.SelectedItem) else ""
        if "CableGauge" in cols and not r["CableGauge"]:
            r["CableGauge"] = DROPDOWN_PARAMS["CableGauge"]["default"]

    def check(self):
        problems = []
        for i, r in enumerate(self.rules):
            for col in ("MinSize_in", "MaxSize_in", "MaxSpacing_ft", "EndDistance_in",
                        "MinFromJoint_in", "ShortPipe_in", "MinHangerGap_in", "RotateDeg"):
                try:
                    float(r.get(col) or 0)
                except ValueError:
                    problems.append("Rule {}: '{}' is not a number ({})".format(i + 1, r.get(col), col))
            if not r.get("Family") or r["Family"].startswith("HANGER_FAMILY"):
                problems.append("Rule {}: no hanger family picked".format(i + 1))
            elif r["Family"] not in self.families:
                problems.append("Rule {}: family '{}' isn't loaded in this model".format(i + 1, r["Family"]))
            elif "RodDiameter" in applicable(r["Family"]) and not r.get("RodDiameter"):
                problems.append("Rule {}: no rod diameter picked for {}".format(i + 1, r["Family"]))
        return problems

    def do_save(self):
        self.commit()
        problems = self.check()
        if problems:
            if not forms.alert("Save anyway?\n\n" + "\n".join(problems[:15]) +
                               ("\n..." if len(problems) > 15 else ""), yes=True, no=True):
                return False
        try:
            save_rules(self.rules)
        except Exception as e:
            forms.alert("Could not save (is the file open in Excel?)\n\n{}".format(e))
            return False
        self.refresh_list(self.current)
        self.status("Saved {} rules to {}".format(len(self.rules), SETTINGS_FILE))
        return True

    # ---- events
    def rule_selected(self, sender, args):
        if self.busy or self.rule_list.SelectedIndex < 0:
            return
        new = self.rule_list.SelectedIndex
        if new == self.current:
            return
        self.commit()
        keep = new
        self.refresh_list(None)
        self.busy = True
        self.rule_list.SelectedIndex = keep
        self.busy = False
        self.show_rule(keep)

    def family_changed(self, sender, args):
        if self.busy:
            return
        fam = self.selected_family()
        self.set_type_items(fam, "")
        self.set_dropdowns(fam, "", "")

    def add_click(self, sender, args):
        self.commit()
        self.rules.insert(self.current + 1, dict(NEW_RULE))
        self.refresh_list(self.current + 1)

    def duplicate_click(self, sender, args):
        if self.current < 0:
            return
        self.commit()
        self.rules.insert(self.current + 1, dict(self.rules[self.current]))
        self.refresh_list(self.current + 1)

    def delete_click(self, sender, args):
        if self.current < 0:
            return
        if forms.alert("Delete rule {}?".format(self.current + 1), yes=True, no=True):
            del self.rules[self.current]
            self.current = -1
            self.refresh_list(0)

    def move(self, step):
        i = self.current
        j = i + step
        if i < 0 or j < 0 or j >= len(self.rules):
            return
        self.commit()
        self.rules[i], self.rules[j] = self.rules[j], self.rules[i]
        self.current = -1
        self.refresh_list(j)

    def up_click(self, sender, args):
        self.move(-1)

    def down_click(self, sender, args):
        self.move(1)

    def apply_family(self, only_same):
        self.commit()
        if self.current < 0:
            return
        src = self.rules[self.current]
        n = 0
        for r in self.rules:
            if only_same and (r.get("ServiceContains") != src.get("ServiceContains") or
                              r.get("MaterialContains") != src.get("MaterialContains")):
                continue
            r["Family"], r["Type"] = src["Family"], src["Type"]
            # rod diameter stays per rule (it depends on pipe size); cable gauge is copied
            if "RodDiameter" not in applicable(src["Family"]):
                r["RodDiameter"] = ""
            r["CableGauge"] = src.get("CableGauge", "") if "CableGauge" in applicable(src["Family"]) else ""
            if src.get("SizeParam"):
                r["SizeParam"] = src["SizeParam"]
            n += 1
        cur = self.current
        self.current = -1
        self.refresh_list(cur)
        self.status("Family '{}' / type '{}' applied to {} rules (not saved yet).".format(
            src["Family"], src["Type"], n))

    def apply_all_click(self, sender, args):
        self.apply_family(False)

    def apply_same_click(self, sender, args):
        self.apply_family(True)

    def save_click(self, sender, args):
        self.do_save()

    def save_close_click(self, sender, args):
        if self.do_save():
            self.Close()

    def excel_click(self, sender, args):
        if self.do_save():
            os.startfile(SETTINGS_FILE)
            self.Close()

    def extras_click(self, sender, args):
        show = self.extras_panel.Visibility != System.Windows.Visibility.Visible
        self.extras_panel.Visibility = (System.Windows.Visibility.Visible if show
                                        else System.Windows.Visibility.Collapsed)
        self.extras_btn.Content = u"Extras  \u25BE" if show else u"Extras  \u25B8"

    def reset_click(self, sender, args):
        if not forms.alert("Replace all your hanger rules with the defaults that come with KL Tools?\n\n"
                           "Your current rules are kept as a backup:\n{}.bak".format(SETTINGS_FILE),
                           yes=True, no=True):
            return
        try:
            kl_settings.reset_to_default("hanger_settings.csv", DEFAULT_FILE)
        except Exception as e:
            forms.alert("Could not reset (is the file open in Excel?)\n\n{}".format(e))
            return
        self.rules = load_rules()
        for r in self.rules:
            r["MinSize_in"] = "0"
        self.current = -1
        self.refresh_list(0)
        self.status("Reset to the KL Tools defaults ({} rules). Previous rules saved as {}.bak".format(
            len(self.rules), SETTINGS_FILE))

    def cancel_click(self, sender, args):
        self.Close()


if not os.path.exists(SETTINGS_FILE):
    forms.alert("Settings file not found:\n" + SETTINGS_FILE, exitscript=True)

SettingsWindow().ShowDialog()
