using System.Runtime.InteropServices;

namespace Jobpilot.App;

/// <summary>Schreibt Fehler in den Datenordner, damit sie sich auch ohne Konsole finden lassen.</summary>
internal static partial class CrashLog
{
    public static string LogPath => Path.Combine(Kern.DataFolder, "protokoll.txt");

    public static void Write(Exception exception) => Write(exception.ToString());

    /// <summary>Darf nie selbst werfen: Ein Fehler beim Protokollieren würde sonst den eigentlichen verdecken.</summary>
    public static void Write(string text)
    {
        try
        {
            Directory.CreateDirectory(Kern.DataFolder);
            File.AppendAllText(LogPath, $"{DateTime.Now:s} {text}{Environment.NewLine}");
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
        }
    }

    /// <summary>Startfehler melden – bewusst mit der einfachen Windows-Meldung, die auch ohne WinUI geht.</summary>
    public static void Fatal(Exception exception)
    {
        Write(exception);
        MessageBoxW(IntPtr.Zero, $"Jobpilot konnte nicht starten.\n\n{exception.GetType().Name}: {exception.Message}\n\nDetails: {LogPath}",
            "Jobpilot", 0x10);
    }

    [LibraryImport("user32.dll", StringMarshalling = StringMarshalling.Utf16)]
    private static partial int MessageBoxW(IntPtr window, string text, string caption, uint type);
}
