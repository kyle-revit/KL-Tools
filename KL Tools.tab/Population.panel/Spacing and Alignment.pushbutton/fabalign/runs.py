# -*- coding: utf-8 -*-
"""Revit layer: turn selected FabricationParts into runs, and move them.

A run = selected fabrication parts that are connected to each other
(straights + fittings). Each run moves as one rigid unit. Connections from a
moving run to anything NOT in that run are disconnected before moving, so
unselected parts stay where they are.
"""
from Autodesk.Revit.DB import (
    BuiltInParameter, ConnectorProfileType, ConnectorType, ElementId,
    ElementTransformUtils, FabricationPart, Level, MEPSystem, ReferencePlane, XYZ,
)
try:
    from Autodesk.Revit.DB import InsulationLiningBase
except ImportError:  # pragma: no cover
    InsulationLiningBase = None
from Autodesk.Revit.UI.Selection import ISelectionFilter
from System.Collections.Generic import List

from fabalign import ops
from fabalign.units import parse_size_string

FT_PER_IN = 1.0 / 12.0


# ---------------------------------------------------------------- filters
def is_fab_candidate(el):
    if not isinstance(el, FabricationPart):
        return False
    try:
        return not el.IsAHanger()
    except Exception:
        return True


def is_fab_straight(el):
    try:
        return is_fab_candidate(el) and el.IsAStraight()
    except Exception:
        return False


def is_insulation(el):
    """Hosted insulation (pipe/duct/fabrication insulation element)."""
    if el is None:
        return False
    if InsulationLiningBase is not None and isinstance(el, InsulationLiningBase):
        return True
    try:
        return el.Category is not None and 'Insulation' in el.Category.Name \
            and hasattr(el, 'HostElementId')
    except Exception:
        return False


def resolve_fab(el, doc):
    """The fabrication part for a picked element: the part itself, or the
    host part when hosted insulation was picked. None otherwise."""
    if is_fab_candidate(el):
        return el
    if is_insulation(el):
        try:
            host = doc.GetElement(el.HostElementId)
        except Exception:
            host = None
        if is_fab_candidate(host):
            return host
    return None


class FabPartFilter(ISelectionFilter):
    """Allows fabrication parts and their hosted insulation."""

    def __init__(self, doc, straights_only=False):
        self.doc = doc
        self.straights_only = straights_only

    def AllowElement(self, el):
        part = resolve_fab(el, self.doc)
        if part is None:
            return False
        return is_fab_straight(part) if self.straights_only else True

    def AllowReference(self, ref, pt):
        return False


class RefPlaneFilter(ISelectionFilter):
    def AllowElement(self, el):
        return isinstance(el, ReferencePlane)

    def AllowReference(self, ref, pt):
        return False


# ---------------------------------------------------------------- connectors
def _connectors(el):
    try:
        return list(el.ConnectorManager.Connectors)
    except Exception:
        return []


def _end_connectors(el):
    return [c for c in _connectors(el) if c.ConnectorType == ConnectorType.End]


def _physical_refs(conn):
    """Physical connectors this connector is attached to."""
    out = []
    if not conn.IsConnected:
        return out
    for ref in list(conn.AllRefs):
        try:
            if ref.ConnectorType == ConnectorType.Logical:
                continue
            owner = ref.Owner
            if owner is None or owner.Id == conn.Owner.Id:
                continue
            if isinstance(owner, MEPSystem):
                continue
            out.append(ref)
        except Exception:
            continue
    return out


def _key(el):
    return str(el.Id)  # ElementId.ToString() -> numeric id (works 2024-2026+)


def cluster_parts(parts):
    """Connected components among the given parts -> list of lists."""
    by_id = dict((_key(p), p) for p in parts)
    seen, clusters = set(), []
    for pid in by_id:
        if pid in seen:
            continue
        stack, comp = [pid], []
        seen.add(pid)
        while stack:
            cur = by_id[stack.pop()]
            comp.append(cur)
            for c in _connectors(cur):
                for ref in _physical_refs(c):
                    oid = _key(ref.Owner)
                    if oid in by_id and oid not in seen:
                        seen.add(oid)
                        stack.append(oid)
        clusters.append(comp)
    return clusters


# ---------------------------------------------------------------- sizes
def _param_double(el, bip_name=None, name=None):
    p = None
    try:
        if bip_name and hasattr(BuiltInParameter, bip_name):
            p = el.get_Parameter(getattr(BuiltInParameter, bip_name))
        if (p is None or not p.HasValue) and name:
            p = el.LookupParameter(name)
        if p is not None and p.HasValue:
            v = p.AsDouble()
            return v if v > 0 else None
    except Exception:
        pass
    return None


def resolve_od(part, conn, grid):
    """Outside diameter (feet) and where it came from."""
    nominal = None
    try:
        nominal = parse_size_string(part.Size)
    except Exception:
        pass
    if nominal is None:
        nominal = conn.Radius * 2.0 * 12.0
    od_in = grid.lookup_od(nominal)
    if od_in:
        return od_in * FT_PER_IN, 'grid'
    od = _param_double(part, 'FABRICATION_PART_DIAMETER_OUT', 'Outside Diameter')
    if od:
        return od, 'parameter'
    return conn.Radius * 2.0, 'connector'


def insulation_thickness(part):
    """Insulation thickness (feet): the part's own fabrication insulation or
    hosted insulation elements, whichever is thicker."""
    t = 0.0
    try:
        if part.HasInsulation:
            t = max(t, part.InsulationThickness)
    except Exception:
        pass
    if InsulationLiningBase is not None:
        try:
            doc = part.Document
            for iid in InsulationLiningBase.GetInsulationIds(doc, part.Id):
                ins = doc.GetElement(iid)
                try:
                    t = max(t, ins.Thickness)
                except Exception:
                    pass
        except Exception:
            pass
    return max(0.0, t)


# ---------------------------------------------------------------- runs
def _tuple(xyz):
    return (xyz.X, xyz.Y, xyz.Z)


class Run(object):
    """Geometry of one run, built from its longest selected straight."""

    def __init__(self, parts, grid, include_insulation):
        self.parts = list(parts)
        self.ids = [p.Id for p in self.parts]
        straights = [p for p in self.parts if is_fab_straight(p)]
        if not straights:
            raise ValueError('no straight')
        best, best_len, ends = None, -1.0, None
        for s in straights:
            ec = _end_connectors(s)
            if len(ec) < 2:
                continue
            ln = ec[0].Origin.DistanceTo(ec[1].Origin)
            if ln > best_len:
                best, best_len, ends = s, ln, ec
        if best is None or best_len < 1e-6:
            raise ValueError('no straight with two end connectors')
        self.straight = best
        p0, p1 = ends[0].Origin, ends[1].Origin
        self.origin = _tuple(p0.Add(p1).Multiply(0.5))
        self.start_mid = self.origin  # position before any move (for verification)
        self.note = u''               # per-run detail for the report
        self.direction = _tuple(p1.Subtract(p0).Normalize())
        self.label = u'%s (Id %s)' % (best.Name, best.Id)

        conn = ends[0]
        self.insulation = insulation_thickness(best)  # always known, used if ticked
        ins = self.insulation if include_insulation else 0.0
        self.size_source = None
        if conn.Shape == ConnectorProfileType.Round:
            od, self.size_source = resolve_od(best, conn, grid)
            self._round_half = od / 2.0 + ins
            self._rect = None
        else:
            cs = conn.CoordinateSystem
            self._round_half = None
            self._rect = (cs.BasisX, cs.BasisY, conn.Width / 2.0 + ins, conn.Height / 2.0 + ins)
        # vertical extent never depends on the lateral axis
        if self._rect:
            bx, by, hw, hh = self._rect
            self.half_v = abs(bx.Z) * hw + abs(by.Z) * hh
        else:
            self.half_v = self._round_half
        self.half_lat = self.half_v
        if not ops.is_vertical(self):
            self.set_lateral_axis(ops.lateral_axis(self.direction))

    def set_lateral_axis(self, n):
        if self._rect:
            bx, by, hw, hh = self._rect
            nn = XYZ(n[0], n[1], n[2])
            self.half_lat = abs(bx.DotProduct(nn)) * hw + abs(by.DotProduct(nn)) * hh
        else:
            self.half_lat = self._round_half

    def __repr__(self):
        return self.label


def attach_fittings(clusters, exclude_keys=()):
    """Add unselected fittings connected to each cluster so they move with it.

    Walks outward from each cluster through fabrication fittings (elbows,
    offsets, couplings, tees - anything that isn't a straight or hanger) and
    stops at straights, so the break happens at the next unselected pipe.
    Selected pipe on both sides of a fitting (e.g. the main run through a tee
    where a branch comes off) is joined into ONE run through that fitting, so
    it moves as a unit and stays connected.
    Returns (new clusters, number of fittings added).
    """
    taken = set()
    for comp in clusters:
        taken.update(_key(p) for p in comp)
    taken.update(exclude_keys)
    owner = {}
    for idx, comp in enumerate(clusters):
        for p in comp:
            owner[_key(p)] = idx
    parent = list(range(len(clusters)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    claims, found = {}, []
    for idx, comp in enumerate(clusters):
        extra, seen = [], set(_key(p) for p in comp)
        stack = list(comp)
        while stack:
            cur = stack.pop()
            for c in _connectors(cur):
                for ref in _physical_refs(c):
                    other = ref.Owner
                    k = _key(other)
                    if k in seen:
                        continue
                    if k in owner and owner[k] != idx:
                        # reached another selected cluster through fittings
                        parent[find(owner[k])] = find(idx)
                        continue
                    if k in taken:
                        continue
                    if not is_fab_candidate(other) or is_fab_straight(other):
                        continue  # pipes (and non-fab elements) are where we stop
                    seen.add(k)
                    extra.append(other)
                    claims.setdefault(k, set()).add(idx)
                    stack.append(other)
        found.append(extra)
    # a fitting claimed by several clusters joins them as well
    for k, idxs in claims.items():
        idxs = list(idxs)
        for i in idxs[1:]:
            parent[find(i)] = find(idxs[0])
    groups, order = {}, []
    for idx, comp in enumerate(clusters):
        root = find(idx)
        if root not in groups:
            groups[root] = ([], set())
            order.append(root)
        parts, keys = groups[root]
        for p in list(comp) + found[idx]:
            pk = _key(p)
            if pk not in keys:
                keys.add(pk)
                parts.append(p)
    out = [groups[r][0] for r in order]
    added = len(claims)
    return out, added


def build_runs(parts, grid, include_insulation, with_fittings=False, exclude_keys=()):
    """-> (runs, warnings). with_fittings: also move connected fittings."""
    runs, warnings = [], []
    clusters = cluster_parts(parts)
    if with_fittings:
        clusters, _ = attach_fittings(clusters, exclude_keys)
    for comp in clusters:
        try:
            runs.append(Run(comp, grid, include_insulation))
        except ValueError:
            warnings.append(u'Skipped %d selected part(s) with no straight segment '
                            u'(e.g. Id %s).' % (len(comp), comp[0].Id))
    return runs, warnings


def run_level_z(run, doc):
    """Project elevation of the run's reference level, or None."""
    for part in [run.straight] + run.parts:
        lid = part.LevelId
        if lid is None or lid == ElementId.InvalidElementId:
            for bip in ('FABRICATION_LEVEL_PARAM', 'RBS_START_LEVEL_PARAM'):
                if hasattr(BuiltInParameter, bip):
                    p = part.get_Parameter(getattr(BuiltInParameter, bip))
                    if p is not None and p.HasValue:
                        lid = p.AsElementId()
                        break
        if lid is not None and lid != ElementId.InvalidElementId:
            lvl = doc.GetElement(lid)
            if isinstance(lvl, Level):
                return lvl.ProjectElevation
    return None


def current_mid(run):
    """Live midpoint of the run's longest straight, as (x, y, z)."""
    ec = _end_connectors(run.straight)
    if len(ec) < 2:
        return None
    return _tuple(ec[0].Origin.Add(ec[1].Origin).Multiply(0.5))


def move_blockers(run):
    """Reasons Revit may refuse to move parts of this run."""
    reasons = []
    for p in run.parts:
        try:
            if p.Pinned:
                reasons.append(u'Id %s is pinned' % p.Id)
        except Exception:
            pass
        try:
            if p.GroupId is not None and p.GroupId != ElementId.InvalidElementId:
                reasons.append(u'Id %s is in a group' % p.Id)
        except Exception:
            pass
    return reasons


TOP_PARAM = 'Upper End Top Elevation'
BOTTOM_PARAM = 'Lower End Bottom Elevation'


def end_elevation(run, align_top):
    """Current value (feet) of the run's Upper End Top Elevation (top) or
    Lower End Bottom Elevation (bottom) parameter, read from its longest
    straight. These parameters exclude insulation. None if not found."""
    name = TOP_PARAM if align_top else BOTTOM_PARAM
    for part in [run.straight] + [p for p in run.parts if is_fab_straight(p)]:
        try:
            p = part.LookupParameter(name)
            if p is not None and p.HasValue:
                return p.AsDouble()
        except Exception:
            continue
    return None


# ---------------------------------------------------------------- moving
def move_runs(doc, moves):
    """moves: list of (Run, XYZ delta). Call inside a transaction.

    Disconnects each moving run from every part outside the run, then moves it.
    Hosted insulation follows its host pipe automatically.
    Returns (connections broken, list of (run, error) that failed to move).
    """
    broken, failed = 0, []
    for run, delta in moves:
        if delta.GetLength() < ops.MOVE_TOL:
            continue
        own = set(_key(p) for p in run.parts)
        for part in run.parts:
            for c in _connectors(part):
                for ref in _physical_refs(c):
                    if _key(ref.Owner) in own:
                        continue
                    try:
                        c.DisconnectFrom(ref)
                        broken += 1
                    except Exception:
                        pass
        try:
            ElementTransformUtils.MoveElements(doc, List[ElementId](run.ids), delta)
        except Exception as ex:
            failed.append((run, ex))
    return broken, failed
