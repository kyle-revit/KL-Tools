# -*- coding: utf-8 -*-
"""Color MEP Fabrication parts in the active view by Fabrication Service.
Creates/updates one view filter per service (Fabrication Service Name CONTAINS title)
and asks whether to color lines, solid fill, or both."""

__author__ = "HDH Plumbing"
__doc__ = ("Creates or updates view filters that color MEP Fabrication parts by "
           "Fabrication Service in the active view. Choose lines only, solid fill only, or both "
           "- or remove the service filters from the view.")

from pyrevit import revit, DB, forms, script
from pyrevit.framework import List

doc = revit.doc
output = script.get_output()

# ============================== SETTINGS ===============================
FILTER_PREFIX = "FAB - "          # prefix on every filter name ("" for none)

# Categories the filters apply to. Categories that can't filter by
# Fabrication Service are skipped automatically.
CATEGORIES = [
    DB.BuiltInCategory.OST_FabricationPipework,
    DB.BuiltInCategory.OST_FabricationHangers,
    DB.BuiltInCategory.OST_FabricationDuctwork,
]

MATCH_MODE = "CONTAINS"           # "CONTAINS" or "EQUALS"
SURFACE_TRANSPARENCY = 0          # 0-100
# ======================================================================

# ===================== SERVICES (Title,Abbreviation,RGB,HEX) ==========
SERVICES = """
Title,Abbreviation,RGB,HEX
Acid,ACID,211-191-75,#d3bf4b
Acid Vent,AV,51-102-0,#336600
Acid Waste,AW,88-176-0,#58b000
Acid Waste Vent,AWV,92-198-89,#5cc659
Animal Water Return,AWR,226-172-42,#e2ac2a
Animal Water Supply,AWS,0-114-154,#00729a
Anode Cold Water,ACW,143-226-255,#8fe2ff
Anode Hot Water,AHW,0-20-172,#0014ac
Aqueous Waste Water,AQW,139-153-255,#8b99ff
Aqueous Waste Water Vent,AQV,138-104-0,#8a6800
Breathing Air,BA,16-98-143,#10628f
Bypass Drain,BPD,153-255-51,#99ff33
Carbon Dioxide,CO2,165-41-0,#a52900
Carbon Dioxide - [Type],CO2[XX],165-100-0,#a56400
Carbon Dioxide Vent,CO2V,64-224-208,#40e0d0
Compressed Air,CA,165-221-0,#a5dd00
Compressed Air - [Type],CA[XX],111-150-0,#6f9600
Condensate Drain,CD,100-76-0,#644c00
Cooling Tower Drain,CTD,201-2-132,#c90284
Dental Air,DA,255-255-127,#ffff7f
Dental Air Intake,DAI,201-2-39,#c90227
Dental Vacuum,DV,0-0-221,#0000dd
Dental Vacuum - [Type],DV[XX],87-87-255,#5757ff
Domestic Cold Water,DCW,0-0-255,#0000ff
Domestic Cold Water - [Type],DCW[XX],0-0-100,#000064
Domestic Cold Water Return,DCWR,165-72-0,#a54800
Domestic Hot Water,DHW,255-0-0,#ff0000
Domestic Hot Water - [Type],DHW[XX],158-0-0,#9e0000
Domestic Hot Water Return,DHWR,253-146-66,#fd9242
Domestic Hot Water Return - [Type],DHWR[XX],255-163-163,#ffa3a3
Drain,D,165-118-0,#a57600
Garage Drain,GD,73-69-41,#494529
Garden Drain,GRD,22-150-255,#1696ff
Grease Waste,GW,148-138-84,#948a54
Grease Waste Vent,GWV,173-126-189,#ad7ebd
Hazardous Radon Vent,HRV,255-127-0,#ff7f00
Helium,HE,0-255-63,#00ff3f
Indirect Waste,IDW,204-153-0,#cc9900
Industrial Cold Water,ICW,49-134-155,#31869b
Industrial Cold Water - [Type],ICW[XX],115-193-211,#73c1d3
Industrial Hot Water,IHW,150-54-52,#963634
Industrial Hot Water Return,IHWR,199-96-92,#c7605c
Industrial Vent,IV,0-128-64,#008040
Industrial Waste,IW,204-153-0,#cc9900
Industrial Water Return,IWR,76-146-156,#4c929c
Industrial Water Supply,IWS,16-144-161,#1090a1
Instrument Air,IA,0-165-124,#00a57c
Instrument Air Vent,IAV,201-152-28,#c9981c
Irrigation Water,IRW,24-58-101,#183a65
Lab Hot Water,LHW,255-87-171,#ff57ab
Lab Hot Water Return,LHWR,252-149-201,#fc95c9
Lab Vacuum Exhaust,LVE,184-110-147,#b86e93
Liquid Propane,LPG,255-204-0,#ffcc00
Medical Air,MA,165-165-0,#a5a500
Medical Air Intake,MAI,99-41-70,#632946
Medical Gas Relief Vent,MGV,161-27-74,#a11b4a
Medical Vacuum,MV,255-128-0,#ff8000
Medical Vacuum Exhaust,MVE,161-27-41,#a11b29
Medical Vacuum Waste Anesthesia Gas Disposal,MV(WAGD),128-0-255,#8000ff
Natural Gas,G,127-127-255,#7f7fff
Natural Gas - [Type],G[XX],255-153-83,#ff9953
Natural Gas - Medium Pressure,MPG,182-189-94,#b6bd5e
Natural Gas Vent,GV,255-191-147,#ffbf93
Nitrogen,N2,0-165-165,#00a5a5
Nitrogen - [Type],N2[XX],151-158-46,#979e2e
Nitrous Oxide,N2O,0-110-221,#006edd
Nitrous Oxide Vent,N2OV,81-227-59,#51e33b
Non-Potable Water,NPW,175-175-255,#afafff
Oral Evacuation,OE,165-0-165,#a500a5
Oxygen,O2,0-165-41,#00a529
Pumped Sanitary Sewer,PD(SS),104-104-69,#686845
Pumped Storm Drain,PD(ST),204-102-255,#cc66ff
Pumped Subsoil Drain,PD(SUB),128-0-64,#800040
Reclaimed Water,RW,175-175-255,#afafff
Sanitary Sewer,SS,0-221-0,#00dd00
Sanitary Vent,V,0-128-64,#008040
Soft Cold Water,SCW,86-129-118,#568176
Soft Hot Water,SHW,231-192-250,#e7c0fa
Specialty Gas,SG,95-153-76,#5f994c
Storm Drain,SD,127-191-255,#7fbfff
Storm Overflow Drain,OSD,0-124-165,#007ca5
Subsoil Drain,SSD,153-51-0,#993300
Tepid Water,TW,102-255-255,#66ffff
Tepid Water Return,TWR,157-255-255,#9dffff
Trap Primer,TP,148-3-3,#940303
Waste Anesthesia Gas Disposal,WAGD,95-153-76,#5f994c
"""
# ======================================================================

CHOICE_LINES = "Lines only"
CHOICE_FILL = "Solid fill only"
CHOICE_BOTH = "Lines + solid fill"
CHOICE_REMOVE = "Remove service filters from this view"

INVALID_NAME_CHARS = {'\\': '-', ':': '-', '{': '(', '}': ')', '[': '(', ']': ')',
                      '|': '-', ';': '-', '<': '(', '>': ')', '?': '', '`': '', '~': '-'}


def clean_name(name):
    for bad, good in INVALID_NAME_CHARS.items():
        name = name.replace(bad, good)
    return name.strip()


def parse_color(hex_val, rgb_val):
    hex_val = (hex_val or "").strip().lstrip('#')
    if len(hex_val) == 6:
        try:
            return (int(hex_val[0:2], 16), int(hex_val[2:4], 16), int(hex_val[4:6], 16))
        except ValueError:
            pass
    parts = [p for p in (rgb_val or "").replace(',', '-').split('-') if p.strip()]
    if len(parts) == 3:
        try:
            rgb = tuple(int(p) for p in parts)
            if all(0 <= v <= 255 for v in rgb):
                return rgb
        except ValueError:
            pass
    return None


def read_services(text, report):
    rows = []
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    header = [h.strip() for h in lines[0].split(',')]
    for line in lines[1:]:
        values = [v.strip() for v in line.split(',')]
        r = dict(zip(header, values))
        title = r.get('Title', '')
        if not title:
            continue
        rgb = parse_color(r.get('HEX'), r.get('RGB'))
        if rgb is None:
            report.append("SKIPPED (bad color): " + title)
            continue
        prefix = title[:title.index('[')] if '[' in title else None
        rows.append({'title': title, 'rgb': rgb, 'prefix': prefix})
    return rows


def match_text(row):
    return row['prefix'] if row['prefix'] else row['title']


def filterable_ids(cat_id):
    coll = DB.ParameterFilterUtilities.GetFilterableParametersInCommon(
        doc, List[DB.ElementId]([cat_id]))
    return set(i.Value for i in coll)


def pick_service_parameter():
    """Return (paramId, storageType, categoryIds, label) for Fabrication Service."""
    sample = DB.FilteredElementCollector(doc).OfClass(DB.FabricationPart).FirstElement()
    candidates = [(DB.BuiltInParameter.FABRICATION_SERVICE_NAME, "Fabrication Service Name"),
                  (DB.BuiltInParameter.FABRICATION_SERVICE_PARAM, "Fabrication Service")]
    for bip, label in candidates:
        pid = DB.ElementId(bip)
        cats = [DB.ElementId(c) for c in CATEGORIES if pid.Value in filterable_ids(DB.ElementId(c))]
        if not cats:
            continue
        storage = None
        if sample is not None:
            for p in sample.Parameters:
                if p.Id.Value == pid.Value:
                    storage = p.StorageType
                    break
        if storage is None and label == "Fabrication Service Name":
            storage = DB.StorageType.String
        if storage in (DB.StorageType.String, DB.StorageType.Integer):
            return pid, storage, cats, label
    return None, None, None, None


def build_element_filter(row, pid, storage, services):
    contains = MATCH_MODE.upper() == "CONTAINS"
    if storage == DB.StorageType.String:
        if contains:
            rule = DB.ParameterFilterRuleFactory.CreateContainsRule(pid, match_text(row))
        elif row['prefix']:
            rule = DB.ParameterFilterRuleFactory.CreateBeginsWithRule(pid, row['prefix'])
        else:
            rule = DB.ParameterFilterRuleFactory.CreateEqualsRule(pid, row['title'])
        return DB.ElementParameterFilter(rule)

    # Integer storage: parameter holds the service ID -> match loaded services by name
    key = match_text(row).lower()
    if contains:
        ids = [sid for name, sid in services if key in name.lower()]
    elif row['prefix']:
        ids = [sid for name, sid in services if name.lower().startswith(key)]
    else:
        ids = [sid for name, sid in services if name.lower() == key]
    if not ids:
        return None
    filters = List[DB.ElementFilter]()
    for sid in ids:
        filters.Add(DB.ElementParameterFilter(
            DB.ParameterFilterRuleFactory.CreateEqualsRule(pid, sid)))
    return filters[0] if filters.Count == 1 else DB.LogicalOrFilter(filters)


def make_overrides(rgb, solid_id, color_lines, color_fill):
    c = DB.Color(rgb[0], rgb[1], rgb[2])
    ogs = DB.OverrideGraphicSettings()
    if color_lines:
        ogs.SetProjectionLineColor(c)
        ogs.SetCutLineColor(c)
    if color_fill and solid_id:
        ogs.SetSurfaceForegroundPatternId(solid_id)
        ogs.SetSurfaceForegroundPatternColor(c)
        ogs.SetSurfaceForegroundPatternVisible(True)
        ogs.SetCutForegroundPatternId(solid_id)
        ogs.SetCutForegroundPatternColor(c)
        ogs.SetCutForegroundPatternVisible(True)
    if SURFACE_TRANSPARENCY:
        ogs.SetSurfaceTransparency(int(SURFACE_TRANSPARENCY))
    return ogs


def is_service_filter(name, service_names):
    """A filter this tool made: one of the current service names, or (with a
    prefix set) any filter carrying the prefix - so filters for services that
    were since dropped from the list are removed too."""
    if name in service_names:
        return True
    return bool(FILTER_PREFIX) and name.startswith(FILTER_PREFIX)


def remove_filters(view):
    """Take this tool's filters off the view (or its template). The filters stay
    in the project, so other views that use them are not affected."""
    names = set(clean_name(FILTER_PREFIX + r['title']) for r in read_services(SERVICES, []))
    removed = []
    with revit.Transaction("Remove Fabrication Service Filters"):
        for fid in list(view.GetFilters()):
            f = doc.GetElement(fid)
            if f is not None and is_service_filter(f.Name, names):
                view.RemoveFilter(fid)
                removed.append(f.Name)
    output.print_md("## Fabrication Service Filters")
    output.print_md("**{}:** removed {} service filter(s). Other filters were left alone, and "
                    "the filters are still in the project for other views.".format(
                        view.Name, len(removed)))
    if not removed:
        forms.alert("No service filters are applied to '{}'.".format(view.Name),
                    title="Service Filters")


def target_view(action="Add the filters to"):
    view = doc.ActiveView
    tid = view.ViewTemplateId
    if tid != DB.ElementId.InvalidElementId:
        tpl = doc.GetElement(tid)
        non_controlled = set(i.Value for i in tpl.GetNonControlledTemplateParameterIds())
        if DB.ElementId(DB.BuiltInParameter.VIS_GRAPHICS_FILTERS).Value not in non_controlled:
            use_tpl = forms.alert(
                "The view template '{}' controls V/G Filters for this view.\n\n"
                "{} the TEMPLATE? This changes every view using it.".format(tpl.Name, action),
                yes=True, no=True)
            return tpl if use_tpl else None
    if not view.AreGraphicsOverridesAllowed():
        forms.alert("The active view '{}' doesn't allow graphic overrides.".format(view.Name))
        return None
    return view


# =============================== MAIN =================================
choice = forms.CommandSwitchWindow.show(
    [CHOICE_LINES, CHOICE_FILL, CHOICE_BOTH, CHOICE_REMOVE],
    message="Color Fabrication Service filters with:")
if not choice:
    script.exit()

if choice == CHOICE_REMOVE:
    view = target_view("Remove the service filters from")
    if view is not None:
        remove_filters(view)
    script.exit()

color_lines = choice in (CHOICE_LINES, CHOICE_BOTH)
color_fill = choice in (CHOICE_FILL, CHOICE_BOTH)

pid, storage, cat_ids, service_label = pick_service_parameter()
if pid is None:
    forms.alert("'Fabrication Service' isn't a filterable parameter for the selected categories.",
                exitscript=True)

view = target_view()
if view is None:
    script.exit()

report = []
rows = read_services(SERVICES, report)

services = []
if storage == DB.StorageType.Integer:
    cfg = DB.FabricationConfiguration.GetFabricationConfiguration(doc)
    services = [(s.Name, s.ServiceId) for s in cfg.GetAllLoadedServices()] if cfg else []

solid = next((fp for fp in DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement)
              if fp.GetFillPattern().IsSolidFill), None)
solid_id = solid.Id if solid else None
if color_fill and solid_id is None:
    report.append("WARNING: no solid fill pattern found - only lines will be colored.")

existing = dict((f.Name, f) for f in
                DB.FilteredElementCollector(doc).OfClass(DB.ParameterFilterElement))
cat_list = List[DB.ElementId](cat_ids)

# Filter highest in the list wins. CONTAINS: longest text first so specific
# services ("Pumped Storm Drain") sit above general ones ("Drain").
if MATCH_MODE.upper() == "CONTAINS":
    ordered = sorted(rows, key=lambda r: len(match_text(r)), reverse=True)
else:
    ordered = [r for r in rows if not r['prefix']] + [r for r in rows if r['prefix']]

created = updated = 0
with revit.Transaction("Fabrication Service Filters ({})".format(choice)):
    for row in ordered:
        name = clean_name(FILTER_PREFIX + row['title'])
        try:
            elem_filter = build_element_filter(row, pid, storage, services)
            if elem_filter is None:
                report.append("SKIPPED (no loaded service matches): " + row['title'])
                continue
            if name in existing:
                pfe = existing[name]
                pfe.SetCategories(cat_list)
                pfe.SetElementFilter(elem_filter)
                updated += 1
            else:
                pfe = DB.ParameterFilterElement.Create(doc, name, cat_list, elem_filter)
                existing[name] = pfe
                created += 1
            # Remove and re-add so the filters keep the order above on every run
            if view.IsFilterApplied(pfe.Id):
                view.RemoveFilter(pfe.Id)
            view.AddFilter(pfe.Id)
            view.SetFilterVisibility(pfe.Id, True)
            view.SetFilterOverrides(pfe.Id, make_overrides(row['rgb'], solid_id,
                                                           color_lines, color_fill))
        except Exception as e:
            report.append("ERROR on '{}': {}".format(row['title'], e))

output.print_md("## Fabrication Service Filters")
output.print_md("**View:** {}  |  **Coloring:** {}  |  **Parameter:** {}".format(
    view.Name, choice, service_label))
output.print_md("**Created:** {}  |  **Updated:** {}".format(created, updated))
if report:
    output.print_md("### Notes")
    for line in report:
        print(line)
