# -*- coding: utf-8 -*-
"""Multi-Run Select.

Pick any part of one or more runs (window, crossing or click), click Finish,
and every element connected to those runs is selected.

A run = two or more connected run elements: fabrication parts (pipework,
ductwork, containment) and native conduit / cable tray / duct / pipe with
their fittings and accessories. The walk stops at anything else (equipment,
boxes, panels, fixtures). Picking a fabrication hanger picks the part it
hangs; hangers themselves are never added to the selection.

SHIFT+Click: also select the equipment/boxes the runs end at (without
walking past them).
"""
__title__ = 'Multi-Run\nSelect'
__doc__ = ('Select all elements in one or more runs. Pick any part of the runs '
           '(window, crossing or click), then click Finish on the Options Bar. '
           'Uses the current selection if there is one.\n\n'
           'SHIFT+Click: also select the equipment/boxes the runs connect to.')

from Autodesk.Revit.DB import (
    BuiltInCategory, ConnectorType, ElementId, FabricationPart, FamilyInstance,
    MEPCurve, MEPSystem,
)
try:
    from Autodesk.Revit.DB import InsulationLiningBase
except ImportError:  # pragma: no cover
    InsulationLiningBase = None
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from System.Collections.Generic import List

from pyrevit import forms, revit

doc = revit.doc
uidoc = revit.uidoc

try:
    INCLUDE_BOUNDARY = bool(__shiftclick__)  # noqa: F821 (set by pyRevit)
except NameError:
    INCLUDE_BOUNDARY = False

# native (non-fabrication) MEP categories that make up a run
NATIVE_RUN_CATEGORIES = (
    'OST_Conduit', 'OST_ConduitFitting',
    'OST_CableTray', 'OST_CableTrayFitting',
    'OST_DuctCurves', 'OST_DuctFitting', 'OST_DuctAccessory', 'OST_FlexDuctCurves',
    'OST_PipeCurves', 'OST_PipeFitting', 'OST_PipeAccessory', 'OST_FlexPipeCurves',
)
# MEP Fabrication categories (hangers handled separately)
FAB_RUN_CATEGORIES = (
    'OST_FabricationPipework', 'OST_FabricationDuctwork', 'OST_FabricationContainment',
)
FAB_HANGER_CATEGORY = 'OST_FabricationHangers'


def _cat_keys(names):
    out = set()
    for name in names:
        if hasattr(BuiltInCategory, name):
            try:
                out.add(str(ElementId(getattr(BuiltInCategory, name))))
            except Exception:
                pass
    return out


NATIVE_CAT_KEYS = _cat_keys(NATIVE_RUN_CATEGORIES)
FAB_CAT_KEYS = _cat_keys(FAB_RUN_CATEGORIES)
HANGER_CAT_KEYS = _cat_keys((FAB_HANGER_CATEGORY,))


def _key(el):
    return str(el.Id)  # ElementId.ToString() -> numeric id (works 2024-2026+)


def _cat_key(el):
    try:
        return str(el.Category.Id) if el.Category is not None else None
    except Exception:
        return None


def _cat_name(el):
    try:
        return el.Category.Name if el.Category is not None else u''
    except Exception:
        return u''


# ---------------------------------------------------------------- filters
def is_fab_part(el):
    """Any MEP Fabrication part (incl. hangers). Checked three ways so it
    works whatever the IronPython type binding does."""
    if el is None:
        return False
    if isinstance(el, FabricationPart):
        return True
    try:
        if el.GetType().Name == 'FabricationPart':
            return True
    except Exception:
        pass
    k = _cat_key(el)
    if k in FAB_CAT_KEYS or k in HANGER_CAT_KEYS:
        return True
    return _cat_name(el).startswith('MEP Fabrication') and \
        'Insulation' not in _cat_name(el) and 'Lining' not in _cat_name(el)


def is_hanger(el):
    if not is_fab_part(el):
        return False
    if _cat_key(el) in HANGER_CAT_KEYS or 'Hanger' in _cat_name(el):
        return True
    try:
        return bool(el.IsAHanger())
    except Exception:
        return False


def hanger_host(el):
    """The fabrication part a hanger is attached to, or None."""
    try:
        host = el.GetHostedInfo().HostId
        if host is not None and host != ElementId.InvalidElementId:
            return doc.GetElement(host)
    except Exception:
        pass
    return None


def is_run_element(el):
    """Fabrication part (not a hanger) or a native MEP run element."""
    if el is None:
        return False
    if is_fab_part(el):
        return not is_hanger(el)
    return _cat_key(el) in NATIVE_CAT_KEYS


def is_insulation(el):
    if el is None:
        return False
    if InsulationLiningBase is not None and isinstance(el, InsulationLiningBase):
        return True
    try:
        return el.Category is not None and 'Insulation' in el.Category.Name \
            and hasattr(el, 'HostElementId')
    except Exception:
        return False


def resolve_run_element(el):
    """The run element for a picked element: itself, the host part when
    hosted insulation or a hanger was picked. None otherwise."""
    if is_run_element(el):
        return el
    if is_hanger(el):
        host = hanger_host(el)
        return host if is_run_element(host) else None
    if is_insulation(el):
        try:
            host = doc.GetElement(el.HostElementId)
        except Exception:
            host = None
        if is_run_element(host):
            return host
    return None


class RunFilter(ISelectionFilter):
    """Allows run elements, their hosted insulation and fabrication hangers
    (a picked hanger stands for the part it hangs)."""

    def __init__(self):
        pass

    def AllowElement(self, el):
        try:
            return resolve_run_element(el) is not None
        except Exception:
            return False

    def AllowReference(self, ref, pt):
        return False


# ---------------------------------------------------------------- connectors
def _connectors(el):
    mgr = None
    try:
        if is_fab_part(el) or isinstance(el, MEPCurve):
            mgr = el.ConnectorManager
        elif isinstance(el, FamilyInstance) and el.MEPModel is not None:
            mgr = el.MEPModel.ConnectorManager
    except Exception:
        mgr = None
    if mgr is None:
        return []
    try:
        return list(mgr.Connectors)
    except Exception:
        return []


def _connected_owners(el):
    """Elements physically connected to el (logical / system refs skipped)."""
    own = _key(el)
    out = []
    for conn in _connectors(el):
        try:
            if conn.ConnectorType == ConnectorType.Logical or not conn.IsConnected:
                continue
            refs = list(conn.AllRefs)
        except Exception:
            continue
        for ref in refs:
            try:
                if ref.ConnectorType == ConnectorType.Logical:
                    continue
                owner = ref.Owner
                if owner is None or isinstance(owner, MEPSystem) or _key(owner) == own:
                    continue
                out.append(owner)
            except Exception:
                continue
    return out


def collect_runs(seeds):
    """Walk outward from the seeds across connected run elements.
    -> (run elements by key, boundary elements by key)."""
    runs, boundary = {}, {}
    stack = []
    for el in seeds:
        k = _key(el)
        if k not in runs:
            runs[k] = el
            stack.append(el)
    while stack:
        cur = stack.pop()
        for other in _connected_owners(cur):
            k = _key(other)
            if k in runs or k in boundary:
                continue
            if is_run_element(other):
                runs[k] = other
                stack.append(other)
            elif not is_hanger(other):
                boundary[k] = other
    return runs, boundary


# ---------------------------------------------------------------- picking
def get_seeds():
    """Run elements already selected, otherwise prompt for a pick."""
    seeds, seen = [], set()

    def add(el):
        part = resolve_run_element(el)
        if part is not None and _key(part) not in seen:
            seen.add(_key(part))
            seeds.append(part)

    for eid in uidoc.Selection.GetElementIds():
        add(doc.GetElement(eid))
    if seeds:
        return seeds

    try:
        refs = uidoc.Selection.PickObjects(
            ObjectType.Element, RunFilter(),
            'Multi-Run Select: window, crossing or click parts of one or more runs, '
            'then click Finish on the Options Bar.')
    except OperationCanceledException:
        return []
    for r in refs:
        add(doc.GetElement(r))
    return seeds


# ======================================================================
def main():
    if doc is None or doc.IsFamilyDocument:
        forms.alert('Open a project document first.', exitscript=True)

    seeds = get_seeds()
    if not seeds:
        return

    runs, boundary = collect_runs(seeds)
    ids = List[ElementId]([el.Id for el in runs.values()])
    if INCLUDE_BOUNDARY:
        for el in boundary.values():
            ids.Add(el.Id)
    uidoc.Selection.SetElementIds(ids)

    msg = u'%d run element(s) selected' % len(runs)
    if INCLUDE_BOUNDARY:
        msg += u' + %d connected equipment/box(es)' % len(boundary)
    try:
        forms.toast(msg, title='Multi-Run Select')
    except Exception:
        pass


main()
