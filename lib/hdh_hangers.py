# -*- coding: utf-8 -*-
"""Shared helpers for the HDH hanger tools (Family Type '<Railings>' dropdown parameters)."""

from Autodesk.Revit.DB import (FilteredElementCollector, FamilyInstance, Family, Level, XYZ,
                               Transaction, Element, ElementType)
from Autodesk.Revit.DB.Structure import StructuralType

# Family-name prefix -> (settings column, parameter name, default value)
DROPDOWN_PARAMS = {
    "RodDiameter": {"prefix": "Hanger_B", "param": "CP_Rod Diameter Dropdown", "default": ""},
    "CableGauge": {"prefix": "Hanger_G", "param": "CP_Cable Gauge Dropdown",
                   "default": "Hanger_G_Cable_SI : B_#2"},
}


def ename(e):
    try:
        return Element.Name.__get__(e)
    except Exception:
        return getattr(e, "Name", "")


def norm(text):
    return " ".join((text or "").replace(" :", ":").replace(": ", ":").split()).lower()


def lookup(element, pname):
    """The parameter may show as 'Name' or 'Name<Railings>'."""
    for n in (pname, pname + "<Railings>", pname + " <Railings>"):
        p = element.LookupParameter(n)
        if p is not None:
            return p
    return None


def type_label(type_id, doc):
    t = doc.GetElement(type_id)
    if t is None:
        return ""
    fam = getattr(t, "FamilyName", "") or ""
    return u"{} : {}".format(fam, ename(t)) if fam else ename(t)


def find_family(doc, family_name):
    for f in FilteredElementCollector(doc).OfClass(Family):
        if f.Name == family_name:
            return f
    return None


_option_cache = {}


def dropdown_options(doc, family_name, pname):
    """[label] of the valid values of a Family Type parameter of this family.
    Reads the parameter from a placed instance, else from a type, else from a
    temporary instance that is rolled back."""
    key = (family_name, pname)
    if key in _option_cache:
        return _option_cache[key]
    fam = find_family(doc, family_name)
    labels = []
    if fam is None:
        _option_cache[key] = labels
        return labels

    pid = None
    for fi in FilteredElementCollector(doc).OfClass(FamilyInstance):
        try:
            if fi.Symbol.Family.Id == fam.Id:
                p = lookup(fi, pname)
                if p is not None:
                    pid = p.Id
                break
        except Exception:
            pass
    if pid is None:
        for sid in fam.GetFamilySymbolIds():
            p = lookup(doc.GetElement(sid), pname)
            if p is not None:
                pid = p.Id
                break
    if pid is None and not doc.IsModifiable:
        # instance parameter and no hanger placed yet: place one temporarily, then roll back
        t = Transaction(doc, "Read hanger dropdown options")
        try:
            t.Start()
            sym = doc.GetElement(list(fam.GetFamilySymbolIds())[0])
            if not sym.IsActive:
                sym.Activate()
            lvl = sorted(FilteredElementCollector(doc).OfClass(Level), key=lambda l: l.ProjectElevation)[0]
            inst = doc.Create.NewFamilyInstance(XYZ(0, 0, 0), sym, lvl, StructuralType.NonStructural)
            doc.Regenerate()
            p = lookup(inst, pname)
            if p is not None:
                pid = p.Id
        except Exception:
            pass
        finally:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
    if pid is not None:
        try:
            labels = sorted(type_label(i, doc) for i in fam.GetFamilyTypeParameterValues(pid))
        except Exception:
            labels = []
    _option_cache[key] = labels
    return labels


def applicable(family_name):
    """Settings columns (RodDiameter / CableGauge) that apply to this family."""
    return [col for col, d in DROPDOWN_PARAMS.items()
            if family_name and family_name.startswith(d["prefix"])]


def set_dropdown(doc, inst, pname, label):
    """Set a Family Type parameter on a placed hanger by its 'Family : Type' label.
    Returns '' on success, else a short problem description."""
    if not label:
        return ""
    target = inst
    p = lookup(inst, pname)
    if p is None:
        target = inst.Symbol
        p = lookup(target, pname)
    if p is None:
        return "no '{}' parameter".format(pname)
    if p.IsReadOnly:
        return "'{}' is read-only".format(pname)
    try:
        values = list(inst.Symbol.Family.GetFamilyTypeParameterValues(p.Id))
    except Exception as e:
        return "can't read '{}' options: {}".format(pname, e)
    want = norm(label)
    for vid in values:
        if norm(type_label(vid, doc)) == want:
            if p.AsElementId() != vid:
                p.Set(vid)
            return "" if target is inst else "(set on TYPE - '{}' is a type parameter)".format(pname)
    return "'{}' isn't an option for '{}'".format(label, pname)
