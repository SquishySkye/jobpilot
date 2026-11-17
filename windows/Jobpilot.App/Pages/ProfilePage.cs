using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Windows.Storage.Pickers;

namespace Jobpilot.App.Pages;

/// <summary>Profil (Briefkopf, Land, Lebenslauf/Erfahrung, Kenntnisse) und die Vorlage fürs Anschreiben.</summary>
public sealed class ProfilePage(IShell shell) : ISeite
{
    private readonly TextBox _name = Ui.Field("Vollständiger Name");
    private readonly TextBox _email = Ui.Field("E-Mail (auch Absender der Bewerbungen)");
    private readonly TextBox _phone = Ui.Field("Telefon (optional)");
    private readonly TextBox _street = Ui.Field("Straße und Hausnummer");
    private readonly TextBox _city = Ui.Field("PLZ und Wohnort", "1010 Wien");
    private readonly ComboBox _country = new() { Header = "Land", MinWidth = 260 };
    private readonly TextBox _summary = Ui.Field("Erfahrung, Ausbildung und Qualifikationen (Grundlage für KI und Anschreiben)", "", multiline: true, height: 260);
    private readonly TextBox _skills = Ui.Field("Kenntnisse (mit Komma trennen)");
    private readonly TextBox _template = Ui.Field("Musteranschreiben (Anrede bis Gruß)", "", multiline: true, height: 260);
    private List<string> _countryKeys = [];
    private UIElement? _view;

    public UIElement View => _view ??= Ui.Page(Ui.Column(12,
        Ui.Title("Profil"),
        Ui.Card(Ui.Column(10, Ui.Heading("Kontakt (Briefkopf)"), _name, _email, _phone, _street, _city, _country,
            Ui.Hint("Land bestimmt Anschriftfeld (Land nur bei Post ins Ausland), „Jänner“ in Österreich und die Quellen der Suche."))),
        Ui.Card(Ui.Column(10, Ui.Heading("Erfahrung"),
            Ui.Row(Ui.Plain("Lebenslauf importieren (PDF, DOCX, TXT)", () => _ = ImportCv(), Symbol.Import)),
            _summary, _skills)),
        Ui.Card(Ui.Column(10, Ui.Heading("Vorlage fürs Anschreiben"),
            Ui.Hint("Platzhalter: {firma} {stelle} {ort} {name} {email} {telefon} {strasse} {wohnort} {profil} {skills} {datum}"),
            _template)),
        Ui.Row(Ui.Accent("Speichern", () => _ = Save(), Symbol.Save))));

    public async Task RefreshAsync()
    {
        _ = View;
        var all = await shell.Kern.GetAsync("settings");
        var profile = all.Obj("profile");
        _name.Text = profile.Str("name");
        _email.Text = profile.Str("email");
        _phone.Text = profile.Str("phone");
        _street.Text = profile.Str("street");
        _city.Text = profile.Str("city");
        _summary.Text = profile.Str("summary");
        _skills.Text = profile.Str("skills");
        _template.Text = all.Str("template");
        _countryKeys = SearchPage.Fill(_country, all.Obj("choices").Obj("countries"), profile.Str("country"));
    }

    private static string Lines(string text) => text.Replace("\r\n", "\n").Replace('\r', '\n');

    private Task Save() => shell.Run(async () =>
    {
        var saved = await shell.Kern.PostAsync("settings", new
        {
            profile = new Dictionary<string, string>
            {
                ["name"] = _name.Text.Trim(), ["email"] = _email.Text.Trim(), ["phone"] = _phone.Text.Trim(),
                ["street"] = _street.Text.Trim(), ["city"] = _city.Text.Trim(),
                ["country"] = _countryKeys.ElementAtOrDefault(_country.SelectedIndex) ?? "",
                ["summary"] = Lines(_summary.Text), ["skills"] = _skills.Text.Trim(),
            },
            template = Lines(_template.Text),
        });
        // Umzug nach Österreich: Der Kern schaltet die Österreich-Suche ein und sagt Bescheid
        shell.Notify(saved.Str("notice") is { Length: > 0 } notice ? notice : "Profil gespeichert.", InfoBarSeverity.Success);
    });

    /// <summary>Lebenslauf wählen; der Kern liest den Text heraus, er landet zum Prüfen im Feld „Erfahrung“.</summary>
    private async Task ImportCv()
    {
        var picker = new FileOpenPicker();
        WinRT.Interop.InitializeWithWindow.Initialize(picker, shell.Hwnd);   // nötig in Desktop-Apps ohne Paket
        foreach (var type in new[] { ".pdf", ".docx", ".txt", ".md" }) picker.FileTypeFilter.Add(type);
        var file = await picker.PickSingleFileAsync();
        if (file is null) return;
        await shell.Run(async () =>
        {
            _summary.Text = (await shell.Kern.PostAsync("cv_text", new { path = file.Path })).GetString() ?? "";
            shell.Notify("Lebenslauf gelesen – bitte den Text prüfen und speichern.");
        }, "Lese Lebenslauf …");
    }
}
