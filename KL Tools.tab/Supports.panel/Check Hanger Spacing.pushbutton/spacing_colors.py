# -*- coding: utf-8 -*-
"""Issue colors for Check Hanger Spacing: element overrides in a view, and
remembering which elements were colored so the next run (or Shift+Click >
Clear colors) can reset exactly those - other overrides are left alone."""
import json

from Autodesk.Revit.DB import (
    Color, ElementId, FillPatternElement, FilteredElementCollector,
    OverrideGraphicSettings,
)
from System import Int64
from pyrevit import script

HANGER_COLOR = Color(230, 0, 0)       # hangers with an issue: red
PIPE_COLOR = Color(255, 140, 0)       # pipe with a missing support: orange
CONFIG_KEY = "colored_ids"


def _solid_fill_id(doc):
    for fp in FilteredElementCollector(doc).OfClass(FillPatternElement):
        try:
            if fp.GetFillPattern().IsSolidFill:
                return fp.Id
        except Exception:
            continue
    return None


def make_override(doc, color):
    ogs = OverrideGraphicSettings()
    ogs.SetProjectionLineColor(color)
    ogs.SetCutLineColor(color)
    ogs.SetProjectionLineWeight(6)
    fill = _solid_fill_id(doc)
    if fill is not None:
        ogs.SetSurfaceForegroundPatternId(fill)
        ogs.SetSurfaceForegroundPatternColor(color)
        ogs.SetCutForegroundPatternId(fill)
        ogs.SetCutForegroundPatternColor(color)
    return ogs


def _eid(v):
    return ElementId(Int64(int(v)))


def _load():
    cfg = script.get_config()
    try:
        return cfg, json.loads(cfg.get_option(CONFIG_KEY, "{}") or "{}")
    except Exception:
        return cfg, {}


def _save(cfg, data):
    setattr(cfg, CONFIG_KEY, json.dumps(data))
    script.save_config()


def clear(doc, view):
    """Reset the overrides this tool set in `view` last time. Call inside a
    transaction. Returns how many elements were reset."""
    cfg, data = _load()
    ids = data.pop(view.UniqueId, [])
    blank = OverrideGraphicSettings()
    n = 0
    for v in ids:
        try:
            eid = _eid(v)
            if doc.GetElement(eid) is not None:
                view.SetElementOverrides(eid, blank)
                n += 1
        except Exception:
            continue
    _save(cfg, data)
    return n


def apply(doc, view, hanger_ids, pipe_ids):
    """Color hangers red and pipes orange in `view` and remember them.
    Call inside a transaction."""
    cfg, data = _load()
    h_ogs = make_override(doc, HANGER_COLOR)
    p_ogs = make_override(doc, PIPE_COLOR)
    done = []
    for v in pipe_ids:
        try:
            view.SetElementOverrides(_eid(v), p_ogs)
            done.append(int(v))
        except Exception:
            pass
    for v in hanger_ids:
        try:
            view.SetElementOverrides(_eid(v), h_ogs)
            done.append(int(v))
        except Exception:
            pass
    data[view.UniqueId] = sorted(set(done))
    _save(cfg, data)
    return len(set(done))
