# -*- coding: utf-8 -*-
"""
HDH Dusty - shared helpers for the two pyRevit buttons:
    CP Hanger Desc   (CP_Hanger Description on fabrication hangers + rod-top points)
    Insert Type      (Insert Type / Comments on BIMrx_Points, seismic hangers, sleeves)

SHARED SETTINGS below apply to BOTH buttons.
IronPython 2.7 compatible (pyRevit default engine).
"""
import re
import clr

clr.AddReference("RevitAPI")
clr.AddReference("RevitAPIUI")
from System import Int64
from System.Collections.Generic import List
from Autodesk.Revit.DB import (
    BuiltInCategory, BuiltInParameter, FamilyInstance, StorageType,
    LocationPoint, FabricationPart, ElementId, XYZ
)

# =========================== SHARED SETTINGS =================================
# Families to ignore completely (not processed, not checked, not listed as issues).
# Matched case-insensitively against the Revit family name, and for MEP
# Fabrication hangers against NaviateDBS_Family and the part name.
IGNORE_FAMILY_KEYWORDS = [
    "Standard Pipe Clamp",
]

# BIMrx_Points that are left exactly as they are (nothing written) when any of
# these texts appear in: BIMrx_Point Description, Insert Type, Comments,
# CP_Hanger Description, family name or type name.
CONTROL_POINT_KEYWORDS = [
    "CONTROL POINT",
    "NOT IN USE",
]
CONTROL_POINT_CHECK_PARAMS = ["BIMrx_Point Description", "Description", "Insert Type",
                              "Comments", "CP_Hanger Description"]

NESTED_FAMILY_KEY = "bimrx_point"      # BIMrx_Point family name, case-insensitive

ZOOM_PADDING_FT = 3.0                  # space around elements for "Zoom to selected"
# =============================================================================

GENERIC_MODEL_ID  = int(BuiltInCategory.OST_GenericModel)
PIPE_ACCESSORY_ID = int(BuiltInCategory.OST_PipeAccessory)
FAB_HANGER_ID     = int(BuiltInCategory.OST_FabricationHangers)


# ------------------------------ TEXT -----------------------------------------
def norm(s):
    """Uppercase, straighten curly quotes, collapse whitespace, 'FIG.' -> 'FIG',
    even spacing around dashes - so small typing differences still match."""
    s = (s or u"")
    s = s.replace(u"\u201c", u'"').replace(u"\u201d", u'"').replace(u"\u2033", u'"')
    s = s.replace(u"\u2018", u"'").replace(u"\u2019", u"'").replace(u"\u2032", u"'")
    s = re.sub(r"\s+", " ", s).strip().upper()
    s = re.sub(r"\bFIG\.\s*", "FIG ", s)
    s = re.sub(r"\s*-\s*", " - ", s)
    return s


# ------------------------------ ELEMENTS -------------------------------------
def eid_val(e):
    return e.Id.Value


def cat_id(e):
    return e.Category.Id.Value if (e is not None and e.Category is not None) else None


def family_name(inst):
    try:
        return inst.Symbol.Family.Name
    except Exception:
        try:
            p = inst.get_Parameter(BuiltInParameter.ELEM_FAMILY_PARAM)
            return p.AsValueString() if p else ""
        except Exception:
            return ""


def type_name(inst):
    try:
        p = inst.Symbol.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
        return p.AsString() if p else ""
    except Exception:
        return ""


def is_family(e, name):
    return isinstance(e, FamilyInstance) and \
        family_name(e).strip().lower() == name.lower()


def is_bimrx_point(e):
    return isinstance(e, FamilyInstance) and NESTED_FAMILY_KEY in family_name(e).lower()


def find_param(e, name):
    """Instance first, then type. Case-insensitive. Returns (param, 'instance'/'type')."""
    hosts = [(e, "instance")]
    try:
        t = e.Document.GetElement(e.GetTypeId())
        if t is not None:
            hosts.append((t, "type"))
    except Exception:
        pass
    for h, where in hosts:
        p = h.LookupParameter(name)
        if p is None and name == "Comments" and where == "instance":
            p = h.get_Parameter(BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if p:
            return p, where
        for p in h.Parameters:
            if p.Definition.Name.strip().upper() == name.strip().upper():
                return p, where
    return None, None


def get_text(p):
    if p is None or not p.HasValue:
        return ""
    return (p.AsString() or p.AsValueString() or "").strip()


def get_param_text(e, name):
    p, _ = find_param(e, name)
    return get_text(p)


def set_text(e, name, value):
    p, where = find_param(e, name)
    if p is None:
        return "%s: NOT FOUND" % name
    if p.IsReadOnly:
        return "%s: READ-ONLY (%s)" % (name, where)
    if p.StorageType != StorageType.String:
        return "%s: NOT A TEXT PARAMETER" % name
    p.Set(value)
    return "%s: OK (%s)" % (name, where)


def name_texts(e):
    """Names compared against IGNORE_FAMILY_KEYWORDS."""
    out = []
    if isinstance(e, FamilyInstance):
        out.append(family_name(e))
    try:
        p = e.LookupParameter("NaviateDBS_Family")
        if p is not None and p.HasValue:
            out.append(p.AsString() or p.AsValueString() or "")
    except Exception:
        pass
    for bip in (BuiltInParameter.ELEM_FAMILY_PARAM,
                BuiltInParameter.ELEM_FAMILY_AND_TYPE_PARAM):
        try:
            p = e.get_Parameter(bip)
            if p is not None and p.HasValue:
                out.append(p.AsValueString() or "")
        except Exception:
            pass
    try:
        out.append(e.Name or "")
    except Exception:
        pass
    if isinstance(e, FabricationPart):
        for attr in ("ProductLongDescription", "ProductName", "ItemNumber"):
            try:
                out.append(str(getattr(e, attr) or ""))
            except Exception:
                pass
    return out


def is_ignored(e):
    texts = [t.lower() for t in name_texts(e) if t]
    for key in IGNORE_FAMILY_KEYWORDS:
        k = key.strip().lower()
        if k and any(k in t for t in texts):
            return True
    return False


def is_control_point(e):
    texts = []
    for name in CONTROL_POINT_CHECK_PARAMS:
        try:
            texts.append(get_param_text(e, name))
        except Exception:
            pass
    if isinstance(e, FamilyInstance):
        texts.append(family_name(e))
        texts.append(type_name(e))
    texts = [norm(t) for t in texts if t]
    for key in CONTROL_POINT_KEYWORDS:
        k = norm(key)
        if k and any(k in t for t in texts):
            return True
    return False


def is_fab_hanger(el):
    if not isinstance(el, FabricationPart):
        return False
    try:
        if el.IsAHanger():
            return True
    except Exception:
        pass
    return cat_id(el) == FAB_HANGER_ID


def point_location(e):
    loc = e.Location
    if isinstance(loc, LocationPoint):
        return loc.Point
    bb = e.get_BoundingBox(None)
    return (bb.Min.Add(bb.Max)).Multiply(0.5) if bb else None


def select_ids(uidoc, id_values):
    """Select elements by integer id. Returns number selected."""
    doc = uidoc.Document
    sel = List[ElementId]()
    for v in sorted(set(id_values)):
        eo = ElementId(Int64(v))
        if doc.GetElement(eo) is not None:
            sel.Add(eo)
    if sel.Count > 0:
        uidoc.Selection.SetElementIds(sel)
    return sel.Count


# ------------------------------ ISSUES WINDOW --------------------------------
def zoom_to_elements(ui, d, ids):
    """Zoom the active view to the combined bounding box of ids (+ padding)."""
    view = d.ActiveView
    mn = mx = None
    for i in ids:
        el = d.GetElement(i)
        if el is None:
            continue
        bb = el.get_BoundingBox(view) or el.get_BoundingBox(None)
        if bb is None:
            continue
        if mn is None:
            mn = [bb.Min.X, bb.Min.Y, bb.Min.Z]
            mx = [bb.Max.X, bb.Max.Y, bb.Max.Z]
        else:
            mn = [min(mn[0], bb.Min.X), min(mn[1], bb.Min.Y), min(mn[2], bb.Min.Z)]
            mx = [max(mx[0], bb.Max.X), max(mx[1], bb.Max.Y), max(mx[2], bb.Max.Z)]
    if mn is None:
        return False
    pad = ZOOM_PADDING_FT
    p1 = XYZ(mn[0] - pad, mn[1] - pad, mn[2] - pad)
    p2 = XYZ(mx[0] + pad, mx[1] + pad, mx[2] + pad)
    for uiv in ui.GetOpenUIViews():
        if uiv.ViewId == view.Id:
            uiv.ZoomAndCenterRectangle(p1, p2)
            return True
    return False


def _ids_from_values(d, values):
    ids = List[ElementId]()
    for v in values:
        if v is None:
            continue
        el = d.GetElement(ElementId(Int64(v)))
        if el is not None:
            ids.Add(el.Id)
    return ids


from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent


class _SelectHandler(IExternalEventHandler):
    """Runs in Revit's API context when the modeless window asks to select/zoom."""
    def __init__(self, state):
        self.state = state

    def Execute(self, uiapp):
        state = self.state
        label = state.get("status")
        try:
            ui = uiapp.ActiveUIDocument
            d = ui.Document
            ids = _ids_from_values(d, state.get("ids", []))
            if ids.Count == 0:
                if label is not None:
                    label.Text = "Element no longer exists in the active model."
                return
            ui.Selection.SetElementIds(ids)
            if state.get("zoom"):
                if not zoom_to_elements(ui, d, ids):
                    ui.ShowElements(ids)
                verb = "Zoomed to"
            else:
                ui.ShowElements(ids)
                verb = "Selected"
            if label is not None:
                label.Text = "%s %d element(s): %s" % (verb, ids.Count, state.get("text", ""))
        except Exception as ex:
            if label is not None:
                label.Text = "Could not show element: %s" % ex

    def GetName(self):
        return "HDH Dusty issues - select element"


ISSUE_ORDER = ["Error", "VERIFY", "CP Verify", "No point", "Point count", "Point match",
               "Description", "Parameter", "Seismic", "Sleeve"]


def sort_issues(issues):
    def key(it):
        c = it[0]
        return (ISSUE_ORDER.index(c) if c in ISSUE_ORDER else len(ISSUE_ORDER), c)
    return sorted(issues, key=key)


def show_issues_window(uidoc, issue_list, all_point_ids, title, form_key,
                       all_label="Select all BIMrx_Points"):
    """Modeless list of issues. Click = select, double-click = zoom.
    issue_list: [(category, element id or None, text)]"""
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    from System import AppDomain
    from System.Windows.Forms import (
        Form, ListView, ListViewItem, View, Button, Label, CheckBox, DockStyle,
        FlowLayoutPanel, FlowDirection, FormStartPosition, Padding
    )
    from System.Drawing import Size

    # Close the window left open by a previous run of the same button
    try:
        old = AppDomain.CurrentDomain.GetData(form_key)
        if old is not None and not old.IsDisposed:
            old.Close()
    except Exception:
        pass

    state = {"ids": [], "text": "", "status": None, "zoom": False}
    try:
        handler = _SelectHandler(state)
        ext_event = ExternalEvent.Create(handler)
    except Exception:
        handler, ext_event = None, None
    modeless = ext_event is not None

    form = Form()
    form.Text = "%s - %d issue(s)   (click an issue to select and show it)" % (title, len(issue_list))
    form.Size = Size(1000, 560)
    form.StartPosition = FormStartPosition.CenterScreen
    form.TopMost = True

    lv = ListView()
    lv.View = View.Details
    lv.FullRowSelect = True
    lv.MultiSelect = True
    lv.HideSelection = False
    lv.GridLines = True
    lv.CheckBoxes = True
    lv.Dock = DockStyle.Fill
    lv.Columns.Add("Done / #", 70)
    lv.Columns.Add("Category", 105)
    lv.Columns.Add("Element ID", 95)
    lv.Columns.Add("Issue", 700)
    for i, (cat, eid, text) in enumerate(issue_list):
        item = ListViewItem(str(i + 1))
        item.SubItems.Add(cat)
        item.SubItems.Add(str(eid) if eid is not None else "-")
        item.SubItems.Add(text)
        lv.Items.Add(item)

    status = Label()
    status.Dock = DockStyle.Bottom
    status.Height = 24
    status.Padding = Padding(6, 4, 6, 0)
    if modeless:
        status.Text = ("Click an issue to select it, double-click or 'Zoom to selected' to zoom. "
                       "Revit stays usable - tick the box when it's fixed.")
    else:
        status.Text = "Click an issue to select it. Revit is locked until this window is closed."
    state["status"] = status

    def select_and_show(id_values, label, zoom=False):
        id_values = [v for v in id_values if v is not None]
        if not id_values:
            status.Text = "This issue has no element to show."
            return
        if modeless:
            state["ids"] = list(id_values)
            state["text"] = label
            state["zoom"] = zoom
            status.Text = "Zooming..." if zoom else "Selecting..."
            ext_event.Raise()
            return
        d = uidoc.Document
        ids = _ids_from_values(d, id_values)
        if ids.Count == 0:
            status.Text = "Element no longer exists in the model."
            return
        try:
            uidoc.Selection.SetElementIds(ids)
            if zoom and zoom_to_elements(uidoc, d, ids):
                verb = "Zoomed to"
            else:
                uidoc.ShowElements(ids)
                verb = "Selected"
            uidoc.RefreshActiveView()
            status.Text = "%s %d element(s): %s" % (verb, ids.Count, label)
        except Exception as ex:
            status.Text = "Could not show element: %s" % ex

    def selected_values():
        idx = [int(i) for i in lv.SelectedIndices]
        vals = [issue_list[i][1] for i in idx]
        label = ", ".join(str(v) for v in vals[:5]) + (" ..." if len(vals) > 5 else "")
        return vals, label

    def on_select(sender, args):
        vals, label = selected_values()
        if vals:
            select_and_show(vals, label)

    def on_zoom(sender, args):
        vals, label = selected_values()
        if not vals:
            status.Text = "Select one or more issues in the list first."
            return
        select_and_show(vals, label, zoom=True)

    lv.SelectedIndexChanged += on_select
    lv.DoubleClick += on_zoom

    buttons = FlowLayoutPanel()
    buttons.Dock = DockStyle.Bottom
    buttons.Height = 40
    buttons.FlowDirection = FlowDirection.RightToLeft
    buttons.Padding = Padding(4)

    def make_button(text, width, handler_fn):
        b = Button()
        b.Text = text
        b.Width = width
        b.Click += handler_fn
        return b

    def on_close(s, a):
        form.Close()

    def on_next(sender, args):
        start_i = (int(lv.SelectedIndices[0]) + 1) if lv.SelectedIndices.Count > 0 else 0
        n = lv.Items.Count
        for k in range(n):
            i = (start_i + k) % n
            if not lv.Items[i].Checked:
                lv.SelectedItems.Clear()
                lv.Items[i].Selected = True
                lv.Items[i].EnsureVisible()
                lv.Focus()
                return
        status.Text = "All issues are ticked off."

    def on_all_issues(s, a):
        select_and_show(sorted(set(it[1] for it in issue_list if it[1] is not None)),
                        "all issue elements")

    def on_all_points(s, a):
        select_and_show(sorted(all_point_ids), all_label.replace("Select ", ""))

    chk_top = CheckBox()
    chk_top.Text = "Keep on top"
    chk_top.Checked = True
    chk_top.Width = 100

    def on_top(sender, args):
        form.TopMost = chk_top.Checked

    chk_top.CheckedChanged += on_top

    buttons.Controls.Add(make_button("Close", 90, on_close))
    buttons.Controls.Add(make_button("Next unticked", 110, on_next))
    buttons.Controls.Add(make_button("Zoom to selected", 120, on_zoom))
    buttons.Controls.Add(make_button("Select all issue elements", 170, on_all_issues))
    if all_point_ids:
        buttons.Controls.Add(make_button(all_label, 170, on_all_points))
    buttons.Controls.Add(chk_top)

    form.Controls.Add(lv)
    form.Controls.Add(status)
    form.Controls.Add(buttons)

    if modeless:
        keep_alive = [ext_event, handler, state]

        def on_closed(sender, args):
            try:
                keep_alive[0].Dispose()
            except Exception:
                pass
            try:
                AppDomain.CurrentDomain.SetData(form_key, None)
            except Exception:
                pass

        form.FormClosed += on_closed
        try:
            AppDomain.CurrentDomain.SetData(form_key, form)
        except Exception:
            pass
        form.Show()          # modeless - Revit stays usable
    else:
        form.ShowDialog()    # locked fallback
