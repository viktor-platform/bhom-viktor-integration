# Runs inside Revit through the pyRevit Agent Runtime (CPython engine, query mode).
# pyRevit provides `doc`, `uidoc`, `DB` and `inputs`. The script runs the atomic tool named in inputs["op"]
# and assigns JSON-compatible data to `result`.
#
# Atomic tools:
#   model_info        title, path, active view, levels, linked models
#   list_categories   model categories with element counts
#   list_types        families and types (with counts) of the chosen categories
#   get_elements      elements of a selection set with their bounding box in metres
#   get_bboxes        bounding boxes of given element ids
#   clash_bbox        bounding-box clash candidates between two selection sets, with tolerance / clearance
#   clash_solid       exact solid intersection volume for given element pairs
#
# A selection set is a dict, every key optional, all given keys must match:
#   {"categories": [...], "families": [...], "types": [...], "ids": [...],
#    "exclude": ["family | type", ...], "exclude_families": [...], "exclude_types": [...]}
# exclude drops one exact family+type pair; exclude_families drops every type of a family; exclude_types drops a
# type name in any family.
# Names match exactly (case-insensitive). Everything runs inside functions: top-level comprehensions are
# not reliable in the agent runtime.
import json
from pathlib import Path

FT_TO_M = 0.3048
FT3_TO_CM3 = 28316.846592


def load_inputs(raw):
    path = raw.get("inputs_file")
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return dict(raw)


def eid(element_id):
    return int(element_id.Value)


def to_id(value):
    return DB.ElementId(int(value))


_TYPE_NAMES = {}


def type_info(e):
    """Family and type name of an instance (system families included), cached per type: thousands of elements
    share a few dozen types, and every Python line is traced (slow) in the agent runtime."""
    type_id = e.GetTypeId().Value
    cached = _TYPE_NAMES.get(type_id)
    if cached is None:
        t = doc.GetElement(e.GetTypeId())
        cached = ("", "") if t is None else type_names(t)
        _TYPE_NAMES[type_id] = cached
    return cached


def box_m(bb):
    return ([round(bb.Min.X * FT_TO_M, 4), round(bb.Min.Y * FT_TO_M, 4), round(bb.Min.Z * FT_TO_M, 4)],
            [round(bb.Max.X * FT_TO_M, 4), round(bb.Max.Y * FT_TO_M, 4), round(bb.Max.Z * FT_TO_M, 4)])


NON_PHYSICAL_CATEGORIES = {"lines", "center line", "pipe segments", "analysis display style", "primary contours",
                           "internal origin", "project base point", "survey point", "project information",
                           "switch system", "electrical circuits", "sheets", "raster images", "detail items"}


def is_physical(e):
    """True for elements that occupy space: no lines, sketches, systems, rooms/spaces, imports, view items."""
    cat = e.Category
    if cat is None or cat.CategoryType != DB.CategoryType.Model or not cat.IsVisibleInUI or e.ViewSpecific:
        return False
    name = cat.Name.lower()
    if name.startswith("<") or name.endswith(".dwg") or name in NON_PHYSICAL_CATEGORIES:
        return False
    if isinstance(e, (DB.CurveElement, DB.ImportInstance, DB.MEPSystem, DB.SpatialElement, DB.View)):
        return False
    if isinstance(e, DB.FamilyInstance) and e.SuperComponent is not None:  # nested parts belong to the parent
        return False
    return True


def model_elements():
    """Placed physical model elements."""
    for e in DB.FilteredElementCollector(doc).WhereElementIsNotElementType():
        if is_physical(e):
            yield e


def category_elements(names):
    """Physical elements of the named categories, collected natively by category id (fast)."""
    ids = []
    for cat in doc.Settings.Categories:
        if cat.Name.lower() in names:
            ids.append(cat.Id)
    if not ids:
        return []
    from System.Collections.Generic import List
    id_list = List[DB.ElementId]()
    for cat_id in ids:
        id_list.Add(cat_id)
    multi = DB.ElementMulticategoryFilter(id_list)
    out = []
    for e in DB.FilteredElementCollector(doc).WherePasses(multi).WhereElementIsNotElementType():
        if is_physical(e):
            out.append(e)
    return out


def lower_set(values):
    return set(str(v).strip().lower() for v in (values or []))


def select(spec, excluded=None):
    """Elements matching a selection set. `excluded` (dict) receives "family | type" -> count of dropped elements."""
    spec = spec or {}
    cats, fams, types = lower_set(spec.get("categories")), lower_set(spec.get("families")), lower_set(spec.get("types"))
    no_fams, no_types = lower_set(spec.get("exclude_families")), lower_set(spec.get("exclude_types"))
    no_pairs = set()
    for value in spec.get("exclude") or []:
        parts = [p.strip().lower() for p in str(value).split("|")]
        if len(parts) < 2:
            raise ValueError("exclude entries are 'family | type' (as list_types prints them): %r" % value)
        no_pairs.add((parts[0], parts[1]))
    if spec.get("ids"):
        source = []
        for value in spec["ids"]:
            e = doc.GetElement(to_id(value))
            if e is not None:
                source.append(e)
    elif not cats and not fams and not types:
        raise ValueError("A selection set needs categories, families, types or ids.")
    elif cats:
        source = category_elements(cats)
    else:
        source = model_elements()
    out = []
    for e in source:
        if e.Category is None:
            continue
        if cats and e.Category.Name.lower() not in cats:
            continue
        if fams or types or no_fams or no_types or no_pairs:
            family, type_name = type_info(e)
            family, type_name = family.lower(), type_name.lower()
            if (fams and family not in fams) or (types and type_name not in types):
                continue
            if family in no_fams or type_name in no_types or (family, type_name) in no_pairs:
                if excluded is not None:
                    label = "%s | %s" % type_info(e)
                    excluded[label] = excluded.get(label, 0) + 1
                continue
        out.append(e)
    return out


def describe(e, with_box=True):
    family, type_name = type_info(e)
    row = {"id": eid(e.Id), "category": e.Category.Name if e.Category else "", "family": family, "type": type_name}
    if with_box:
        bb = e.get_BoundingBox(None)
        if bb is None:
            row["min"] = row["max"] = None
        else:
            row["min"], row["max"] = box_m(bb)
    return row


# ---------- atomic tools ----------

def model_info():
    view = doc.ActiveView
    levels = []
    for lv in DB.FilteredElementCollector(doc).OfClass(DB.Level):
        levels.append({"id": eid(lv.Id), "name": lv.Name, "elevation_m": round(lv.Elevation * FT_TO_M, 3)})
    levels.sort(key=lambda r: r["elevation_m"])
    links = []
    for link in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        ld = link.GetLinkDocument()
        links.append({"id": eid(link.Id), "name": link.Name, "loaded": ld is not None})
    return {"title": doc.Title, "path": doc.PathName, "workshared": doc.IsWorkshared,
            "active_view": {"id": eid(view.Id), "name": view.Name, "type": str(view.ViewType)} if view else None,
            "levels": levels, "links": links}


def list_categories():
    counts = {}
    for e in model_elements():
        name = e.Category.Name
        counts[name] = counts.get(name, 0) + 1
    rows = [{"category": k, "count": v} for k, v in counts.items()]
    rows.sort(key=lambda r: (-r["count"], r["category"]))
    return {"categories": rows}


def type_names(t):
    """Family and type name of a type element."""
    family = getattr(t, "FamilyName", "") or ""
    type_name = t.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    type_name = type_name.AsString() if type_name is not None and type_name.HasValue else getattr(t, "Name", "")
    return family, type_name or ""


def list_types(categories, name_contains, limit):
    """Compact "family | type | count" lines per category, optionally filtered by a name substring.
    Loops over the types (dozens) and lets Revit count each type's instances natively, instead of a Python loop
    over every element (thousands, slow under the agent runtime's line tracing). Counts include nested shared
    components, so they can be slightly higher than the clash selection sets."""
    needles = [n.lower() for n in (name_contains or []) if n]
    wanted = lower_set(categories)
    type_param = DB.ElementId(DB.BuiltInParameter.ELEM_TYPE_PARAM)
    counts = {}
    for cat in doc.Settings.Categories:
        if cat.Name.lower() not in wanted:
            continue
        for t in DB.FilteredElementCollector(doc).OfCategoryId(cat.Id).WhereElementIsElementType():
            rule = DB.ParameterFilterRuleFactory.CreateEqualsRule(type_param, t.Id)
            n = (DB.FilteredElementCollector(doc).OfCategoryId(cat.Id).WhereElementIsNotElementType()
                 .WherePasses(DB.ElementParameterFilter(rule)).GetElementCount())
            if n:
                family, type_name = type_names(t)
                key = (cat.Name, family, type_name)
                counts[key] = counts.get(key, 0) + n
    grouped, total = {}, 0
    for (c, f, t), n in sorted(counts.items()):
        text = (f + " " + t).lower()
        if needles and not any(x in text for x in needles):
            continue
        total += 1
        if total <= limit:
            grouped.setdefault(c, []).append(f + " | " + t + " | " + str(n))
    return {"type_count": total, "returned": min(total, limit), "types": grouped}


def get_elements(spec, limit):
    rows = []
    found = select(spec)
    for e in found[:limit]:
        rows.append(describe(e))
    return {"count": len(found), "returned": len(rows), "elements": rows}


def get_bboxes(ids):
    rows = []
    for value in ids:
        e = doc.GetElement(to_id(value))
        rows.append(describe(e) if e is not None else {"id": int(value), "missing": True})
    return {"elements": rows}


_INSULATION = {}


def insulation_by_host():
    """host id -> insulation/lining ids, built once with one collector (GetInsulationIds per element is slow)."""
    if "map" not in _INSULATION:
        mapping = {}
        for ins in DB.FilteredElementCollector(doc).OfClass(DB.InsulationLiningBase):
            mapping.setdefault(eid(ins.HostElementId), set()).add(eid(ins.Id))
        _INSULATION["map"] = mapping
    return _INSULATION["map"]


def related_ids(e):
    """Ids that touch e by design: MEP connections (pipe to fitting) and insulation to its host."""
    out = set()
    if isinstance(e, DB.InsulationLiningBase):
        out.add(eid(e.HostElementId))
        return out
    out.update(insulation_by_host().get(eid(e.Id), ()))
    manager = None
    if isinstance(e, DB.MEPCurve):
        manager = e.ConnectorManager
    elif isinstance(e, DB.FamilyInstance) and e.MEPModel is not None:
        manager = e.MEPModel.ConnectorManager
    if manager is None:
        return out
    for connector in manager.Connectors:
        try:
            refs = connector.AllRefs
        except Exception:
            continue
        for ref in refs:
            owner = ref.Owner
            if owner is not None and owner.Id != e.Id:
                out.add(eid(owner.Id))
    return out


def id_list(values):
    from System.Collections.Generic import List
    out = List[DB.ElementId]()
    for value in values:
        out.Add(value)
    return out


def clash_bbox(set_a, set_b, tolerance_mm, clearance_mm, skip_connected, limit, offset=0):
    """Bounding-box clash candidates between set A and set B.

    depth = smallest overlap over the three axes (mm): > 0 boxes overlap by that much, < 0 they are apart.
    clearance_mm = 0: hard check, a pair is reported when depth > tolerance_mm.
    clearance_mm > 0: clearance check, a pair is reported when depth > -clearance_mm (gap smaller than the
                      clearance, or any overlap); tolerance_mm is then not used.
    For "clearance" rows -depth_mm is the bounding-box gap, a lower bound of the true gap.

    The agent runtime traces every Python line, so the A x B search runs natively in Revit
    (BoundingBoxIntersectsFilter on a collector limited to set B); Python only scores the hits.
    """
    import time
    t0 = time.perf_counter()
    # hard check: overlap deeper than the tolerance. clearance check: anything nearer than the clearance
    # (every overlap included; tolerance is not used), so 50 mm clearance really means 50 mm.
    if float(clearance_mm) > 0:
        threshold_ft = -float(clearance_mm) / 1000.0 / FT_TO_M
    else:
        threshold_ft = float(tolerance_mm) / 1000.0 / FT_TO_M
    grow = max(0.0, -threshold_ft)  # clearance: search a box grown by the gap
    excluded_a, excluded_b = {}, {}
    a_elements = select(set_a, excluded_a)
    b_elements = select(set_b, excluded_b)
    excluded = {"set_a": excluded_a, "set_b": excluded_b}  # what the exclusions really removed, per family | type
    if not a_elements or not b_elements:
        return {"set_a_count": len(a_elements), "set_b_count": len(b_elements), "clash_count": 0, "clashes": [],
                "elements": [], "excluded": excluded}
    b_ids = id_list([e.Id for e in b_elements])
    t1 = time.perf_counter()
    rows, seen, related, info = [], set(), {}, {}
    for a in a_elements:
        bb = a.get_BoundingBox(None)
        if bb is None:
            continue
        a_min, a_max = bb.Min, bb.Max
        outline = DB.Outline(DB.XYZ(a_min.X - grow, a_min.Y - grow, a_min.Z - grow),
                             DB.XYZ(a_max.X + grow, a_max.Y + grow, a_max.Z + grow))
        hits = DB.FilteredElementCollector(doc, b_ids).WherePasses(DB.BoundingBoxIntersectsFilter(outline))
        a_id = eid(a.Id)
        for b in hits:
            b_id = eid(b.Id)
            pair = (min(a_id, b_id), max(a_id, b_id))
            if a_id == b_id or pair in seen:
                continue
            bb2 = b.get_BoundingBox(None)
            depth = min(min(a_max.X, bb2.Max.X) - max(a_min.X, bb2.Min.X),
                        min(a_max.Y, bb2.Max.Y) - max(a_min.Y, bb2.Min.Y),
                        min(a_max.Z, bb2.Max.Z) - max(a_min.Z, bb2.Min.Z))
            if depth <= threshold_ft:
                continue
            if skip_connected:
                if a_id not in related:
                    related[a_id] = related_ids(a)
                if b_id not in related:
                    related[b_id] = related_ids(b)
                if b_id in related[a_id] or a_id in related[b_id]:
                    continue
            seen.add(pair)
            row = {"a": a_id, "b": b_id, "depth_mm": round(depth * FT_TO_M * 1000.0, 1),
                   "kind": "hard" if depth > 0 else "clearance"}
            if depth <= 0:
                row["gap_mm"] = -row["depth_mm"]  # bounding-box gap: the true gap is this or larger
            rows.append(row)
            if a_id not in info:
                info[a_id] = describe(a, with_box=False)
            if b_id not in info:
                info[b_id] = describe(b, with_box=False)
    t2 = time.perf_counter()
    rows.sort(key=lambda r: (-r["depth_mm"], r["a"], r["b"]))
    shown = rows[offset:offset + limit]
    involved = set([r["a"] for r in shown] + [r["b"] for r in shown])
    groups = {}
    for r in rows:  # overview: which type pairs clash most
        key = info[r["a"]]["type"] + "  x  " + info[r["b"]]["category"] + " | " + info[r["b"]]["type"]
        groups[key] = groups.get(key, 0) + 1
    top_groups = sorted(groups.items(), key=lambda kv: -kv[1])[:15]
    return {"set_a_count": len(a_elements), "set_b_count": len(b_elements), "clash_count": len(rows),
            "excluded": excluded, "offset": offset, "returned": len(shown), "has_more": offset + len(shown) < len(rows),
            "tolerance_mm": tolerance_mm, "clearance_mm": clearance_mm,
            "by_type_pair": [{"pair": k, "count": v} for k, v in top_groups],
            "clashes": shown, "elements": [info[i] for i in sorted(involved)],
            "timing_s": {"select": round(t1 - t0, 2), "search": round(t2 - t1, 2)}}


def solids_of(e):
    options = DB.Options()
    options.DetailLevel = DB.ViewDetailLevel.Fine
    options.ComputeReferences = False
    out = []
    stack = [e.get_Geometry(options)]
    while stack:
        geo = stack.pop()
        if geo is None:
            continue
        for obj in geo:
            if isinstance(obj, DB.Solid):
                if obj.Volume > 1e-9:
                    out.append(obj)
            elif isinstance(obj, DB.GeometryInstance):
                stack.append(obj.GetInstanceGeometry())
    return out


def overlap_facts(a_id, b_id, left, right, overlap_ft3):
    """Element volumes, overlap share of the smaller element and, for ducts/pipes/trays/conduits, the overlap
    length along the smaller element (overlap / its mean cross-section). Lets the agent tell a crossing
    (small share) from a duplicated or overlapping run (large share, overlap length in metres)."""
    facts = {}
    sizes = []
    for item_id, solids in ((a_id, left), (b_id, right)):
        volume = 0.0
        for s in solids:
            volume += s.Volume
        e = doc.GetElement(to_id(item_id))
        length_param = e.get_Parameter(DB.BuiltInParameter.CURVE_ELEM_LENGTH) if e is not None else None
        length_ft = length_param.AsDouble() if length_param is not None and length_param.HasValue else 0.0
        facts["volume_%s_cm3" % ("a" if item_id == a_id else "b")] = round(volume * FT3_TO_CM3, 1)
        sizes.append((volume, length_ft))
    small_volume, small_length = min(sizes)
    if small_volume > 0:
        facts["overlap_share_of_smaller"] = round(overlap_ft3 / small_volume, 3)
        if small_length > 0:
            facts["overlap_length_m"] = round(overlap_ft3 / (small_volume / small_length) * FT_TO_M, 3)
    return facts


def clash_solid(pairs, min_volume_cm3):
    """Exact check of candidate pairs: summed solid intersection volume. Boolean failure = indeterminate."""
    cache = {}
    rows = []
    for pair in pairs:
        if isinstance(pair, dict):  # accept {"a": .., "b": ..} as well as [a, b]
            pair = (pair.get("a"), pair.get("b"))
        a_id, b_id = int(pair[0]), int(pair[1])
        for item_id in (a_id, b_id):
            if item_id not in cache:
                e = doc.GetElement(to_id(item_id))
                cache[item_id] = solids_of(e) if e is not None else []
        left, right = cache[a_id], cache[b_id]
        if not left or not right:
            rows.append({"a": a_id, "b": b_id, "status": "indeterminate", "reason": "no solid geometry"})
            continue
        volume, errors = 0.0, []
        for s1 in left:
            for s2 in right:
                try:
                    inter = DB.BooleanOperationsUtils.ExecuteBooleanOperation(s1, s2, DB.BooleanOperationsType.Intersect)
                    volume += max(0.0, inter.Volume)
                except Exception as error:
                    errors.append(str(error)[:200])
        volume_cm3 = round(volume * FT3_TO_CM3, 2)
        if volume_cm3 > float(min_volume_cm3):
            status = "intersects"
        elif errors:
            status = "indeterminate"
        else:
            status = "clear"
        row = {"a": a_id, "b": b_id, "status": status, "volume_cm3": volume_cm3}
        if errors:
            row["errors"] = errors[:3]
        if status == "intersects" and len(pairs) <= 10:  # few pairs: a user question, add overlap geometry facts
            row.update(overlap_facts(a_id, b_id, left, right, volume))
        rows.append(row)
    summary = {}
    for r in rows:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    return {"summary": summary, "results": rows}


# ---------- clash context (geometry for the 3D view + parameters for the agent) ----------

def param_text(e, bip):
    try:
        p = e.get_Parameter(bip)
    except Exception:
        return ""
    if p is None or not p.HasValue:
        return ""
    return (p.AsValueString() or p.AsString() or "").strip()


def element_details(e):
    row = describe(e, with_box=False)
    level = doc.GetElement(e.LevelId) if e.LevelId is not None else None
    if level is None:
        ref = e.get_Parameter(DB.BuiltInParameter.RBS_START_LEVEL_PARAM)
        level = doc.GetElement(ref.AsElementId()) if ref is not None and ref.HasValue else None
    row["level"] = level.Name if level is not None else ""
    row["system"] = param_text(e, DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
    row["system_type"] = param_text(e, DB.BuiltInParameter.RBS_SYSTEM_CLASSIFICATION_PARAM)
    row["size"] = param_text(e, DB.BuiltInParameter.RBS_CALCULATED_SIZE)
    row["mark"] = param_text(e, DB.BuiltInParameter.ALL_MODEL_MARK)
    row["comments"] = param_text(e, DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    return row


def mesh_of_solids(solids, origin, lod):
    """Triangles of solids as flat vertex (m, relative to origin, mm precision) and index lists."""
    verts, faces = [], []
    ox, oy, oz = origin
    for solid in solids:
        for face in solid.Faces:
            try:
                mesh = face.Triangulate(lod)
            except Exception:
                continue
            base = len(verts) // 3
            for p in mesh.Vertices:
                verts.extend((round(p.X * FT_TO_M - ox, 3), round(p.Y * FT_TO_M - oy, 3), round(p.Z * FT_TO_M - oz, 3)))
            for i in range(mesh.NumTriangles):
                t = mesh.get_Triangle(i)
                faces.extend((base + t.get_Index(0), base + t.get_Index(1), base + t.get_Index(2)))
    return {"v": verts, "f": faces}


def overlap_and_point(a, b, sa, sb):
    """Overlap solids of A and B, their volume (ft3) and the clash point: centroid of the largest overlap piece,
    or the midpoint between the two box centres for a pair that does not overlap."""
    overlap, volume = [], 0.0
    for s1 in sa:
        for s2 in sb:
            try:
                inter = DB.BooleanOperationsUtils.ExecuteBooleanOperation(s1, s2, DB.BooleanOperationsType.Intersect)
            except Exception:
                continue
            if inter is not None and inter.Volume > 1e-9:
                overlap.append(inter)
                volume += inter.Volume
    if overlap:
        return overlap, volume, max(overlap, key=lambda x: x.Volume).ComputeCentroid()
    ba, bb = a.get_BoundingBox(None), b.get_BoundingBox(None)
    return overlap, volume, DB.XYZ((ba.Min.X + ba.Max.X + bb.Min.X + bb.Max.X) / 4,
                                   (ba.Min.Y + ba.Max.Y + bb.Min.Y + bb.Max.Y) / 4,
                                   (ba.Min.Z + ba.Max.Z + bb.Min.Z + bb.Max.Z) / 4)


def nearby_elements(c, a, b, radius_m):
    """Physical elements whose box comes within radius_m of point c, as (distance_ft, element), real elements first,
    insulation/lining last, each group by distance. Shared by clash_context and create_clash_view."""
    r = float(radius_m) / FT_TO_M
    outline = DB.Outline(DB.XYZ(c.X - r, c.Y - r, c.Z - r), DB.XYZ(c.X + r, c.Y + r, c.Z + r))
    near = []
    for e in DB.FilteredElementCollector(doc).WhereElementIsNotElementType().WherePasses(
            DB.BoundingBoxIntersectsFilter(outline)):
        if e.Id == a.Id or e.Id == b.Id or not is_physical(e):
            continue
        box = e.get_BoundingBox(None)
        if box is None:
            continue
        dx = max(box.Min.X - c.X, 0.0, c.X - box.Max.X)
        dy = max(box.Min.Y - c.Y, 0.0, c.Y - box.Max.Y)
        dz = max(box.Min.Z - c.Z, 0.0, c.Z - box.Max.Z)
        near.append(((dx * dx + dy * dy + dz * dz) ** 0.5, isinstance(e, DB.InsulationLiningBase), e))
    near.sort(key=lambda x: (x[1], x[0]))
    return [(dist, e) for dist, _, e in near]


def clash_context(pairs, context_radius_m, max_context):
    """Per pair: element details and meshes, the overlap solid mesh, the clash point and nearby elements."""
    out = []
    for pair in pairs:
        if isinstance(pair, dict):
            pair = (pair.get("a"), pair.get("b"))
        a = doc.GetElement(to_id(pair[0]))
        b = doc.GetElement(to_id(pair[1]))
        if a is None or b is None:
            out.append({"a": int(pair[0]), "b": int(pair[1]), "error": "element not found"})
            continue
        sa, sb = solids_of(a), solids_of(b)
        overlap, volume, c = overlap_and_point(a, b, sa, sb)
        origin = (round(c.X * FT_TO_M, 3), round(c.Y * FT_TO_M, 3), round(c.Z * FT_TO_M, 3))
        items = []
        for role, e, solids in (("a", a, sa), ("b", b, sb)):
            row = element_details(e)
            row["role"] = role
            row["mesh"] = mesh_of_solids(solids, origin, 0.6)
            items.append(row)
        near = nearby_elements(c, a, b, context_radius_m)
        for dist, e in near[:max_context]:
            row = describe(e, with_box=False)
            row["role"] = "context"
            row["distance_m"] = round(dist * FT_TO_M, 3)
            row["mesh"] = mesh_of_solids(solids_of(e), origin, 0.2)
            items.append(row)
        out.append({"a": eid(a.Id), "b": eid(b.Id), "origin_m": list(origin),
                    "volume_cm3": round(volume * FT3_TO_CM3, 2),
                    "overlap_mesh": mesh_of_solids(overlap, origin, 0.6),
                    "nearby_count": len(near), "elements": items})
    return {"clashes": out}


# ---------- create clash views in Revit (modify mode) ----------

def _solid_fill_id():
    for fp in DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement):
        pattern = fp.GetFillPattern()
        if pattern.IsSolidFill and pattern.Target == DB.FillPatternTarget.Drafting:
            return fp.Id
    return None


def _colour_override(rgb, fill_id, halftone=False, transparency=0):
    ogs = DB.OverrideGraphicSettings()
    colour = DB.Color(rgb[0], rgb[1], rgb[2])
    ogs.SetProjectionLineColor(colour)
    ogs.SetCutLineColor(colour)
    if fill_id is not None:
        ogs.SetSurfaceForegroundPatternId(fill_id)
        ogs.SetSurfaceForegroundPatternColor(colour)
        ogs.SetCutForegroundPatternId(fill_id)
        ogs.SetCutForegroundPatternColor(colour)
    ogs.SetHalftone(halftone)
    ogs.SetSurfaceTransparency(transparency)
    return ogs


def create_clash_view(pairs, context_radius_m, max_context, keep_nearby, open_first):
    """One 3D view per clash with the same surroundings as clash_context: section box = clash point +- radius,
    A (orange) and B (blue) solid, the same nearby elements (radius, max count, insulation last) faded,
    everything else hidden. An existing view with the same name is replaced (renamed if it is open)."""
    vft = None
    for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType):
        if t.ViewFamily == DB.ViewFamily.ThreeDimensional:
            vft = t
            break
    if vft is None:
        raise ValueError("The model has no 3D view type.")
    existing = {}
    for v in DB.FilteredElementCollector(doc).OfClass(DB.View3D):
        if not v.IsTemplate:
            existing[v.Name] = v
    fill_id = _solid_fill_id()
    r = float(context_radius_m) / FT_TO_M
    from System.Collections.Generic import List
    created, first_view = [], None
    tx = DB.Transaction(doc, "VIKTOR clash views")
    try:
        if tx.Start() != DB.TransactionStatus.Started:
            raise ValueError("Revit could not start the transaction.")
        for pair in pairs:
            if isinstance(pair, dict):
                pair = (pair.get("a"), pair.get("b"))
            a, b = doc.GetElement(to_id(pair[0])), doc.GetElement(to_id(pair[1]))
            if a is None or b is None:
                created.append({"a": int(pair[0]), "b": int(pair[1]), "error": "element not found"})
                continue
            _, _, c = overlap_and_point(a, b, solids_of(a), solids_of(b))
            name = "VKT Clash %d x %d" % (eid(a.Id), eid(b.Id))
            replaced = None
            if name in existing:
                try:
                    doc.Delete(existing[name].Id)
                    replaced = "deleted"
                except Exception:  # an open view cannot be deleted: keep it under another name
                    existing[name].Name = name + " (previous " + str(eid(existing[name].Id)) + ")"
                    replaced = "renamed"
            view = DB.View3D.CreateIsometric(doc, vft.Id)
            view.Name = name
            box = DB.BoundingBoxXYZ()
            box.Min = DB.XYZ(c.X - r, c.Y - r, c.Z - r)
            box.Max = DB.XYZ(c.X + r, c.Y + r, c.Z + r)
            view.SetSectionBox(box)
            view.IsSectionBoxActive = True
            view.DetailLevel = DB.ViewDetailLevel.Fine
            view.DisplayStyle = DB.DisplayStyle.ShadingWithEdges
            keep = List[DB.ElementId]()
            keep.Add(a.Id)
            keep.Add(b.Id)
            nearby = []
            if keep_nearby:
                for _, e in nearby_elements(c, a, b, context_radius_m)[:max_context]:
                    keep.Add(e.Id)
                    nearby.append(e.Id)
            view.IsolateElementsTemporary(keep)
            view.ConvertTemporaryHideIsolateToPermanent()
            view.SetElementOverrides(a.Id, _colour_override((245, 158, 11), fill_id))
            view.SetElementOverrides(b.Id, _colour_override((59, 130, 246), fill_id, transparency=70))
            faded = _colour_override((190, 190, 190), None, halftone=True, transparency=60)
            for element_id in nearby:
                view.SetElementOverrides(element_id, faded)
            created.append({"a": eid(a.Id), "b": eid(b.Id), "view_id": eid(view.Id), "view_name": name,
                            "replaced": replaced, "nearby_shown": len(nearby),
                            "clash_point_m": [round(c.X * FT_TO_M, 3), round(c.Y * FT_TO_M, 3), round(c.Z * FT_TO_M, 3)]})
            if first_view is None:
                first_view = view
        if tx.Commit() != DB.TransactionStatus.Committed:
            raise ValueError("Revit could not commit the clash views.")
    finally:
        if tx.GetStatus() == DB.TransactionStatus.Started:
            tx.RollBack()
        tx.Dispose()
    opened = False
    if open_first and first_view is not None:
        try:
            uidoc.RequestViewChange(first_view)
            opened = True
        except Exception:
            opened = False
    return {"model": doc.Title, "views": created, "opened": first_view.Name if opened else None}


def main(args):
    if doc is None:
        raise ValueError("Open a model in Revit before running this operation.")
    op = args.get("op")
    if op == "model_info":
        return model_info()
    if op == "list_categories":
        return list_categories()
    if op == "list_types":
        return list_types(args["categories"], args.get("name_contains"), int(args.get("limit", 150)))
    if op == "get_elements":
        return get_elements(args.get("selection") or args.get("set") or {}, int(args.get("limit", 500)))
    if op == "get_bboxes":
        return get_bboxes(args["ids"])
    if op == "clash_bbox":
        return clash_bbox(args["set_a"], args["set_b"], float(args.get("tolerance_mm", 0)),
                          float(args.get("clearance_mm", 0)), bool(args.get("skip_connected", True)),
                          int(args.get("limit", 500)), int(args.get("offset", 0)))
    if op == "clash_solid":
        return clash_solid(args["pairs"], float(args.get("min_volume_cm3", 1.0)))
    if op == "create_clash_view":
        return create_clash_view(args["pairs"], float(args.get("context_radius_m", 3.0)),
                                 int(args.get("max_context", 60)), bool(args.get("keep_nearby", True)),
                                 bool(args.get("open_first", True)))
    if op == "clash_context":
        return clash_context(args["pairs"], float(args.get("context_radius_m", 3.0)), int(args.get("max_context", 60)))
    raise ValueError("Unknown operation: " + str(op))


try:
    result = main(load_inputs(inputs))
except KeyError as missing:  # a bare KeyError prints as "0" or "'set_a'": say what is missing
    raise ValueError("Missing or malformed argument: " + str(missing)) from None
