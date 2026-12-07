using System.ComponentModel;
using System.Diagnostics;
using System.Text.RegularExpressions;

namespace BHoMRevitGateway;

/// <summary>The running Revit processes and their year, without any BHoM or Revit API reference.</summary>
public static class RevitProcess
{
    public static Process[] Running() =>
        Process.GetProcessesByName("Revit").Where(process => !process.HasExited).ToArray();

    /// <summary>The year of the single running Revit, or null when none, several, or it cannot be read.</summary>
    public static string? DetectRunningVersion()
    {
        Process[] processes = Running();
        return processes.Length == 1 ? VersionOf(processes[0]) : null;
    }

    /// <summary>The Revit year from the install folder ("Revit 2025"), else from the file version (25.x).</summary>
    public static string? VersionOf(Process process)
    {
        try
        {
            ProcessModule? module = process.MainModule;
            if (module is null)
            {
                return null;
            }

            Match match = Regex.Match(module.FileName ?? string.Empty, @"Revit (\d{4})");
            if (match.Success)
            {
                return match.Groups[1].Value;
            }

            int major = module.FileVersionInfo.ProductMajorPart;
            return major is >= 20 and < 100 ? (2000 + major).ToString() : null;
        }
        catch (Exception exception) when (exception is Win32Exception or InvalidOperationException)
        {
            return null;
        }
    }
}
