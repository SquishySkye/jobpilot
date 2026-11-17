using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using WinRT.Interop;

namespace Jobpilot.App;

/// <summary>Was jede Seite vom Hauptfenster braucht (Kern, Meldungen, Navigation).</summary>
public interface IShell
{
    Kern Kern { get; }
    XamlRoot XamlRoot { get; }
    IntPtr Hwnd { get; }
    /// <summary>Arbeitsschritt ausführen: Ladebalken an, Fehler als Meldung oben, danach Zähler aktualisieren.</summary>
    Task Run(Func<Task> work, string busyText = "Wird bearbeitet …");
    void Notify(string text, InfoBarSeverity severity = InfoBarSeverity.Informational);
    void Navigate(string page);
    void ShowJob(string jobId, string tab = "ad");
}

/// <summary>Eine Seite der Navigation.</summary>
public interface ISeite
{
    UIElement View { get; }
    Task RefreshAsync();
}

/// <summary>
/// Hauptfenster: Mica-Hintergrund, eigene Titelleiste, links die Navigation wie in Windows-11-Apps.
/// Seitennamen entsprechen denen der Linux-Fassung (assistent.PAGES), damit Aktionen der Assistentin
/// auf beiden Systemen dieselben Ziele haben.
/// </summary>
public sealed class MainWindow : Window, IShell
{
    public Kern Kern { get; } = new();
    public XamlRoot XamlRoot => Content.XamlRoot;
    public IntPtr Hwnd => WindowNative.GetWindowHandle(this);

    private readonly NavigationView _navigation = new();
    private readonly ContentControl _content = new() { HorizontalContentAlignment = HorizontalAlignment.Stretch, VerticalContentAlignment = VerticalAlignment.Stretch };
    private readonly InfoBar _info = new() { IsOpen = false, Margin = new Thickness(16, 8, 16, 0) };
    private readonly ProgressBar _progress = new() { IsIndeterminate = true, Visibility = Visibility.Collapsed };
    private readonly TextBlock _busyText = new() { Style = Ui.Resource<Style>("CaptionTextBlockStyle"), VerticalAlignment = VerticalAlignment.Center };
    private readonly Dictionary<string, ISeite> _pages = new();
    private readonly Dictionary<string, NavigationViewItem> _items = new();
    private int _running;

    public MainWindow()
    {
        Title = "Jobpilot";
        SystemBackdrop = new MicaBackdrop();
        ExtendsContentIntoTitleBar = true;
        AppWindow.SetIcon(Path.Combine(AppContext.BaseDirectory, "Assets", "jobpilot.ico"));
        AppWindow.Resize(new Windows.Graphics.SizeInt32(1360, 900));

        var titleBar = new Grid { Height = 48, Padding = new Thickness(16, 0, 0, 0) };
        titleBar.Children.Add(Ui.Row(new Image { Source = new Microsoft.UI.Xaml.Media.Imaging.BitmapImage(new Uri(Path.Combine(AppContext.BaseDirectory, "Assets", "jobpilot.png"))), Width = 16, Height = 16 },
            new TextBlock { Text = "Jobpilot", Style = Ui.Resource<Style>("CaptionTextBlockStyle"), VerticalAlignment = VerticalAlignment.Center },
            _busyText));
        SetTitleBar(titleBar);

        _pages["start"] = new Pages.StartPage(this);
        _pages["jobs"] = new Pages.JobsPage(this);
        _pages["queue"] = new Pages.QueuePage(this);
        _pages["applications"] = new Pages.ApplicationsPage(this);
        _pages["search"] = new Pages.SearchPage(this);
        _pages["profile"] = new Pages.ProfilePage(this);
        _pages["documents"] = new Pages.DocumentsPage(this);
        _pages["settings"] = new Pages.SettingsPage(this);

        _navigation.IsBackButtonVisible = NavigationViewBackButtonVisible.Collapsed;
        _navigation.IsSettingsVisible = false;
        _navigation.PaneDisplayMode = NavigationViewPaneDisplayMode.Left;
        _navigation.OpenPaneLength = 220;
        AddItem("start", "Assistentin", Symbol.Home);
        AddItem("jobs", "Stellen", Symbol.List);
        AddItem("queue", "Freigabe", Symbol.Accept);
        AddItem("applications", "Bewerbungen", Symbol.Mail);
        AddItem("search", "Suche", Symbol.Find);
        AddItem("profile", "Profil", Symbol.Contact);
        AddItem("documents", "Unterlagen", Symbol.Library);
        var settings = new NavigationViewItem { Content = "Einstellungen", Icon = new SymbolIcon(Symbol.Setting), Tag = "settings" };
        _items["settings"] = settings;
        _navigation.FooterMenuItems.Add(settings);
        _navigation.SelectionChanged += (sender, args) =>
        {
            if (args.SelectedItem is NavigationViewItem { Tag: string page }) _ = ShowPage(page);
        };

        var body = new Grid();
        body.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        body.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        body.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        body.Children.Add(_progress);
        Grid.SetRow(_info, 1);
        body.Children.Add(_info);
        Grid.SetRow(_content, 2);
        body.Children.Add(_content);
        _navigation.Content = body;

        var root = new Grid();
        root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(48) });
        root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        root.Children.Add(titleBar);
        Grid.SetRow(_navigation, 1);
        root.Children.Add(_navigation);
        Content = root;

        Closed += (_, _) => Kern.Dispose();
        root.Loaded += async (_, _) => await StartAsync();
    }

    private void AddItem(string page, string text, Symbol icon)
    {
        var item = new NavigationViewItem { Content = text, Icon = new SymbolIcon(icon), Tag = page };
        _items[page] = item;
        _navigation.MenuItems.Add(item);
    }

    private async Task StartAsync()
    {
        await Run(async () =>
        {
            await Kern.StartAsync();
            await Pages.SettingsPage.RestorePasswordAsync(Kern);      // Passwort aus der Windows-Anmeldeinformationsverwaltung
        }, "Jobpilot startet …");
        // Für den Starttest: JOBPILOT_START_PAGE=jobs usw.
        var first = Environment.GetEnvironmentVariable("JOBPILOT_START_PAGE") is { Length: > 0 } page && _items.ContainsKey(page) ? page : "start";
        Navigate(first);
    }

    private async Task ShowPage(string page)
    {
        if (!_pages.TryGetValue(page, out var seite)) return;
        _content.Content = seite.View;
        await Run(seite.RefreshAsync, "Lädt …");
        await UpdateQueueBadge();
    }

    /// <summary>Anzahl wartender Bewerbungen als Zahl an „Freigabe“.</summary>
    private async Task UpdateQueueBadge()
    {
        try
        {
            var status = await Kern.GetAsync("status");
            var count = status.Int("queue") ?? 0;
            _items["queue"].InfoBadge = count > 0 ? new InfoBadge { Value = count } : null;
        }
        catch (KernException)
        {
        }
    }

    public void Navigate(string page)
    {
        if (_items.TryGetValue(page, out var item))
        {
            if (ReferenceEquals(_navigation.SelectedItem, item)) _ = ShowPage(page);
            else _navigation.SelectedItem = item;
        }
    }

    public void ShowJob(string jobId, string tab = "ad")
    {
        ((Pages.JobsPage)_pages["jobs"]).Select(jobId, tab);
        Navigate("jobs");
    }

    public async Task Run(Func<Task> work, string busyText = "Wird bearbeitet …")
    {
        _running++;
        _progress.Visibility = Visibility.Visible;
        _busyText.Text = "· " + busyText;
        try
        {
            await work();
        }
        catch (KernException e)
        {
            Notify(e.Message, InfoBarSeverity.Error);
        }
        catch (Exception e)
        {
            CrashLog.Write(e);
            Notify("Unerwarteter Fehler: " + e.Message, InfoBarSeverity.Error);
        }
        finally
        {
            if (--_running == 0)
            {
                _progress.Visibility = Visibility.Collapsed;
                _busyText.Text = "";
            }
        }
    }

    public void Notify(string text, InfoBarSeverity severity = InfoBarSeverity.Informational)
    {
        _info.Message = text;
        _info.Severity = severity;
        _info.IsOpen = true;
        _ = UpdateQueueBadge();
    }
}
