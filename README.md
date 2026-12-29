# KL Tools (pyRevit, Revit 2025)

pyRevit tools for **MEP fabrication pipe**, on the **KL Tools** tab:

| Panel | Buttons |
|---|---|
| **Population** | Spacing and Alignment, Multi-Run Select |
| **Supports** | Hanger Settings (panel button), Place Hangers, Place Trapeze, Place Seismic Braces (Shift+Click = Seismic Brace Settings), Check Hanger Spacing (Shift+Click = rules / clear colors) |
| **Views** | Service Filters |
| **Annotate** | Cascade Tags, Auto Tag (Shift+Click = settings) |
| **HDH** | CP Hanger Desc, Insert Type (run CP Hanger Desc first) |

## Install
Tested with pyRevit 7.1 on Revit 2025.5. This repository **is** the extension: its top level holds the
`KL Tools.tab` folder, `lib`, `extension.yaml` and `extension.json`, which is the layout pyRevit expects
when it installs an extension from a git URL.

**Option A - pyRevit CLI (recommended; makes updating easy).** Close Revit, open a Command Prompt and run:

```
pyrevit extend ui "KL Tools" https://github.com/kyle-revit/KL-Tools.git --branch=main
```

pyRevit clones the repo into its extensions folder as `KL Tools.extension`. Start Revit and the
**KL Tools** tab appears.

**To update later**, close Revit and run:

```
pyrevit extensions update "KL Tools"
```

(or use the **pyRevit → Extensions** window, select KL Tools and click *Update*).

**Option B - download the ZIP.** On GitHub click **Code → Download ZIP**, extract it, rename the extracted
folder to `KL Tools.extension`, and put it in `%APPDATA%\pyRevit\Extensions` (replacing any old copy).
Then click **pyRevit → Reload**. The folder name must end in `.extension`.

Check that pyRevit sees it with `pyrevit env`: KL Tools should be listed with **Type: UIExtension**.

Your own hanger and trapeze settings are kept in `%APPDATA%\pyRevit\KL Tools`, outside the extension,
so updating never overwrites them (see below). Seismic rules are stored in each Revit model.

Notes for pyRevit 6/7:
- `extension.yaml` and `extension.json` are required. Without them pyRevit lists the extension as `Type: Unknown` and doesn't load it.
- Shared helpers for the hanger and trapeze tools are in `lib/`. The Spacing and Alignment helpers (`fabalign`) and the seismic helpers (`seismic`) live inside their button folders. Seismic Brace Settings is the Place Seismic Braces button's `config.py` (Shift+Click).
- Revit 2025 runs on .NET 8, so the WPF scripts reference the WPF assemblies explicitly.

Uses pyRevit's default IronPython engine. The hanger and trapeze tools are documented in their own button tooltips and settings files (`hanger_settings.csv`, `trapeze_settings.json`).

## Hanger and trapeze tools
- **Settings location:** the hanger rules (`hanger_settings.csv`) and trapeze settings (`trapeze_settings.json`) are kept in your user folder, `%APPDATA%\pyRevit\KL Tools`, so replacing or updating this extension never overwrites them. The copies inside the button folders are only starting points: they're copied there the first time a tool runs, and ignored after that. To share rules with someone, send them the files from that folder. The files in this repository are the **defaults**: a new user starts with them, and **Reset to Defaults** (in Hanger Settings, and in the Place Trapeze settings via Shift+Click) replaces your copy with them, keeping your previous copy as a `.bak` file. Updating the defaults here does not change anyone's existing settings until they reset.
- **Pipework only:** Place Hangers and Place Trapeze only work on MEP Fabrication **pipework** straights. Ductwork, containment and fabrication hangers are ignored, even in "All pipe in this view".
- **Structural framing check:** structure is identified by the **Structural Framing** category (host model and visible links), never by element or material names.
- **Existing hangers:** a new hanger is skipped only if an existing hanger is on the *same pipe line* within the rule's MinHangerGap. Hangers on neighbouring parallel pipes no longer block it.
- **Existing trapezes:** a trapeze is skipped only if one is already within 6" in plan **at the same tier** (bottom elevation within 2"), so stacked racks each get their own trapezes.
- **Elevations** are measured from each level's internal elevation, so hangers and trapezes land correctly even when the project base point or survey point isn't at elevation 0.

## Project files
`icon.png` (the button icon) is binary and isn't stored in the project. Any 96×96 PNG named `icon.png` in the button folder works, or the button shows without an icon.

---

# Spacing and Alignment

## What counts as a "run"
- Selected fabrication parts that connect to each other (straights plus fittings) form **one run** and move together as a rigid unit.
- **Move connected fittings** (option, on by default): unselected fittings connected to a moving run (elbows, offsets, couplings, tees) move with it, still attached. The tool follows chains of fittings and stops at the next pipe. If selected pipe is on both sides of a fitting (for example the main pipe through a tee where a branch comes off, or two pipes joined by an offset), they become one run and move together through that fitting, so it stays connected. Only the unselected pipe (such as the branch) is disconnected.
- Any connection from a moving run to anything outside it (usually the next unselected pipe) is **disconnected** first, so unselected pipes never shift.
- A run's elevation and size come from its longest selected straight.
- Hangers can't be selected, because moving them would break the rod geometry.
- **Insulation:** clicking hosted insulation selects the pipe it's on. Selecting both the pipe and its insulation counts once, and the insulation moves with the pipe. The insulation thickness comes from the pipe's own fabrication insulation or from its hosted insulation, whichever is thicker.

## Modes
**Apply Elevation Alignment** and **Apply Run Spacing** are checkboxes. Tick either one, or both. With both ticked, one pass sets the elevations and then spaces the runs, as a single undo step.

## Elevation Alignment
| Target | Workflow |
|---|---|
| **Run** | Pick the stationary straight → pick the runs → **Finish** |
| **Edge** | Pick the runs → **Finish** → pick an edge (use a section or elevation view) |
| **Offset** | Pick the runs → **Finish**. Each run's Upper End Top / Lower End Bottom Elevation is set to the value |
| **Reference Plane** | Pick the runs → **Finish** → pick a *horizontal* reference plane |

**Selecting the runs:** click parts one by one or drag a window across them, then click **Finish**. Pipe, fittings and insulation are all picked up; hangers and anything that isn't a fabrication part are ignored, so a window can be dragged across a whole area. Or **preselect** the pipe and fittings before clicking the button: the dialog says how many parts it will use, and the first pass moves them without asking (you are still asked for the stationary run when the target needs one). If the preselection includes the stationary run, its connected parts stay put.

**Align to Top** puts the top of each run at the target. **Align to Bottom** puts the bottom at the target. Elevation alignment needs horizontal runs.

**Offset field**
- With the **Offset** target, it's labeled *Elevation* and sets each run's **Upper End Top Elevation** (Align to Top) or **Lower End Bottom Elevation** (Align to Bottom) to the value entered. The run moves by the difference from the parameter's current value. These parameters exclude insulation. With **Include Insulation** ticked, the outside of the insulation is placed at the value instead: the parameter is set to the value − insulation thickness (top) or + insulation thickness (bottom).
- With **Run**, **Edge** or **Reference Plane**, it's labeled *Offset*: the run's top or bottom goes this far from the target (+ up, − down; default 0").

The two values are remembered separately.

## Run Spacing
Pick the stationary straight → pick the runs → **Finish**. Runs are spaced outward from the stationary run on both sides, keeping their order. Spacing is horizontal only; elevations don't change.

- **Edge to Edge – Gap**: outside edge to outside edge = Gap.
- **Center to Center – Equal Spacing**: fixed center-to-center value.
- **Center to Center – Dynamic Spacing**: center-to-center = OD₁/2 + **Padding** + OD₂/2. The outside diameters come from the **Configure Spacing** grid (nominal size → OD). If a size isn't in the grid, the part's own outside diameter is used, and you're told when this happens.
- **Rounding** (Edge to Edge and Dynamic): the center-to-center distance is rounded **up** to 1/8", 1/4", 1/2" or 1", so the Gap acts as a minimum. Choose 0" to turn rounding off.

The grid can be edited, imported or exported (CSV: `nominal,outside diameter` in inches), and reset to the default chart.

## Options
- **Align Multiple Rows**: runs are grouped into rows (tiers) by overlapping elevation.
  - *Spacing*: each row is spaced separately, starting from the stationary run's horizontal position. A run directly above or below the stationary run anchors its row.
  - *Elevation (Run target)*: the stationary run's row aligns to the stationary run. Each other row aligns to its run that is horizontally closest to the stationary run.
- **Continuous Alignment**: keeps prompting for new selections with the same settings until you press ESC.
- **Move connected fittings (elbows, offsets) with runs**: see *What counts as a "run"*. Untick it to move only the parts you select.
- **Include Insulation**: adds insulation thickness to the run size used in alignment and spacing.
- **Show detailed report after each pass**: lists every run's part IDs (including fittings that moved with it), size, insulation, elevation parameters and whether it moved.
- **Run Place Trapeze on the aligned pipes afterwards**: after each pass, the moved pipes (and the stationary run) are selected and the **Place Trapeze** button runs on them, opening its own options window. Cancel that window to skip trapezes for that pass. The option is greyed out if the Place Trapeze button isn't in the same extension.

After each pass (or after ESC in continuous mode), the dialog reopens with your settings, so you can keep going. Click **Cancel** to exit. Settings and the grid are remembered between sessions.

## Limitations
- All selected runs must be parallel. Vertical runs aren't supported.
- Without Align Multiple Rows, a run directly above or below the stationary run (a stacked run) isn't spaced.
- Equal center-to-center spacing can make runs overlap. Check the result visually.
- Each pass is one undo step (Ctrl+Z).
- Nominal size is read from the part's *Size* (e.g. `1 1/4"ø`), or from its connector diameter if that fails.

---

# Multi-Run Select

Modeled on eVolve Electrical's *Multi-Run Select* quick tool. It selects every element in one or more runs. It only changes the selection; nothing in the model is modified.

## Workflow
1. Click **Population → Multi-Run Select**.
2. Window, crossing or click any part of one or more runs.
3. Click **Finish** on the Options Bar. Every element connected to those runs is selected.

If run elements are already selected when you click the button, they are used and the pick step is skipped.

**SHIFT+Click** the button to also select the equipment, boxes, panels or fixtures the runs end at. The walk never continues past them.

## What counts as a run
- **Fabrication parts**: pipework, ductwork and containment (straights, fittings and so on).
- **Native MEP**: conduit, cable tray, duct, pipe, flex duct/pipe, and their fittings and accessories.
- Clicking hosted insulation picks the part it's on.
- **Hangers** are never selected.
- Only physical connections are followed. Logical and system connections are ignored.

---

# Seismic Braces

The **Place Seismic Braces** button on the **Supports** panel places transverse and longitudinal seismic braces (Generic Model families) on **MEP fabrication pipe**.

## Seismic Brace Settings (Shift+Click Place Seismic Braces)
**Shift+Click** the Place Seismic Braces button to open the settings. One rule set per project, saved in the Revit model. **Export** and **Import** a `.json` file to reuse it on other projects.
- **Spacing Table:** one row per pipe material and nominal size range. Columns: max transverse spacing, max longitudinal spacing, max distance from an end or turn (separately for transverse and longitudinal), and offset from hanger. The first matching row wins. Pipe that matches no row is exempt (that's how the size exemption works). Material text matches anywhere in the pipe's fabrication material name; blank or `*` matches any.
- **Families & Rules:** brace family and type for each brace, which family axis the brace arm points along, brace angle (45°), min rod length (shorter = exempt), min run length, "one brace counts for two" and its distance from the turn, max slide to avoid framing, clearance, fallback slab depth, existing-brace tolerance, and whether insulation is included in the clamp diameter.
- **Area of Influence:** values written to every brace placed.
- **The shipped spacing values are placeholders.** Replace them with the manufacturer's numbers.

## Place Seismic Braces
1. Click the button, then choose **Selected pipe** or **All pipe in active view**.
2. A progress bar shows each stage (finding runs and hangers, checking existing braces and slabs, placing longitudinal then transverse braces). Click **Cancel** to stop: everything from that run is undone and nothing is placed.
3. The braces are placed in one undo step, and a report opens.

How it works:
- **Runs:** straight pipe joined through couplings or other inline fittings. A tee does not break the main pipe: the run continues straight through it, so no braces are added either side of a branch. The branch leg is its own run, ending at the tee. 90° turns and elevation changes end a run. Vertical risers are skipped (there are no 4-way braces).
- **Exemptions:** no matching table row, run shorter than the minimum, or rod length (slab underside to top of pipe) under the minimum.
- **Plan:** longitudinal braces first, then transverse. The first brace goes within the "max from end/turn" distance, gaps stay under the max spacing, and the last brace is within the end distance. Braces are placed at the **offset from a hanger** on the run (see the hanger note below). If there's no hanger in reach, the brace is placed anyway and flagged.
- **Longitudinal vs transverse:** each type is planned on its own spacing from the table, so longitudinal braces are usually fewer. The two can land at the same hanger.
- **Arm direction** is measured from the placed brace's own geometry (toward the top attachment), so the family's internal axes don't matter. The arm-axis settings are only a fallback.
- **Existing braces turned the wrong way** (a transverse brace along the pipe, or a longitudinal brace across it) are rotated to the correct direction, and the report notes it.
- **One brace counts for two** (option): at a 90° turn, a brace within the set distance of the turn serves both legs. Where a branch leg meets the main pipe, a main-pipe brace within that distance of the tee counts for the branch too. A longitudinal brace on one leg is the transverse brace for the pipe past the turn, and a transverse brace is the longitudinal one. So a corner normally gets one brace per leg.
- **Existing braces** of the two families on a run count toward the rules. They're kept, and only the gaps are filled.
- **Slab:** found by a ray straight up through floors and roofs, including linked ones, in a 3D view (the active 3D view, or `{3D}`). Thickness = top face − bottom face. If no slab is found, the level above minus the fallback depth is used, and the brace is flagged.
- **Orientation:** braces start pointing **south-west** (project north). Transverse braces are square to the pipe, longitudinal braces run along it.
- **Clashes:** walls and structural framing shown in the active view are checked against their real solids along the brace arm, the same way Place Hangers and Place Trapeze check framing. That includes host elements, links and nested links not hidden in the view, inside the crop region, with the clearance setting applied. The tool tries the other side, then slides up to the max slide distance. Anything still clashing is flagged.
- **Parameters written:** Base Level (pipe level), Base Offset 0, Top Level (the level above), Top Offset (to the top of the slab), CP_Middle Structural Depth (slab thickness), Brace_Angle_Desired, Brace_Nominal_Diam_Desired, CP_Hung Object Diameter, CP_Hung Object Bottom Elev (bottom of pipe above the base level), CP_Service / Abbv / Name (copied from the pipe), and the Area of Influence values.

## Report
Flags (problems) are listed first. Tick **Show notes** to also see exemptions, flips, slides and shared braces. **Zoom To Selected** selects and zooms to the brace and pipe in the highlighted rows. **Select in Revit & Close** leaves them selected.

## Assumptions to confirm on the first test
- The family's insertion point is the center of the riser clamp. The arm direction is measured from the brace geometry.
- CP_Hung Object Bottom Elev is measured from the base level.
- Hangers are found two ways: fabrication hangers hosted on the run, and Generic Model families whose name starts with **Hanger_** (changeable under *Families & Rules*) sitting on the pipe. Families with "Seismic" in the name are never treated as hangers.


## Check Hanger Spacing
Checks **MEP Fabrication Hanger** spacing on selected fabrication pipe against the plumbing code
table (UPC/CPC Table 313.3 - horizontal). Select pipe (click or window; hangers, fittings and
insulation are fine), or preselect it, then click the button.

- **Runs:** straight pipe joined by couplings or straight through tees. Elbows and elevation
  changes end a run. Vertical pipe is skipped.
- **Hangers counted:** only **MEP Fabrication Hangers** (including fabrication trapezes) - hosted
  on the pipe, or with the pipe sitting in/on them (so a trapeze carrying several pipes counts
  for each). Generic Model hangers and trapezes (e.g. from Place Hangers / Place Trapeze) are
  ignored. A pipe a hanger's rod merely passes is not counted as supported. Fabrication
  trapezes (e.g. *Trapeze - Galv 1.625 Strut - #2 Cable*) are recognised by category and name -
  some don't report themselves as hangers to the Revit API - and count for every pipe sitting
  within 12" above the strut bottom (room for insulation and saddles). A trapeze right by a pipe
  that just misses that height is listed as **Not counted** so you can check it.
- **Trapezes:** the span between two trapezes that carry several pipes uses the spacing of the
  **smallest pipe** on both trapezes - but never more than a pipe's own limit (4" cast iron on
  trapezes with 2" steel is still held to 10'). Each over-long span is listed once, not once per
  pipe.
- **Max spacing** between hangers by material and size, and across elbows/fittings to the next
  selected run. A run end with nothing selected beyond it needs its last hanger within the max
  spacing of the end. Runs with no hangers are flagged.
- **Cast iron:** measured from the **end of each pipe**: every pipe longer than 4' needs a hanger
  **on that pipe** within 18" of each of its ends (at couplings and at fittings). A hanger on the
  next pipe past the coupling doesn't count for it; one on the coupling itself counts for both.
  Where pieces are 4' or shorter, every other joint may go unsupported. The max 10' between
  hangers is checked too.
- **Results:** hangers with an issue turn **red** and pipe missing a hanger **orange** in the
  active view, and a list opens. Click an issue to select it, double-click (or Zoom to selected)
  to zoom. Revit stays usable while the list is open. Running the check again resets the old
  colors first.
- **Shift+Click:** edit the rules (Excel), show them, reset them to the defaults, or clear the
  colors in the current view.
- **Rules file:** `hanger_spacing_rules.csv`, kept in `%APPDATA%\pyRevit\KL Tools` like the other
  settings. Columns: Material (text in the fabrication material name), MaxSize_in,
  MaxSpacing_ft, EndMax_in and EachJointOver_ft (cast iron), Note. First matching row wins.
  Materials not in the table (e.g. PVC) are reported as not checked.


## Auto Tag
Places tags in the active **plan view** - by category, or on the elements you selected first.

- **Which tag:** a *family / type* rule wins (exact type first, then the family with "(any type)"),
  otherwise the category's tag. Fabrication parts use the family / type shown in their properties
  (e.g. *Trapeze - Galv 1.625 Strut - #2 Cable* / *Default*). Elements that already have their tag
  type in the view are skipped.
- **Leader:** *None*, *When needed* (only if there's no clear spot right at the element) or
  *Always*, never longer than the **max leader length** (paper inches). Both are chosen each run
  and remembered.
- **No overlaps:** each tag is kept clear (plus a small gap) of the tags it just placed, existing
  tags, text notes, dimensions, generic annotations and room tags; its leader doesn't cross those
  or other leaders. Pipes and other line elements are tried at several points along their length.
- **Keep tags off model elements** (option, on by default, remembered): tags also stay off pipe,
  duct, hangers, equipment, walls, framing etc. - line elements use their real width (insulation
  included on fabrication parts). Leaders may cross elements when there's no other way. Floors,
  ceilings, roofs, rooms/spaces, levels, grids, linked models and anything over 8" on paper are ignored.
- **When there's no clear spot:** the tag goes at the least crowded spot and is listed at the end
  (**Overlap** = touching other annotation, **On element** = clear of annotation but on a model
  element), with elements that have no tag set (**No tag set**). Click a row to select, double-click
  or *Zoom to selected* to zoom; Revit stays usable while the list is open.
- **Progress bar with Cancel** - Cancel undoes the whole run.
- **Shift+Click - settings** (per user, `%APPDATA%\pyRevit\KL Tools\auto_tag_settings.json`, with
  Reset to Defaults): *Tag per category* (tag type, and whether it's ticked by default),
  *Tag per family / type* rules, and *Defaults* (leader, max leader length, clear space, keep off model elements).
