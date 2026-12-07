using System.Text.Json;
using System.Text.Json.Nodes;
using BH.Adapter.Revit;
using BH.oM.Adapter;
using BH.oM.Adapters.Revit;
using BH.oM.Adapters.Revit.Parameters;
using BH.oM.Adapters.Revit.Settings;
using BH.oM.Base;
using BH.oM.Base.Debugging;
using BH.oM.Geometry;
using BH.oM.Physical.Constructions;
using BH.oM.Physical.Elements;
using BH.oM.Physical.FramingProperties;
using BH.oM.Spatial.SettingOut;
using BH.oM.Spatial.ShapeProfiles;
using BH.oM.Structure.MaterialFragments;
using PhysicalMaterial = BH.oM.Physical.Materials.Material;

namespace BHoMRevitGateway;

/// <summary>
/// `push`: builds BHoM levels and Physical_oM columns, beams, walls and floors from a revit-push-request.json
/// (the job the VIKTOR structure-model app also sends to pyRevit) and pushes them through the BHoM Revit
/// adapter, which only converts physical elements (Structure_oM bars and panels are refused). Revit picks
/// family/wall/floor types by the framing property or construction name. Every element gets
/// Comments = tag, so the pyRevit backend can replace it later.
/// </summary>
public static class PushRunner
{
    private const int PushPort = 14128;
    private const int PullPort = 14129;

    public static string Run(CommandLineOptions options, EventLog eventLog)
    {
        string path = JsonIO.ResolveJobFile(options.RequestPath);
        JsonObject request = JsonNode.Parse(File.ReadAllText(path)) as JsonObject
            ?? throw new InvalidDataException("The push request must be a JSON object.");
        string jobId = request["job_id"]?.GetValue<string>() ?? "structure-push";
        if (request["op"]?.GetValue<string>() != "build")
        {
            throw new InvalidDataException("The push request must have op = \"build\".");
        }

        string tag = request["tag"]?.GetValue<string>() ?? "VIKTOR structure model";
        JsonArray levelSpecs = request["levels"] as JsonArray
            ?? throw new InvalidDataException("The push request has no levels.");
        JsonArray elementSpecs = request["elements"] as JsonArray
            ?? throw new InvalidDataException("The push request has no elements.");

        List<IBHoMObject> levels = [];
        foreach (JsonNode? spec in levelSpecs)
        {
            levels.Add(new Level
            {
                Name = "VKT " + Text(spec, "name"),
                Elevation = Number(spec, "elevation"),
            });
        }

        Dictionary<string, PhysicalMaterial> materials = new(StringComparer.Ordinal);
        Dictionary<string, ConstantFramingProperty> framing = new(StringComparer.Ordinal);
        Dictionary<string, Construction> constructions = new(StringComparer.Ordinal);
        List<IBHoMObject> elements = [];
        foreach (JsonNode? spec in elementSpecs)
        {
            IBHoMObject element = Text(spec, "category") is "column" or "beam"
                ? CreateFraming(spec, framing, materials)
                : CreateSurface(spec, constructions, materials);
            element.Fragments.AddOrReplace(new RevitParametersToPush
            {
                Parameters = [new RevitParameter("Comments", tag, string.Empty, string.Empty, false)],
            });
            elements.Add(element);
        }

        if (request["replace_previous"]?.GetValue<bool>() == true)
        {
            eventLog.Warning(
                "revit.push.replace_unsupported",
                "The BHoM backend only adds elements; use the pyRevit backend to replace a previous model."
            );
        }

        RevitAdapter adapter = new(
            new RevitSettings
            {
                ConnectionSettings = new ConnectionSettings
                {
                    PushPort = PushPort,
                    PullPort = PullPort,
                    MaxMinutesToWait = 10,
                },
            },
            active: true
        );
        if (!adapter.IsValid())
        {
            throw new InvalidOperationException(
                "The BHoM Revit adapter could not initialize its local socket links."
            );
        }

        RevitPushConfig config = new() { SuppressFailureMessages = true };
        List<string> errors = [];
        eventLog.Note("revit.push.started", $"Pushing {levels.Count} levels and {elements.Count} elements.");

        BH.Engine.Base.Compute.ClearCurrentEvents();
        List<object> pushedLevels = adapter.Push(levels, tag, PushType.CreateNonExisting, config);
        List<string> levelMessages = [];
        CaptureEvents(eventLog, levelMessages, asNotes: true); // existing VKT levels are reused, not an error
        BH.Engine.Base.Compute.ClearCurrentEvents();
        List<object> pushed = adapter.Push(elements, tag, PushType.CreateOnly, config);
        CaptureEvents(eventLog, errors);

        Dictionary<string, int> created = new(StringComparer.Ordinal);
        int withRevitId = 0;
        foreach (object item in pushed)
        {
            if (item is not IBHoMObject bhom)
            {
                continue;
            }

            string kind = bhom.GetType().Name.ToLowerInvariant();
            created[kind] = created.TryGetValue(kind, out int count) ? count + 1 : 1;
            if (bhom.Fragments.Contains(typeof(RevitIdentifiers)))
            {
                withRevitId++;
            }
        }

        JsonObject result = new()
        {
            ["status"] = pushed.Count == 0 ? "error" : "ok",
            ["job_id"] = jobId,
            ["backend"] = "bhom",
            ["levels_pushed"] = pushedLevels.Count,
            ["requested"] = elements.Count,
            ["pushed"] = pushed.Count,
            ["with_revit_id"] = withRevitId,
            ["created"] = JsonSerializer.SerializeToNode(created),
            ["errors"] = JsonSerializer.SerializeToNode(errors.Distinct().Take(50).ToList()),
        };
        JsonIO.WriteText(
            options.ResultPath,
            result.ToJsonString(new JsonSerializerOptions { WriteIndented = true }) + Environment.NewLine
        );

        if (pushed.Count == 0)
        {
            throw new InvalidOperationException(
                "The Revit listener created no elements. Confirm that Revit has a project open and the "
                + "BHoM listener is activated. Adapter details: "
                + (errors.Count == 0 ? "none" : string.Join(" | ", errors.Distinct().Take(5)))
            );
        }

        eventLog.Note("revit.push.completed", $"Pushed {pushed.Count} of {elements.Count} elements.");
        return jobId;
    }

    private static IBHoMObject CreateFraming(
        JsonNode? spec,
        Dictionary<string, ConstantFramingProperty> framing,
        Dictionary<string, PhysicalMaterial> materials
    )
    {
        string name = Text(spec, "type_name");
        if (!framing.TryGetValue(name, out ConstantFramingProperty? property))
        {
            JsonNode s = spec?["section"] ?? throw new InvalidDataException($"Bar type '{name}' has no section.");
            IProfile profile = Text(s, "shape") == "I"
                ? BH.Engine.Spatial.Create.ISectionProfile(
                    Number(s, "h"), Number(s, "b"), Number(s, "tw"), Number(s, "tf"), Number(s, "r"), 0)
                : BH.Engine.Spatial.Create.RectangleProfile(Number(s, "h"), Number(s, "b"), 0);
            property = new ConstantFramingProperty
            {
                Name = name,
                Profile = profile,
                Material = Material(Text(spec, "material"), materials),
                OrientationAngle = 0,
            };
            framing[name] = property;
        }

        JsonArray points = (JsonArray)spec!["points"]!;
        Line line = new() { Start = Point(points[0]), End = Point(points[1]) };
        return Text(spec, "category") == "column"
            ? new Column { Location = line, Property = property, Name = name }
            : new Beam { Location = line, Property = property, Name = name };
    }

    private static IBHoMObject CreateSurface(
        JsonNode? spec,
        Dictionary<string, Construction> constructions,
        Dictionary<string, PhysicalMaterial> materials
    )
    {
        string name = Text(spec, "type_name");
        if (!constructions.TryGetValue(name, out Construction? construction))
        {
            PhysicalMaterial material = Material(Text(spec, "material"), materials);
            construction = new Construction
            {
                Name = name,
                Layers = [new Layer { Name = material.Name, Material = material, Thickness = Number(spec, "thickness") }],
            };
            constructions[name] = construction;
        }

        JsonArray points = (JsonArray)spec!["points"]!;
        List<Point> outline = points.Select(Point).ToList();
        outline.Add(outline[0]);
        PlanarSurface location = new(new Polyline { ControlPoints = outline }, []);
        return Text(spec, "category") == "wall"
            ? new Wall { Location = location, Construction = construction, Openings = [], Name = name }
            : new Floor { Location = location, Construction = construction, Openings = [], Name = name };
    }

    private static PhysicalMaterial Material(string name, Dictionary<string, PhysicalMaterial> cache)
    {
        if (!cache.TryGetValue(name, out PhysicalMaterial? material))
        {
            IMaterialFragment structural = name.StartsWith("C", StringComparison.Ordinal) && name.Contains('/')
                ? new Concrete { Name = name, Density = 2400 }
                : name.StartsWith("S", StringComparison.Ordinal) && name.Length <= 4
                    ? new Steel { Name = name, Density = 7850 }
                    : new GenericIsotropicMaterial { Name = name, Density = 1850 };
            material = new PhysicalMaterial { Name = name, Density = structural.Density, Properties = [structural] };
            cache[name] = material;
        }

        return material;
    }

    private static Point Point(JsonNode? node)
    {
        JsonArray xyz = node as JsonArray ?? throw new InvalidDataException("A point must be [x, y, z].");
        return new Point { X = xyz[0]!.GetValue<double>(), Y = xyz[1]!.GetValue<double>(), Z = xyz[2]!.GetValue<double>() };
    }

    private static string Text(JsonNode? node, string key) =>
        node?[key]?.GetValue<string>() ?? throw new InvalidDataException($"Missing '{key}' in the push request.");

    private static double Number(JsonNode? node, string key) =>
        node?[key]?.GetValue<double>() ?? throw new InvalidDataException($"Missing '{key}' in the push request.");

    private static void CaptureEvents(EventLog eventLog, List<string> errors, bool asNotes = false)
    {
        foreach (Event bHoMEvent in BH.Engine.Base.Query.CurrentEvents())
        {
            string message = (bHoMEvent.Message ?? string.Empty).Trim();
            string type = bHoMEvent.Type.ToString().ToLowerInvariant();
            if (asNotes)
            {
                errors.Add(message);
                eventLog.Note("bhom.adapter.level", message);
            }
            else if (type.Contains("error"))
            {
                errors.Add(message);
                eventLog.Error("bhom.adapter.error", message);
            }
            else if (type.Contains("warning"))
            {
                eventLog.Warning("bhom.adapter.warning", message);
            }
            else
            {
                eventLog.Note("bhom.adapter.note", message);
            }
        }
    }
}
