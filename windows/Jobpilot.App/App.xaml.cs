using Microsoft.UI.Xaml;

namespace Jobpilot.App;

public partial class App : Application
{
    private MainWindow? _window;

    public App()
    {
        InitializeComponent();
        // Ohne das verschwände ein Fehler in der Oberfläche spurlos
        UnhandledException += (_, e) =>
        {
            CrashLog.Write(e.Exception);
            e.Handled = true;          // eine fehlerhafte Seite soll nicht die ganze App beenden
        };
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        try
        {
            _window = new MainWindow();
            _window.Activate();
        }
        catch (Exception e)
        {
            CrashLog.Fatal(e);
            Exit();
        }
    }
}
