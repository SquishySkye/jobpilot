using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Jobpilot.App.Pages;

/// <summary>
/// Suche: Suchbegriffe, Ort/PLZ, Umkreis, Quellen. Für Österreich die Region (Bundesland oder engere
/// NUTS-3-Region, „Automatisch“ nimmt sie aus Ort/PLZ bzw. dem Wohnort).
/// </summary>
public sealed class SearchPage(IShell shell) : ISeite
{
    private readonly TextBox _terms = Ui.Field("Berufe oder Suchbegriffe (mit Komma trennen)", "Elektriker, Elektrotechniker");
    private readonly TextBox _location = Ui.Field("Ort oder PLZ (leer = überall)", "8010 Graz");
    private readonly NumberBox _radius = new() { Header = "Umkreis in km (Deutschland)", Minimum = 0, Maximum = 200, SmallChange = 5, SpinButtonPlacementMode = NumberBoxSpinButtonPlacementMode.Inline };
    private readonly ComboBox _offer = new() { Header = "Angebotsart", MinWidth = 260 };
    private readonly ToggleSwitch _remote = new() { Header = "Nur Homeoffice/Remote", OnContent = "An", OffContent = "Aus" };
    private readonly StackPanel _sources = new() { Spacing = 4 };
    private readonly ComboBox _region = new() { Header = "Region (Österreich)", MinWidth = 320 };
    private readonly TextBox _required = Ui.Field("Diese Begriffe müssen vorkommen (optional)");
    private readonly TextBox _excluded = Ui.Field("Diese Begriffe ausschließen (optional)");
    private readonly Dictionary<string, ToggleSwitch> _sourceSwitches = new();
    private List<string> _offerKeys = [];
    private List<string> _regionKeys = [];
    private UIElement? _view;

    private static readonly Dictionary<string, string> SourceHints = new()
    {
        ["ba"] = "Deutschland – größte Stellenbörse, Umkreissuche um Ort/PLZ",
        ["eures"] = "Österreich – offizielle EU-Stellensuche, enthält die Stellen des AMS",
        ["arbeitnow"] = "International, oft englischsprachig/Tech",
    };

    public UIElement View => _view ??= Ui.Page(Ui.Column(12,
        Ui.Title("Suche"),
        Ui.Card(Ui.Column(10, Ui.Heading("Was und wo"), _terms, _location, _radius, _offer, _remote)),
        Ui.Card(Ui.Column(10, Ui.Heading("Quellen"), _sources, _region,
            Ui.Hint("In Österreich lebend? Unter „Profil“ das Land wählen – dann schaltet Jobpilot die Österreich-Suche ein."))),
        Ui.Card(Ui.Column(10, Ui.Heading("Filter"), _required, _excluded)),
        Ui.Row(Ui.Accent("Speichern und suchen", () => _ = SaveAndSearch(), Symbol.Find),
               Ui.Plain("Nur speichern", () => _ = shell.Run(async () => { await Save(); shell.Notify("Gespeichert."); }), Symbol.Save))));

    public async Task RefreshAsync()
    {
        _ = View;
        var all = await shell.Kern.GetAsync("settings");
        var search = all.Obj("search");
        var choices = all.Obj("choices");
        _terms.Text = search.Str("terms");
        _location.Text = search.Str("location");
        _radius.Value = search.Int("radius") ?? 25;
        _remote.IsOn = search.Bool("remote_only");
        _required.Text = search.Str("required");
        _excluded.Text = search.Str("excluded");

        _offerKeys = Fill(_offer, choices.Obj("offer_types"), search.Str("offer_type"));
        _regionKeys = Fill(_region, choices.Obj("regions"), search.Str("at_region"));
        var active = search.Items("sources").Select(s => s.GetString()).ToHashSet();
        _sources.Children.Clear();
        _sourceSwitches.Clear();
        foreach (var source in choices.Obj("sources").EnumerateObject())
        {
            var toggle = new ToggleSwitch { IsOn = active.Contains(source.Name), OnContent = "An", OffContent = "Aus" };
            _sourceSwitches[source.Name] = toggle;
            _sources.Children.Add(Ui.Setting(source.Value.GetString() ?? source.Name, SourceHints.GetValueOrDefault(source.Name, ""), toggle));
        }
    }

    /// <summary>ComboBox aus einem JSON-Objekt {Schlüssel: Anzeige} füllen; liefert die Schlüssel in Reihenfolge.</summary>
    internal static List<string> Fill(ComboBox box, JsonElement options, string selected)
    {
        box.Items.Clear();
        var keys = new List<string>();
        if (options.ValueKind != JsonValueKind.Object) return keys;
        foreach (var option in options.EnumerateObject())
        {
            keys.Add(option.Name);
            box.Items.Add(option.Value.GetString());
        }
        box.SelectedIndex = Math.Max(0, keys.IndexOf(selected));
        return keys;
    }

    private async Task Save()
    {
        var sources = _sourceSwitches.Where(s => s.Value.IsOn).Select(s => s.Key).ToList();
        if (sources.Count == 0) throw new KernException("Bitte mindestens eine Quelle einschalten.");
        await shell.Kern.PostAsync("settings", new
        {
            search = new Dictionary<string, object?>
            {
                ["terms"] = _terms.Text.Trim(), ["location"] = _location.Text.Trim(),
                ["radius"] = double.IsNaN(_radius.Value) ? 25 : (int)_radius.Value,
                ["offer_type"] = _offerKeys.ElementAtOrDefault(_offer.SelectedIndex) ?? "arbeit",
                ["remote_only"] = _remote.IsOn, ["sources"] = sources,
                ["at_region"] = _regionKeys.ElementAtOrDefault(_region.SelectedIndex) ?? "",
                ["required"] = _required.Text.Trim(), ["excluded"] = _excluded.Text.Trim(),
            },
        });
    }

    private Task SaveAndSearch() => shell.Run(async () =>
    {
        await Save();
        var message = (await shell.Kern.PostAsync("search")).GetString() ?? "Suche fertig.";
        shell.Notify(message, InfoBarSeverity.Success);
        shell.Navigate("jobs");
    }, "Suche läuft …");
}
