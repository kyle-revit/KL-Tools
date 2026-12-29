# -*- coding: utf-8 -*-
"""Revit helpers shared by Auto Tag (script.py) and its settings (config.py):
settings file, which tag types can tag which category, and labels."""
import codecs
import json
import os

from Autodesk.Revit.DB import (
    BuiltInCategory, BuiltInParameter, CategoryType, Element, FamilySymbol,
    FilteredElementCollector,
)

import kl_settings

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS_NAME = "auto_tag_settings.json"
SETTINGS_SEED = os.path.join(HERE, SETTINGS_NAME)

DEFAULTS = {
    "categories": {},        # "OST_x": {"tag": "Family : Type", "on": bool}
    "overrides": [],         # {"category", "family", "type" ("" = any), "tag"}
    "leader": "When needed",
    "max_leader_in": 1.0,    # paper inches
    "gap_in": 0.0625,        # paper inches kept clear around each tag
    "avoid_model": True,     # keep tags off model elements too
}
ANY_TYPE = "(any type)"
MULTI = "OST_MultiCategoryTags"

# model category -> its tag category, where the name doesn't follow "<name>Tags"
TAG_CATEGORY_EXCEPTIONS = {
    "OST_PipeCurves": "OST_PipeTags",
    "OST_DuctCurves": "OST_DuctTags",
    "OST_FabricationHangers": "OST_FabricationHangerTags",
    "OST_FlexPipeCurves": "OST_FlexPipeTags",
    "OST_FlexDuctCurves": "OST_FlexDuctTags",
    "OST_PlaceHolderPipes": "OST_PipeTags",
    "OST_Conduit": "OST_ConduitTags",
    "OST_CableTray": "OST_CableTrayTags",
}


# ---------------------------------------------------------------- settings
def settings_path():
    return kl_settings.user_file(SETTINGS_NAME, SETTINGS_SEED)


def load_settings():
    data = json.loads(json.dumps(DEFAULTS))
    p = settings_path()
    if os.path.exists(p):
        try:
            with codecs.open(p, "r", "utf-8-sig") as f:
                data.update(json.load(f))
        except Exception:
            pass
    return data


def save_settings(data):
    with codecs.open(settings_path(), "w", "utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)


def reset_settings():
    return kl_settings.reset_to_default(SETTINGS_NAME, SETTINGS_SEED)


# ---------------------------------------------------------------- names
def ename(e):
    try:
        return Element.Name.__get__(e)
    except Exception:
        return getattr(e, "Name", "") or ""


def symbol_label(sym):
    return u"%s : %s" % (sym.FamilyName, ename(sym))


def bic_name(cat):
    """'OST_...' name of a Category (Revit 2023+: Category.BuiltInCategory)."""
    try:
        return str(cat.BuiltInCategory)
    except Exception:
        return ""


def bic(name):
    return getattr(BuiltInCategory, name, None)


def tag_category_for(model_bic):
    """The tag category name for a model category name, or None."""
    for cand in (TAG_CATEGORY_EXCEPTIONS.get(model_bic), model_bic + "Tags",
                 model_bic.rstrip("s") + "Tags"):
        if cand and bic(cand) is not None:
            return cand
    return None


# ---------------------------------------------------------------- tag types
def tag_symbols(doc):
    """{tag category name: {label: FamilySymbol}} for every loaded tag type."""
    out = {}
    for s in FilteredElementCollector(doc).OfClass(FamilySymbol):
        try:
            cat = s.Category
            if cat is None or cat.CategoryType != CategoryType.Annotation:
                continue
        except Exception:
            continue
        name = bic_name(cat)
        if not name.endswith("Tags"):
            continue
        out.setdefault(name, {})[symbol_label(s)] = s
    return out


def tag_options(doc, model_bic, symbols=None):
    """{label: FamilySymbol} of tag types that can tag this model category:
    its own tag category plus multi-category tags."""
    symbols = symbols if symbols is not None else tag_symbols(doc)
    opts = {}
    tc = tag_category_for(model_bic)
    if tc:
        opts.update(symbols.get(tc, {}))
    for k, v in symbols.get(MULTI, {}).items():
        opts.setdefault(k, v)
    return opts


def taggable_categories(doc, symbols=None):
    """[(display name, 'OST_x')] model categories that have a category-specific
    tag type loaded (multi-category tags alone don't list a category)."""
    symbols = symbols if symbols is not None else tag_symbols(doc)
    out = []
    for cat in doc.Settings.Categories:
        try:
            if cat.CategoryType != CategoryType.Model:
                continue
        except Exception:
            continue
        name = bic_name(cat)
        if not name.startswith("OST_"):
            continue
        tc = tag_category_for(name)
        if tc and symbols.get(tc):
            out.append((cat.Name, name))
    return sorted(out)


def _pval(el, bip):
    try:
        p = el.get_Parameter(bip)
        if p is not None and p.HasValue:
            return p.AsValueString() or u""
    except Exception:
        pass
    return u""


def element_family_type(el):
    """(family, type) as Revit shows them, e.g. 'Trapeze - Galv 1.625 Strut -
    #2 Cable', 'Default' for a fabrication hanger."""
    fam = _pval(el, BuiltInParameter.ELEM_FAMILY_PARAM)
    typ = _pval(el, BuiltInParameter.ELEM_TYPE_PARAM)
    if not fam:
        try:
            sym = el.Symbol
            fam, typ = sym.FamilyName, ename(sym)
        except Exception:
            pass
    return fam, typ


def families_in_category(doc, model_bic):
    """{family: [types]} of a category: loaded family types plus what is placed
    (fabrication parts have no loadable types, so they come from the model)."""
    out = {}
    b = bic(model_bic)
    if b is None:
        return out
    for s in FilteredElementCollector(doc).OfCategory(b).WhereElementIsElementType():
        if isinstance(s, FamilySymbol):
            out.setdefault(s.FamilyName, set()).add(ename(s))
    for e in FilteredElementCollector(doc).OfCategory(b).WhereElementIsNotElementType():
        fam, typ = element_family_type(e)
        if fam:
            out.setdefault(fam, set()).add(typ)
    return dict((k, sorted(t for t in v if t)) for k, v in out.items())


def tag_for(settings, model_bic, el):
    """Tag label to use for an element: a family/type rule first (exact type,
    then any type of the family), else the category's tag. None = not set."""
    fam, typ = element_family_type(el)
    any_type = None
    for o in settings.get("overrides", []):
        if o.get("category") and o["category"] != model_bic:
            continue
        if o.get("family") != fam:
            continue
        if o.get("type") and o["type"] != ANY_TYPE:
            if o["type"] == typ:
                return o.get("tag") or None
        elif any_type is None:
            any_type = o.get("tag") or None
    if any_type:
        return any_type
    c = settings.get("categories", {}).get(model_bic) or {}
    return c.get("tag") or None
