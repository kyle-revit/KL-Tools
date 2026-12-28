# -*- coding: utf-8 -*-
"""Shared settings for the HDH Place Trapeze tool (script.py + Shift+click config.py)."""
import os
import json
import codecs

import kl_settings

SETTINGS_NAME = "trapeze_settings.json"
FAMILY_PREFIXES = ("Hanger_G_Unitstrut", "Hanger_G_Unistrut", "Hanger_G_Cable_Unistrut")

DEFAULTS = {
    "Family": "",
    "Type": "",
    "SideClearance_in": 3.375,     # outside of pipe (or insulation) to end of trapeze, each side
    "WidthIncrement_in": 2.0,      # CP_Trapeze Width Desired rounded UP to this (2 = even inches)
    "MinDistance_in": 12.0,        # from end of run, branches and elevation offsets
    "UseHangerSpacing": True,      # spacing = hanger rule of the SMALLEST pipe selected
    "FallbackSpacing_ft": 8.0,     # used when no hanger rule matches
    "HublessJointDistance_in": 14.0,  # hubless cast iron: trapeze within this of each side of every joint
    "MinFromJoint_in": 3.0,        # keep trapezes off couplings
    "RotateDeg": 90.0,             # turns the trapeze ACROSS the pipes
    "RodDiameter": "",             # CP_Rod Diameter Dropdown value, e.g. "Hanger_G_Rod_SI : A_3/8\"" ('' = leave)
    "CheckFraming": True,          # slide trapezes so rods clear structural framing
    "RodOffsetFromEnd_in": 1.1875, # rod centre from trapeze end (CP_Rod Left/Right Offset From End)
    "MaxFramingShift_in": 12.0,    # how far a trapeze may slide to clear framing
}


def settings_path(folder):
    """Settings live in the user's folder (%APPDATA%\\pyRevit\\KL Tools) so extension
    updates never overwrite them. The copy in the button folder (`folder`) seeds
    it the first time."""
    return kl_settings.user_file(SETTINGS_NAME, os.path.join(folder, SETTINGS_NAME))


def load(folder):
    data = dict(DEFAULTS)
    p = settings_path(folder)
    if os.path.exists(p):
        try:
            with codecs.open(p, "r", "utf-8-sig") as f:
                data.update(json.load(f))
        except Exception:
            pass
    return data


def save(folder, data):
    with codecs.open(settings_path(folder), "w", "utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)


def is_trapeze_family(name):
    return bool(name) and any(name.startswith(p) for p in FAMILY_PREFIXES)
