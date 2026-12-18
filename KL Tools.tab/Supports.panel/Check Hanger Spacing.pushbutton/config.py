# -*- coding: utf-8 -*-
"""Shift+Click: Check Hanger Spacing options - edit or reset the spacing rules,
or clear the issue colors this tool put in the active view."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from pyrevit import forms, revit

import kl_settings
import spacing_rules as S
import spacing_colors as C

RULES_NAME = "hanger_spacing_rules.csv"
RULES_SEED = os.path.join(HERE, RULES_NAME)

doc = revit.doc
EDIT = "Edit spacing rules (opens in Excel)"
SHOW = "Show the current rules"
RESET = "Reset rules to the KL Tools defaults"
CLEAR = "Clear issue colors in this view"

pick = forms.CommandSwitchWindow.show([EDIT, SHOW, RESET, CLEAR],
                                      message="Check Hanger Spacing - settings")
path = kl_settings.user_file(RULES_NAME, RULES_SEED)

if pick == EDIT:
    forms.alert(u"The rules open in Excel. One row per material and size range; the first "
                u"matching row is used.\n\n"
                u"Material: text found in the pipe's fabrication material name\n"
                u"MaxSize_in: largest nominal size the row covers\n"
                u"MaxSpacing_ft: max distance between hangers\n"
                u"EndMax_in: (cast iron) max distance from each joint to a hanger\n"
                u"EachJointOver_ft: (cast iron) pieces longer than this need every joint "
                u"supported\n\nSave the file in Excel, then run the check again.\n\n%s" % path,
                title="Check Hanger Spacing")
    os.startfile(path)

elif pick == SHOW:
    try:
        rules = S.load_rules(path)
        lines = [u"%s up to %s\": %s" % (r["material"] or u"(any)", u"%g" % r["max_size"],
                                         S.describe(r)) for r in rules]
        forms.alert(u"\n".join(lines) + u"\n\nFile: %s" % path, title="Hanger spacing rules")
    except Exception as ex:
        forms.alert(u"Could not read the rules:\n%s" % ex, title="Hanger spacing rules")

elif pick == RESET:
    if forms.alert(u"Replace your spacing rules with the defaults that come with KL Tools?\n\n"
                   u"Your current rules are kept as a backup:\n%s.bak" % path,
                   yes=True, no=True):
        try:
            kl_settings.reset_to_default(RULES_NAME, RULES_SEED)
            forms.alert("Rules reset to the KL Tools defaults.", title="Check Hanger Spacing")
        except Exception as ex:
            forms.alert(u"Could not reset (is the file open in Excel?)\n\n%s" % ex)

elif pick == CLEAR:
    view = doc.ActiveView
    with revit.Transaction("Check Hanger Spacing - clear colors", doc=doc):
        n = C.clear(doc, view)
    forms.alert(u"Cleared the issue colors from %d element(s) in '%s'." % (n, view.Name),
                title="Check Hanger Spacing")
