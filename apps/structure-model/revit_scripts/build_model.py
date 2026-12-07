# Runs inside Revit through the pyRevit Agent Runtime (CPython engine, modify mode).
# pyRevit provides `doc`, `uidoc`, `DB` and `inputs`; the script assigns JSON-compatible data to `result`.
#
# Builds the VIKTOR structure model in the open project as one undo step:
#   levels    reuse a level at the same elevation (5 mm), otherwise create "VKT <name>"
#   columns   structural column family type with the exact type name; concrete rectangles fall back to a
#             duplicate of a column type with "b" and "h" parameters; HE profiles to a type named like the profile;
#             without any family type: a DirectShape (same category, DirectShapeType named after the type) with
#             the extruded section and its material
#   beams     the same for structural framing
#   walls     basic wall type with the exact name, otherwise a duplicate of a basic wall with one structural layer
#   floors    floor type with the exact name, otherwise a duplicate of a floor type with one structural layer
# Every created element gets Comments = inputs["tag"]; replace_previous deletes elements with that tag first.
# Units: inputs in metres, Revit internal units in feet. Everything runs inside functions: top-level
# comprehensions are not reliable in the agent runtime.
import json
import re
from pathlib import Path

FT = 0.3048
LEVEL_TOLERANCE_M = 0.005


def load_inputs(raw):
    path = raw.get("inputs_file")
    if path:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return dict(raw)


def xyz(p):
    return DB.XYZ(p[0] / FT, p[1] / FT, p[2] / FT)


def type_name(element_type):
    param = element_type.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    if param is not None and param.HasValue:
        return param.AsString()
    return DB.Element.Name.GetValue(element_type)


def norm(text):
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def collect(cls, category=None):
    collector = DB.FilteredElementCollector(doc).OfClass(cls)
    if category is not None:
        collector = collector.OfCategory(category)
    return list(collector.WhereElementIsElementType()) if cls is DB.FamilySymbol else list(collector)


# ---------- levels ----------

def resolve_levels(level_specs, report):
    existing = []
    for level in DB.FilteredElementCollector(doc).OfClass(DB.Level):
        existing.append(level)
    by_name = {}
    for spec in level_specs:
        target = spec["elevation"]
        found = None
        for level in existing:
            if abs(level.Elevation * FT - target) <= LEVEL_TOLERANCE_M:
                found = level
                break
        if found is None:
            found = DB.Level.Create(doc, target / FT)
            try:
                found.Name = "VKT " + spec["name"]
            except Exception:
                pass
            existing.append(found)
            report["levels_created"].append(found.Name)
        else:
            report["levels_reused"].append(found.Name)
        by_name[spec["name"]] = found
    return by_name


# ---------- types ----------

def material_id(name, cache, report):
    if name in cache:
        return cache[name]
    for material in DB.FilteredElementCollector(doc).OfClass(DB.Material):
        if material.Name == name:
            cache[name] = material.Id
            return material.Id
    new_id = DB.Material.Create(doc, name)
    report["materials_created"].append(name)
    cache[name] = new_id
    return new_id


def activate(symbol):
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    return symbol


def set_length(element_type, names, value_m):
    for name in names:
        param = element_type.LookupParameter(name)
        if param is not None and not param.IsReadOnly and param.StorageType == DB.StorageType.Double:
            param.Set(value_m / FT)
            return True
    return False


def bar_symbol(element, category, cache, report):
    key = (category, element["type_name"])
    if key in cache:
        return cache[key]
    bic = DB.BuiltInCategory.OST_StructuralColumns if category == "column" else DB.BuiltInCategory.OST_StructuralFraming
    symbols = collect(DB.FamilySymbol, bic)
    wanted = norm(element["type_name"])
    symbol = None
    for s in symbols:
        if norm(type_name(s)) == wanted:
            symbol = s
            break
    section = element["section"]
    if symbol is None and section["shape"] == "I":
        # loaded steel family types are often named after the profile: HE200A, HEA200, HE 200 A ...
        h_series = section["profile"].split()  # ["HE", "200", "A"]
        variants = {norm(section["profile"]), norm("HE" + h_series[2] + h_series[1]),
                    norm("HE" + h_series[1] + h_series[2])}
        for s in symbols:
            if norm(type_name(s)) in variants:
                symbol = s
                break
    if symbol is None and section["shape"] == "rect":
        for s in symbols:
            if s.LookupParameter("b") is not None and s.LookupParameter("h") is not None:
                symbol = s.Duplicate(element["type_name"])
                set_length(symbol, ["b"], section["b"])
                set_length(symbol, ["h"], section["h"])
                report["types_created"].append(category + ": " + element["type_name"])
                break
    if symbol is None:
        report["missing_types"].append(category + ": " + element["type_name"] + " (placed as DirectShape)")
    cache[key] = activate(symbol) if symbol is not None else None
    return cache[key]


def set_single_layer(host_type, element, category, materials, report):
    structure = DB.CompoundStructure.CreateSingleLayerCompoundStructure(
        DB.MaterialFunctionAssignment.Structure, element["thickness"] / FT,
        material_id(element["material"], materials, report))
    if category == "floor":
        structure.EndCap = DB.EndCapCondition.NoEndCap  # floors reject the wall default
    host_type.SetCompoundStructure(structure)


def layered_type(element, category, cache, materials, report):
    key = (category, element["type_name"])
    if key in cache:
        return cache[key]
    types = collect(DB.WallType if category == "wall" else DB.FloorType)
    wanted = norm(element["type_name"])
    found = None
    for t in types:
        if norm(type_name(t)) == wanted:
            found = t
            break
    if found is None:
        base = None
        for t in types:
            basic = t.Kind == DB.WallKind.Basic if category == "wall" else not t.IsFoundationSlab
            if basic and t.GetCompoundStructure() is not None:
                base = t
                break
        if base is not None:
            found = base.Duplicate(element["type_name"])
            set_single_layer(found, element, category, materials, report)
            report["types_created"].append(category + ": " + element["type_name"])
        else:
            report["missing_types"].append(category + ": " + element["type_name"])
    else:
        # A single-layer type (e.g. made by an earlier run) follows the thickness; layered user types stay as they are.
        current = found.GetCompoundStructure()
        if current is not None and current.LayerCount == 1 and abs(current.GetWidth() * FT - element["thickness"]) > 1e-4:
            set_single_layer(found, element, category, materials, report)
            report["types_updated"].append(category + ": " + element["type_name"])
    cache[key] = found
    return found


# ---------- elements ----------

def tag(element, text):
    param = element.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    if param is not None and not param.IsReadOnly:
        param.Set(text)


def delete_previous(text):
    from System.Collections.Generic import List
    ids = List[DB.ElementId]()
    collector = DB.FilteredElementCollector(doc).WhereElementIsNotElementType()
    for e in collector:
        param = e.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if param is not None and param.HasValue and param.AsString() == text:
            ids.Add(e.Id)
    if ids.Count:
        doc.Delete(ids)
    # DirectShape types left without instances (the column/beam fallback of earlier runs)
    used = set()
    for shape in DB.FilteredElementCollector(doc).OfClass(DB.DirectShape):
        used.add(shape.GetTypeId().ToString())
    orphans = List[DB.ElementId]()
    for shape_type in DB.FilteredElementCollector(doc).OfClass(DB.DirectShapeType):
        if shape_type.Id.ToString() not in used:
            orphans.Add(shape_type.Id)
    if orphans.Count:
        doc.Delete(orphans)
    return ids.Count


def section_loop(section, origin, x, y):
    """Closed profile of a rectangle or I section in the plane (x, y) through origin, in feet."""
    def at(u, v):
        return origin.Add(x.Multiply(u / FT)).Add(y.Multiply(v / FT))
    if section["shape"] == "I":
        h, b, tw, tf = section["h"] / 2, section["b"] / 2, section["tw"] / 2, section["tf"]
        pts = [(-b, -h), (b, -h), (b, -h + tf), (tw, -h + tf), (tw, h - tf), (b, h - tf), (b, h), (-b, h),
               (-b, h - tf), (-tw, h - tf), (-tw, -h + tf), (-b, -h + tf)]
    else:
        b, h = section["b"] / 2, section["h"] / 2
        pts = [(-b, -h), (b, -h), (b, h), (-b, h)]
    loop = DB.CurveLoop()
    for i in range(len(pts)):
        u0, v0 = pts[i]
        u1, v1 = pts[(i + 1) % len(pts)]
        loop.Append(DB.Line.CreateBound(at(u0, v0), at(u1, v1)))
    return loop


def create_bar_shape(element, shape_types, materials, report):
    """Fallback without a family type: a DirectShape of the right category with the section geometry."""
    from System.Collections.Generic import List
    bic = DB.BuiltInCategory.OST_StructuralColumns if element["category"] == "column" else DB.BuiltInCategory.OST_StructuralFraming
    category_id = DB.ElementId(bic)
    key = (element["category"], element["type_name"])
    if key not in shape_types:
        shape_type = None
        for existing in DB.FilteredElementCollector(doc).OfClass(DB.DirectShapeType):
            if existing.Category is not None and existing.Category.Id == category_id                     and type_name(existing) == element["type_name"]:
                shape_type = existing  # reuse the type of an earlier run
                break
        if shape_type is None:
            shape_type = DB.DirectShapeType.Create(doc, element["type_name"], category_id)
            report["shape_types_created"].append(element["category"] + ": " + element["type_name"])
        shape_types[key] = shape_type
    a, b = xyz(element["points"][0]), xyz(element["points"][1])
    axis = b.Subtract(a).Normalize()
    if abs(axis.Z) > 0.999:
        x = DB.XYZ.BasisX
    else:
        x = DB.XYZ.BasisZ.CrossProduct(axis).Normalize()
    y = axis.CrossProduct(x).Normalize()
    loops = List[DB.CurveLoop]()
    loops.Add(section_loop(element["section"], a, x, y))
    options = DB.SolidOptions(material_id(element["material"], materials, report), DB.ElementId.InvalidElementId)
    solid = DB.GeometryCreationUtilities.CreateExtrusionGeometry(loops, axis, a.DistanceTo(b), options)
    geometry = List[DB.GeometryObject]()
    geometry.Add(solid)
    shape = DB.DirectShape.CreateElement(doc, category_id)
    shape.SetTypeId(shape_types[key].Id)
    shape.SetShape(geometry)
    shape.SetName(element["type_name"])
    return shape


def create_bar(element, levels, symbols, shape_types, materials, report):
    symbol = bar_symbol(element, element["category"], symbols, report)
    if symbol is None:
        return create_bar_shape(element, shape_types, materials, report)
    line = DB.Line.CreateBound(xyz(element["points"][0]), xyz(element["points"][1]))
    structural = DB.Structure.StructuralType.Column if element["category"] == "column" else DB.Structure.StructuralType.Beam
    return doc.Create.NewFamilyInstance(line, symbol, levels[element["base_level"]], structural)


def create_wall(element, levels, types, materials, report):
    wall_type = layered_type(element, "wall", types, materials, report)
    if wall_type is None:
        return None
    from System.Collections.Generic import List
    profile = List[DB.Curve]()
    points = element["points"]
    for i in range(len(points)):
        profile.Add(DB.Line.CreateBound(xyz(points[i]), xyz(points[(i + 1) % len(points)])))
    return DB.Wall.Create(doc, profile, wall_type.Id, levels[element["base_level"]].Id, True)


def create_floor(element, levels, types, materials, report):
    floor_type = layered_type(element, "floor", types, materials, report)
    if floor_type is None:
        return None
    from System.Collections.Generic import List
    loop = DB.CurveLoop()
    points = element["points"]
    for i in range(len(points)):
        loop.Append(DB.Line.CreateBound(xyz(points[i]), xyz(points[(i + 1) % len(points)])))
    loops = List[DB.CurveLoop]()
    loops.Add(loop)
    level = levels[element["base_level"]]
    floor = DB.Floor.Create(doc, loops, floor_type.Id, level.Id)
    offset = floor.get_Parameter(DB.BuiltInParameter.FLOOR_HEIGHTABOVELEVEL_PARAM)
    if offset is not None and not offset.IsReadOnly:
        offset.Set(points[0][2] / FT - level.Elevation)
    struct = floor.get_Parameter(DB.BuiltInParameter.FLOOR_PARAM_IS_STRUCTURAL)
    if struct is not None and not struct.IsReadOnly:
        struct.Set(1)
    return floor


def build(args):
    report = {"model": doc.Title, "levels_created": [], "levels_reused": [], "types_created": [],
              "materials_created": [], "missing_types": [], "shape_types_created": [], "types_updated": [], "created": {}, "failed": [], "deleted": 0}
    tx = DB.Transaction(doc, "VIKTOR structure model")
    try:
        if tx.Start() != DB.TransactionStatus.Started:
            raise ValueError("Revit could not start the transaction.")
        if args.get("replace_previous"):
            report["deleted"] = delete_previous(args["tag"])
        levels = resolve_levels(args["levels"], report)
        symbols, layered, materials, shape_types = {}, {}, {}, {}
        for element in args["elements"]:
            category = element["category"]
            try:
                if category in ("column", "beam"):
                    created = create_bar(element, levels, symbols, shape_types, materials, report)
                elif category == "wall":
                    created = create_wall(element, levels, layered, materials, report)
                else:
                    created = create_floor(element, levels, layered, materials, report)
            except Exception as error:  # keep going: one bad element should not lose the whole model
                report["failed"].append({"id": element["id"], "error": str(error)[:200]})
                continue
            if created is None:
                continue
            tag(created, args["tag"])
            report["created"][category] = report["created"].get(category, 0) + 1
        if tx.Commit() != DB.TransactionStatus.Committed:
            raise ValueError("Revit could not commit the model.")
    finally:
        if tx.GetStatus() == DB.TransactionStatus.Started:
            tx.RollBack()
        tx.Dispose()
    report["missing_types"] = sorted(set(report["missing_types"]))
    report["levels_reused"] = sorted(set(report["levels_reused"]))
    return report


def main(args):
    if doc is None or doc.IsFamilyDocument:
        raise ValueError("Open a Revit project before generating the model.")
    if args.get("op") != "build":
        raise ValueError("Unknown operation: " + str(args.get("op")))
    return build(args)


try:
    result = main(load_inputs(inputs))
except KeyError as missing:
    raise ValueError("Missing or malformed argument: " + str(missing)) from None
