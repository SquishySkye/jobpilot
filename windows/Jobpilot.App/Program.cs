using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;

namespace Jobpilot.App;

/// <summary>
/// Eigener Einstieg statt des erzeugten (DISABLE_XAML_GENERATED_MAIN): So landen auch Fehler im Protokoll,
/// die auftreten, bevor es ein Fenster gibt. Nur eine Jobpilot-Instanz, sonst stritten sich zwei Kerne um die Daten.
/// </summary>
public static class Program
{
    [STAThread]
    public static int Main()
    {
        using var instance = new Mutex(true, @"Local\Jobpilot.Instance", out var first);
        if (!first) return 0;

        CrashLog.Write($"Start {Environment.OSVersion.VersionString}");
        AppDomain.CurrentDomain.UnhandledException += (_, e) =>
        {
            if (e.ExceptionObject is Exception exception) CrashLog.Fatal(exception);
        };
        try
        {
            WinRT.ComWrappersSupport.InitializeComWrappers();
            Application.Start(_ =>
            {
                SynchronizationContext.SetSynchronizationContext(new DispatcherQueueSynchronizationContext(DispatcherQueue.GetForCurrentThread()));
                new App();
            });
            return 0;
        }
        catch (Exception e)
        {
            CrashLog.Fatal(e);
            return 1;
        }
    }
}
