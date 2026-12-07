using System.Diagnostics;
using System.Text.Json;
using System.Text.Json.Nodes;
using BH.Adapter.Revit;
using BH.oM.Adapters.Revit;
using BH.oM.Adapters.Revit.Requests;
using BH.oM.Adapters.Revit.Settings;
using BH.oM.Base.Debugging;
using BHoMSerialiser = BH.Engine.Serialiser.Convert;

namespace BHoMRevitGateway;

public static class RevitBridge
{
    private const int PushPort = 14128;
    private const int PullPort = 14129;

    public static string Run(CommandLineOptions options, EventLog eventLog)
    {
        PullRequest request = JsonIO.Read<PullRequest>(options.RequestPath);
        RequestValidator.Validate(request);

        string documentName = ConfirmActiveDocument(
            request.ExpectedDocumentName,
            request.RevitVersion
        );
        eventLog.Note(
            "revit.pull.started",
            $"Pulling read-only snapshot for job '{request.JobId}'."
        );

        RevitSettings settings = new()
        {
            ConnectionSettings = new ConnectionSettings
            {
                PushPort = PushPort,
                PullPort = PullPort,
                MaxMinutesToWait = 10,
            },
        };
        RevitAdapter adapter = new(settings, active: true);
        if (!adapter.IsValid())
        {
            throw new InvalidOperationException(
                "The BHoM Revit adapter could not initialize its local socket links."
            );
        }

        RevitPullConfig pullConfig = new()
        {
            PullMaterialTakeOff = true,
            GeometryConfig = new PullGeometryConfig
            {
                PullEdges = false,
                PullSurfaces = false,
                PullMeshes = false,
            },
            RepresentationConfig = new PullRepresentationConfig
            {
                PullRenderMesh = false,
            },
        };

        List<object> pulledObjects = [];
        List<string> adapterErrors = [];
        bool truncated = false;
        foreach (string category in request.Filters.Categories)
        {
            eventLog.Note(
                "revit.category.started",
                $"Pulling Revit category '{category}'."
            );
            BH.Engine.Base.Compute.ClearCurrentEvents();
            List<object> categoryObjects = adapter.Pull(
                new FilterByCategory
                {
                    CategoryName = category,
                    CaseSensitive = false,
                },
                actionConfig: pullConfig
            ).ToList();
            CaptureAdapterEvents(eventLog, adapterErrors, category);

            foreach (object item in categoryObjects)
            {
                if (pulledObjects.Count >= request.Options.ElementLimit)
                {
                    truncated = true;
                    break;
                }

                pulledObjects.Add(item);
            }

            if (truncated)
            {
                break;
            }
        }

        if (pulledObjects.Count == 0)
        {
            string details = adapterErrors.Count == 0
                ? "The adapter did not report a detailed error."
                : string.Join(" | ", adapterErrors.Distinct());
            throw new InvalidOperationException(
                "The Revit listener returned no BHoM objects. Confirm that Revit "
                + $"{request.RevitVersion} has an active document, the BHoM listener is activated, "
                + "and the selected categories contain model elements. "
                + $"Adapter details: {details}"
            );
        }

        if (truncated)
        {
            eventLog.Warning(
                "revit.pull.truncated",
                $"The snapshot was limited to {request.Options.ElementLimit} elements."
            );
        }

        string serializedObjects = BHoMSerialiser.ToJsonArray(pulledObjects);
        JsonArray elements = BHoMJsonProjection.ParseElementArray(
            serializedObjects
        );
        if (!request.Options.IncludeParameters)
        {
            BHoMJsonProjection.RemovePulledParameters(elements);
        }

        string bHoMVersion =
            typeof(BH.oM.Base.IBHoMObject).Assembly.GetName().Version?.ToString()
            ?? "unknown";
        MetadataDocument metadata = BHoMJsonProjection.BuildMetadata(
            elements,
            request,
            documentName,
            bHoMVersion
        );
        JsonObject takeoff = BHoMJsonProjection.BuildGeneralMaterialTakeoff(
            elements,
            documentName
        );

        JsonSerializerOptions bHoMJsonOptions = new() { WriteIndented = true };
        JsonIO.WriteText(
            options.ElementsPath,
            elements.ToJsonString(bHoMJsonOptions) + Environment.NewLine
        );
        JsonIO.Write(options.MetadataPath, metadata);
        JsonIO.WriteText(
            options.TakeoffPath,
            takeoff.ToJsonString(bHoMJsonOptions) + Environment.NewLine
        );

        eventLog.Note(
            "revit.pull.completed",
            $"Created a snapshot containing {elements.Count} BHoM objects."
        );
        return request.JobId;
    }

    private static void CaptureAdapterEvents(
        EventLog eventLog,
        List<string> adapterErrors,
        string category
    )
    {
        foreach (Event bHoMEvent in BH.Engine.Base.Query.CurrentEvents())
        {
            string message = string.IsNullOrWhiteSpace(bHoMEvent.Message)
                ? $"BHoM emitted {bHoMEvent.Type} while pulling '{category}'."
                : bHoMEvent.Message.Trim();
            string eventType = bHoMEvent.Type.ToString().ToLowerInvariant();

            if (eventType.Contains("error"))
            {
                adapterErrors.Add($"{category}: {message}");
                eventLog.Error("bhom.adapter.error", message);
            }
            else if (eventType.Contains("warning"))
            {
                eventLog.Warning("bhom.adapter.warning", message);
            }
            else
            {
                eventLog.Note("bhom.adapter.note", message);
            }
        }
    }

    private static string ConfirmActiveDocument(string? expectedDocumentName, string requestedVersion)
    {
        Process[] processes = RevitProcess.Running();
        if (processes.Length != 1)
        {
            throw new InvalidOperationException(
                "Exactly one Revit process must be running before a live pull."
            );
        }

        string? runningVersion = RevitProcess.VersionOf(processes[0]);
        if (runningVersion is not null && runningVersion != requestedVersion)
        {
            throw new InvalidOperationException(
                $"The request is for Revit {requestedVersion}, but Revit {runningVersion} is running."
            );
        }

        string title = processes[0].MainWindowTitle.Trim();
        string expected = expectedDocumentName?.Trim() ?? string.Empty;
        if (!string.IsNullOrWhiteSpace(expected))
        {
            string stem = Path.GetFileNameWithoutExtension(expected);
            if (
                string.IsNullOrWhiteSpace(title)
                || title.IndexOf(stem, StringComparison.OrdinalIgnoreCase) < 0
            )
            {
                throw new InvalidOperationException(
                    $"The active Revit window does not match expected document '{expected}'. "
                    + $"Active window title: '{title}'."
                );
            }

            return expected;
        }

        return string.IsNullOrWhiteSpace(title) ? "Active Revit document" : title;
    }
}
