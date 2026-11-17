using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Windows.Storage.Pickers;

namespace Jobpilot.App.Pages;

/// <summary>
/// Unterlagen: die komplette eigene Bewerbung als Vorlage (Design bleibt, Firma/Stelle/Datum/Anschrift/Brieftext
/// wechseln je Stelle) oder einzelne Unterlagen (Deckblatt, Lebenslauf, Anschreiben, Zeugnisse, Foto).
/// Das Format (Datum, Länderzeile, Hinweise) richtet sich nach dem Land der Stelle: DIN 5008 bzw. ÖNORM A 1080.
/// Entspricht der Seite „Unterlagen“ der Linux-Fassung.
/// </summary>
public sealed class DocumentsPage(IShell shell) : ISeite
{
    // Erlaubte Dateiarten je Unterlage (wie documents.ALLOWED im Kern)
    private static readonly string[] Images = [".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"];
    private static readonly Dictionary<string, string[]> Types = new()
    {
        ["application"] = [".pdf", ".docx"],
        ["cover"] = [".pdf", .. Images],
        ["cv"] = [".pdf", .. Images],
        ["letter"] = [".pdf", ".docx", ".txt", ".md"],
        ["certificates"] = [".pdf", .. Images],
        ["photo"] = Images,
    };
    private static readonly (string Kind, string Hint)[] Singles =
    [
        ("cover", "Wird pro Stelle neu erzeugt (mit deinem Foto) – oder unten „unverändert beilegen“ wählen."),
        ("cv", "Kommt unverändert in die Mappe; sein Text dient als Profil."),
        ("letter", "Dein bisheriges Anschreiben – wird zur Vorlage und je Stelle angepasst."),
        ("photo", "In Österreich erwartet, in Deutschland freiwillig."),
        ("certificates", "Zeugnisse in dieser Reihenfolge; mehrere möglich."),
    ];

    private readonly StackPanel _application = new() { Spacing = 8 };
    private readonly StackPanel _singles = new() { Spacing = 8 };
    private readonly ComboBox _coverMode = new() { Header = "Deckblatt", MinWidth = 320 };
    private readonly ComboBox _package = new() { Header = "Aufbau", MinWidth = 320 };
    private readonly TextBox _oldCompany = Ui.Field("Alte Firma in deiner Vorlage");
    private readonly TextBox _oldTitle = Ui.Field("Alte Stelle in deiner Vorlage");
    private bool _loading;
    private UIElement? _view;

    public UIElement View => _view ??= Build();

    private UIElement Build()
    {
        _coverMode.Items.Add("Für jede Stelle neu erstellen (mit Foto)");
        _coverMode.Items.Add("Mein Deckblatt unverändert beilegen");
        _package.Items.Add("Eine PDF (Bewerbungsmappe)");
        _package.Items.Add("Einzelne Dateien");
        _coverMode.SelectionChanged += (_, _) => SaveLayout();
        _package.SelectionChanged += (_, _) => SaveLayout();
        return Ui.Page(Ui.Column(12,
            Ui.Title("Unterlagen"),
            Ui.Hint("Dein Design bleibt erhalten. Datum und Anschriftfeld richten sich nach dem Land der Stelle: " +
                    "Deutschland nach DIN 5008 („Nürnberg, 17.11.2026“), Österreich nach ÖNORM A 1080 („Graz, 17. Jänner 2027“); " +
                    "bei Post ins Ausland steht das Land in GROSSBUCHSTABEN."),
            Ui.Card(Ui.Column(10,
                Ui.Subtitle("Komplette Bewerbung als Vorlage (empfohlen)"),
                Ui.Hint("Lade deine ganze Bewerbung als EINE Datei hoch (PDF oder Word: Deckblatt, Anschreiben, Lebenslauf, " +
                        "Zeugnisse). Jobpilot tauscht je Stelle nur Firma, Stelle, Datum, Anschrift und den Brieftext – " +
                        "alles andere bleibt genau so. Word-Dateien brauchen LibreOffice."),
                _application)),
            Ui.Card(Ui.Column(10, Ui.Subtitle("Einzelne Unterlagen"),
                Ui.Hint("Nur nötig, wenn du keine komplette Bewerbung hochlädst – oder für Foto und Zeugnisse dazu."),
                _singles)),
            Ui.Card(Ui.Column(10, Ui.Subtitle("Mappe"), _coverMode, _package))));
    }

    public async Task RefreshAsync()
    {
        _ = View;
        var data = await shell.Kern.GetAsync("documents");
        var kinds = data.Obj("kinds");
        var files = data.Obj("files");
        _loading = true;
        _coverMode.SelectedIndex = data.Str("cover_mode") == "original" ? 1 : 0;
        _package.SelectedIndex = data.Str("package") == "separate" ? 1 : 0;
        _loading = false;

        // Komplette Bewerbung: Datei, Erkennung, Korrektur
        _application.Children.Clear();
        var application = files.Items("application").FirstOrDefault();
        if (application.ValueKind == JsonValueKind.Object)
        {
            _application.Children.Add(Ui.Heading("📄 " + application.Str("name")));
            var info = data.Obj("application");
            if (info.ValueKind == JsonValueKind.Object)
            {
                var roles = string.Join(", ", info.Items("roles").Select(r => RoleName(r.GetString())));
                _application.Children.Add(Ui.Hint($"{info.Int("pages")} Seiten erkannt: {roles}"));
                if (info.Str("date").Length > 0) _application.Children.Add(Ui.Hint($"Datum in der Vorlage: {info.Str("date")} – wird je Zielland neu gesetzt."));
                foreach (var problem in info.Items("problems"))
                    _application.Children.Add(Ui.Body("⚠ " + problem.GetString()));
                _oldCompany.Text = info.Str("company");
                _oldTitle.Text = info.Str("title");
                _application.Children.Add(_oldCompany);
                _application.Children.Add(_oldTitle);
                _application.Children.Add(Ui.Hint("Stimmt die Erkennung nicht? Hier korrigieren – genau diese Texte werden je Stelle ersetzt."));
            }
            _application.Children.Add(Ui.Row(
                Ui.Accent("Erkennung übernehmen", () => _ = shell.Run(async () =>
                {
                    await shell.Kern.PostAsync("application_fields", new { company = _oldCompany.Text.Trim(), title = _oldTitle.Text.Trim() });
                    shell.Notify("Übernommen.", InfoBarSeverity.Success);
                    await RefreshAsync();
                }), Symbol.Accept),
                Ui.Plain("Andere Datei", () => _ = Upload("application"), Symbol.OpenFile),
                Ui.Plain("Entfernen", () => _ = Remove("application", null), Symbol.Delete)));
        }
        else
        {
            _application.Children.Add(Ui.Accent("Komplette Bewerbung hochladen (PDF oder Word)", () => _ = Upload("application"), Symbol.Upload));
        }

        // Einzelne Unterlagen
        _singles.Children.Clear();
        foreach (var (kind, hint) in Singles)
        {
            var list = files.Items(kind).ToList();
            var column = Ui.Column(4, Ui.Heading(kinds.Str(kind)), Ui.Hint(hint));
            for (var index = 0; index < list.Count; index++)
            {
                var position = kind == "certificates" ? index : (int?)null;
                column.Children.Add(Ui.Row(Ui.Body("📎 " + list[index].Str("name")),
                    Ui.Plain("Entfernen", () => _ = Remove(kind, position), Symbol.Delete)));
            }
            if (kind == "certificates" || list.Count == 0)
                column.Children.Add(Ui.Plain(list.Count == 0 ? "Hochladen" : "Weiteres hinzufügen", () => _ = Upload(kind), Symbol.Upload));
            _singles.Children.Add(Ui.Card(column, 12));
        }
    }

    private static string RoleName(string? role) => role switch
    {
        "cover" => "Deckblatt", "letter" => "Anschreiben", "cv" => "Lebenslauf", _ => "Anlage",
    };

    /// <summary>Datei wählen und an den Kern geben (er kopiert sie in seinen privaten Ordner).</summary>
    private async Task Upload(string kind)
    {
        var picker = new FileOpenPicker();
        WinRT.Interop.InitializeWithWindow.Initialize(picker, shell.Hwnd);
        foreach (var type in Types[kind]) picker.FileTypeFilter.Add(type);
        var file = await picker.PickSingleFileAsync();
        if (file is null) return;
        await shell.Run(async () =>
        {
            var message = (await shell.Kern.PostAsync("document", new { kind, path = file.Path })).GetString() ?? "Übernommen.";
            shell.Notify(message, InfoBarSeverity.Success);
            await RefreshAsync();
        }, kind == "application" ? "Bewerbung wird gelesen …" : "Übernehme …");
    }

    private Task Remove(string kind, int? index) => shell.Run(async () =>
    {
        await shell.Kern.PostAsync("remove_document", new { kind, index });
        await RefreshAsync();
    });

    private void SaveLayout()
    {
        if (_loading) return;
        _ = shell.Run(() => shell.Kern.PostAsync("document_settings", new
        {
            cover_mode = _coverMode.SelectedIndex == 1 ? "original" : "generate",
            package = _package.SelectedIndex == 1 ? "separate" : "single",
        }));
    }
}
