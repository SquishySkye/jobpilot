using System.Diagnostics;
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Jobpilot.App.Pages;

/// <summary>
/// Stellen: links die Trefferliste (Filter, Textsuche, Passung, Gehalt), rechts zur gewählten Stelle
/// Anzeige, KI-Bewertung und die Bewerbung (Anschreiben, Empfänger, Firmenanschrift, PDF, Senden).
/// Entspricht der Seite „Stellen“ der Linux-Fassung.
/// </summary>
public sealed class JobsPage : ISeite
{
    private static readonly (string Key, string Label)[] Filters =
        [("offen", "Offen"), ("", "Alle"), ("beworben", "Beworben"), ("ignoriert", "Ignoriert")];

    private readonly IShell _shell;
    private readonly ComboBox _filter = new() { MinWidth = 130 };
    private readonly TextBox _query = new() { PlaceholderText = "Titel, Firma oder Ort …" };
    private readonly ListView _list = new() { SelectionMode = ListViewSelectionMode.Single };
    private readonly List<string> _ids = [];
    private readonly TextBlock _count = Ui.Hint();

    // Detail
    private readonly TextBlock _title = Ui.Title("Keine Stelle gewählt");
    private readonly TextBlock _meta = Ui.Hint();
    private readonly Pivot _tabs = new();
    private readonly TextBlock _ad = Ui.Body();
    private readonly TextBlock _review = Ui.Body();
    private readonly TextBox _draft = Ui.Field("Anschreiben (von der Anrede bis zum Gruß)", "", multiline: true, height: 360);
    private readonly TextBox _recipient = Ui.Field("Empfänger (E-Mail)", "bewerbung@firma.at");
    private readonly CheckBox _recipientOk = new() { Content = "Empfänger geprüft" };
    private readonly CheckBox _approved = new() { Content = "Text geprüft und freigegeben" };
    private readonly TextBox _street = Ui.Field("Straße und Hausnummer der Firma");
    private readonly TextBox _place = Ui.Field("PLZ und Ort der Firma", "1010 Wien");
    private readonly TextBlock _addressNote = Ui.Hint();
    private readonly TextBlock _format = Ui.Hint();          // Länderformat (DIN 5008 / ÖNORM A 1080) + Hinweise
    private readonly StackPanel _detail = new() { Spacing = 8 };
    private string? _current;
    private string _wantedTab = "ad";
    private JsonElement _job;
    private bool _loading;

    public UIElement View { get; }

    public JobsPage(IShell shell)
    {
        _shell = shell;
        foreach (var (_, label) in Filters) _filter.Items.Add(label);
        _filter.SelectedIndex = 0;
        _filter.SelectionChanged += (_, _) => { if (!_loading) _ = _shell.Run(RefreshAsync); };
        _query.TextChanged += (_, _) => { if (!_loading) _ = _shell.Run(RefreshAsync); };
        _list.SelectionChanged += (_, _) =>
        {
            if (_loading || _list.SelectedIndex < 0 || _list.SelectedIndex >= _ids.Count) return;
            _current = _ids[_list.SelectedIndex];
            _ = _shell.Run(LoadDetail);
        };

        var tools = Ui.Row(Ui.Plain("Stelle aus Link", () => _ = LinkDialog(), Symbol.Link),
                           Ui.Plain("Von Hand", () => _ = ManualDialog(), Symbol.Add));
        var leftTop = Ui.Column(8, Ui.Title("Stellen"), Ui.Row(_filter), _query, tools, _count);
        var left = new Grid { RowSpacing = 8, Width = 420 };
        left.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        left.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        left.Children.Add(leftTop);
        Grid.SetRow(_list, 1);
        left.Children.Add(_list);

        _tabs.Items.Add(new PivotItem { Header = "Anzeige", Tag = "ad", Content = new ScrollViewer { Content = _ad } });
        _tabs.Items.Add(new PivotItem { Header = "Bewertung", Tag = "review", Content = new ScrollViewer { Content = _review } });
        _tabs.Items.Add(new PivotItem { Header = "Bewerbung", Tag = "apply", Content = new ScrollViewer { Content = BuildApplyTab() } });

        var actions = Ui.Row(
            Ui.Plain("Originalanzeige", OpenOriginal, Symbol.World),
            Ui.Accent("Mit Profil prüfen", () => _ = Work("review", "KI prüft …"), Symbol.Like),
            Ui.Plain("Ignorieren", () => _ = Work("ignore", "…"), Symbol.Cancel));
        _detail.Children.Add(_title);
        _detail.Children.Add(_meta);
        _detail.Children.Add(actions);
        var right = new Grid { RowSpacing = 8 };
        right.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        right.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        right.Children.Add(_detail);
        Grid.SetRow(_tabs, 1);
        right.Children.Add(_tabs);

        var layout = new Grid { ColumnSpacing = 24, Padding = new Thickness(24, 16, 24, 16) };
        layout.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        layout.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        layout.Children.Add(left);
        Grid.SetColumn(right, 1);
        layout.Children.Add(right);
        View = layout;
    }

    private UIElement BuildApplyTab()
    {
        var address = Ui.Column(8, Ui.Heading("Anschrift der Firma (Pflicht fürs Anschreiben)"), _addressNote,
            _street, _place, Ui.Plain("Im Internet suchen", () => _ = Work("find_address", "Suche Anschrift …"), Symbol.Find));
        var buttons1 = Ui.Row(
            Ui.Plain("Aus Vorlage", () => _ = Prepare(false), Symbol.Document),
            Ui.Plain("Mit KI anpassen", () => _ = Prepare(true), Symbol.Edit),
            Ui.Plain("Speichern", () => _ = _shell.Run(async () => { await Save(); _shell.Notify("Gespeichert."); }), Symbol.Save));
        var buttons2 = Ui.Row(
            Ui.Plain("PDF ansehen", () => _ = Export(openPdf: true), Symbol.View),
            Ui.Plain("Exportieren", () => _ = Export(openPdf: false), Symbol.Folder),
            Ui.Plain("Über Portal beworben", () => _ = Portal(), Symbol.Accept),
            Ui.Accent("Bewerbung senden", () => _ = Send(), Symbol.Send));
        return Ui.Column(12, _format, Ui.Card(address), _recipient, _recipientOk, buttons1, _draft, _approved, buttons2,
            Ui.Hint("Gesendet wird nur mit „Bewerbung senden“ – nach einer Rückfrage. Das SMTP-Passwort steht unter Einstellungen."));
    }

    /// <summary>Von außen (Assistentin, Freigabe): diese Stelle zeigen, Reiter wählen.</summary>
    public void Select(string jobId, string tab)
    {
        _current = jobId;
        _wantedTab = tab;
        _filter.SelectedIndex = 1;        // „Alle“, damit sie sicher in der Liste steht
    }

    public async Task RefreshAsync()
    {
        _loading = true;
        try
        {
            var filter = Filters[Math.Max(0, _filter.SelectedIndex)].Key;
            var jobs = await _shell.Kern.GetAsync($"jobs?status={filter}&q={Uri.EscapeDataString(_query.Text)}");
            _list.Items.Clear();
            _ids.Clear();
            foreach (var job in jobs.Items())
            {
                _ids.Add(job.Str("id"));
                _list.Items.Add(ListEntry(job));
            }
            _count.Text = $"{_ids.Count} Stellen";
            var index = _current is null ? -1 : _ids.IndexOf(_current);
            _list.SelectedIndex = index;
        }
        finally
        {
            _loading = false;
        }
        if (_current is not null) await LoadDetail();
    }

    private static UIElement ListEntry(JsonElement job)
    {
        var text = Ui.Column(2, Ui.Heading(job.Str("title")),
            Ui.Hint($"{job.Str("company")} · {job.Str("location")}" + (job.Str("salary") is { Length: > 0 } pay ? $" · {pay}" : "")),
            Ui.Hint($"{job.Str("status")} · {job.Str("source")}"));
        var grid = new Grid { ColumnSpacing = 10, Padding = new Thickness(0, 6, 0, 6) };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        grid.Children.Add(text);
        if (job.Int("score") is int score)
        {
            var badge = Ui.Badge(score.ToString(), Ui.ScoreBrush(score));
            Grid.SetColumn(badge, 1);
            grid.Children.Add(badge);
        }
        return grid;
    }

    private async Task LoadDetail()
    {
        if (_current is null) return;
        _job = await _shell.Kern.GetAsync($"job?id={Uri.EscapeDataString(_current)}");
        _title.Text = _job.Str("title");
        var pay = _job.Str("salary");
        _meta.Text = $"{_job.Str("company")} · {_job.Str("location")}" + (pay.Length > 0 ? $" · {pay}" : "") + $" · {_job.Str("source")} · {_job.Str("status")}";
        var mails = string.Join(", ", _job.Items("email_candidates").Select(e => e.GetString()));
        _ad.Text = (mails.Length > 0 ? "E-Mail-Adressen in der Anzeige: " + mails + "\n\n" : "")
                   + (_job.Bool("description_loaded") ? _job.Str("description") : "Die Beschreibung wird beim Prüfen oder Anschreiben geladen – oder „Originalanzeige“ öffnen.");
        var review = _job.Obj("review");
        _review.Text = review.ValueKind == JsonValueKind.Object
            ? $"KI-Passung: {review.Int("score")}/100 (Modell {review.Str("model")})\n\n{review.Str("summary")}\n\nStärken:\n{List(review, "strengths")}\n\nLücken:\n{List(review, "gaps")}"
            : "Noch nicht bewertet – „Mit Profil prüfen“ lässt die KI die Anzeige mit deinem Profil vergleichen.";
        _draft.Text = _job.Str("draft");
        _recipient.Text = _job.Str("recipient");
        _approved.IsChecked = _job.Bool("draft_approved");
        var address = _job.Obj("address");
        _street.Text = address.Str("street");
        _place.Text = $"{address.Str("postcode")} {address.Str("city")}".Trim();
        _addressNote.Text = address.ValueKind == JsonValueKind.Object ? "Quelle: " + address.Str("source") : "Noch keine Anschrift – ohne sie wird nichts gesendet.";
        var hints = string.Join("\n", _job.Items("hints").Select(h => "💡 " + h.GetString()));
        _format.Text = $"Format nach dem Land der Stelle: {_job.Str("country")} ({_job.Str("norm")})" + (hints.Length > 0 ? "\n" + hints : "");
        foreach (PivotItem item in _tabs.Items)
            if ((string)item.Tag == _wantedTab) _tabs.SelectedItem = item;
        _wantedTab = "ad";
    }

    private static string List(JsonElement review, string name) =>
        string.Join("\n", review.Items(name).Select(item => "• " + (item.ValueKind == JsonValueKind.String ? item.GetString() : item.ToString())));

    /// <summary>Eingaben der Bewerbung speichern (Text nur, wenn er geändert wurde – wie unter Linux).</summary>
    private async Task Save()
    {
        if (_current is null) throw new KernException("Bitte zuerst eine Stelle auswählen.");
        var changed = _draft.Text.Replace("\r\n", "\n").Replace('\r', '\n') != _job.Str("draft");
        await _shell.Kern.PostAsync("draft", new
        {
            id = _current, text = changed ? _draft.Text.Replace("\r\n", "\n").Replace('\r', '\n') : null,
            approved = _approved.IsChecked == true, recipient = _recipient.Text.Trim(), recipient_confirmed = _recipientOk.IsChecked == true,
        });
        var address = _job.Obj("address");
        var oldPlace = $"{address.Str("postcode")} {address.Str("city")}".Trim();
        if (_street.Text.Trim() != address.Str("street") || _place.Text.Trim() != oldPlace)
            await _shell.Kern.PostAsync("address", new { id = _current, street = _street.Text.Trim(), place = _place.Text.Trim() });
    }

    private Task Work(string action, string busy) => _shell.Run(async () =>
    {
        if (_current is null) throw new KernException("Bitte zuerst eine Stelle auswählen.");
        await _shell.Kern.PostAsync(action, new { id = _current });
        await RefreshAsync();
    }, busy);

    private Task Prepare(bool ai) => _shell.Run(async () =>
    {
        if (_current is null) throw new KernException("Bitte zuerst eine Stelle auswählen.");
        await _shell.Kern.PostAsync("prepare", new { id = _current, ai });
        _wantedTab = "apply";
        await LoadDetail();
    }, ai ? "KI schreibt …" : "Anschreiben entsteht …");

    private Task Export(bool openPdf) => _shell.Run(async () =>
    {
        if (!_job.Str("status").StartsWith("Gesendet") && !_job.Str("status").StartsWith("Beworben")) await Save();
        var files = (await _shell.Kern.PostAsync("export", new { id = _current })).Items().Select(f => f.GetString() ?? "").ToList();
        if (files.Count == 0) return;
        Open(openPdf && files.Count > 1 ? files[1] : Path.GetDirectoryName(files[0])!);
    }, "Mappe entsteht …");

    private async Task Send()
    {
        if (_current is null) return;
        var confirm = new ContentDialog
        {
            XamlRoot = _shell.XamlRoot, Title = "Bewerbung jetzt senden?",
            Content = $"An {_recipient.Text.Trim()} – {_job.Str("title")} bei {_job.Str("company")}.",
            PrimaryButtonText = "Senden", CloseButtonText = "Abbrechen", DefaultButton = ContentDialogButton.Close,
        };
        if (await confirm.ShowAsync() != ContentDialogResult.Primary) return;
        await _shell.Run(async () =>
        {
            await Save();
            await _shell.Kern.PostAsync("send", new { id = _current });
            _shell.Notify("Dein Mailserver hat die Bewerbung angenommen. 🎉", InfoBarSeverity.Success);
            await RefreshAsync();
        }, "Wird gesendet …");
    }

    private Task Portal() => _shell.Run(async () =>
    {
        await _shell.Kern.PostAsync("portal", new { id = _current });
        _shell.Notify("Als „über Portal beworben“ vermerkt.", InfoBarSeverity.Success);
        await RefreshAsync();
    });

    private void OpenOriginal()
    {
        if (_job.Str("url") is { Length: > 0 } url) Open(url);
        else _shell.Notify("Für diese Stelle ist kein Link hinterlegt.");
    }

    internal static void Open(string target) => Process.Start(new ProcessStartInfo(target) { UseShellExecute = true });

    private async Task LinkDialog()
    {
        var box = new TextBox { PlaceholderText = "https://www.karriere.at/jobs/…" };
        var dialog = new ContentDialog
        {
            XamlRoot = _shell.XamlRoot, Title = "Bewerbung aus Link", PrimaryButtonText = "Übernehmen", CloseButtonText = "Abbrechen",
            Content = Ui.Column(8, Ui.Hint("Link einer Stellenanzeige (Arbeitsagentur, AMS, karriere.at, Firmenseite …). Jobpilot liest Titel, Firma und Text."), box),
        };
        if (await dialog.ShowAsync() != ContentDialogResult.Primary || box.Text.Trim().Length == 0) return;
        await _shell.Run(async () =>
        {
            var id = (await _shell.Kern.PostAsync("link", new { url = box.Text.Trim() })).GetString();
            if (id is not null) Select(id, "apply");
            await RefreshAsync();
        }, "Lese Anzeige …");
    }

    private async Task ManualDialog()
    {
        var title = Ui.Field("Stellentitel");
        var company = Ui.Field("Firma");
        var location = Ui.Field("Ort");
        var url = Ui.Field("Link (optional)");
        var text = Ui.Field("Anzeigentext", "", multiline: true, height: 160);
        var dialog = new ContentDialog
        {
            XamlRoot = _shell.XamlRoot, Title = "Stelle von Hand hinzufügen", PrimaryButtonText = "Hinzufügen", CloseButtonText = "Abbrechen",
            Content = new ScrollViewer { Content = Ui.Column(8, title, company, location, url, text) },
        };
        if (await dialog.ShowAsync() != ContentDialogResult.Primary) return;
        await _shell.Run(async () =>
        {
            var id = (await _shell.Kern.PostAsync("manual", new { title = title.Text, company = company.Text, location = location.Text, description = text.Text, url = url.Text })).GetString();
            if (id is not null) Select(id, "ad");
            await RefreshAsync();
        });
    }
}
