using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Windows.Security.Credentials;

namespace Jobpilot.App.Pages;

/// <summary>
/// Einstellungen: KI-Modell (Ollama), Automatik und Versandmodus, Tagesziel/-limit, E-Mail-Konto.
/// Das Mail-Passwort liegt in der Windows-Anmeldeinformationsverwaltung (PasswordVault), nie in den Daten des Kerns;
/// beim Start bekommt der Kern es nur in den Arbeitsspeicher.
/// </summary>
public sealed class SettingsPage(IShell shell) : ISeite
{
    private const string VaultResource = "Jobpilot E-Mail";

    private readonly TextBox _model = Ui.Field("Ollama-Modell", "gemma3:4b");
    private readonly NumberBox _minScore = Number("Mindestpassung für Bewerbungen (0–100)", 0, 100);
    private readonly NumberBox _limit = Number("Höchstens Bewerbungen pro Tag", 1, 50);
    private readonly NumberBox _goal = Number("Tagesziel", 1, 50);
    private readonly ComboBox _sendMode = new() { Header = "Versandmodus", MinWidth = 320 };
    private readonly ComboBox _draftStyle = new() { Header = "Anschreiben der Automatik", MinWidth = 320 };
    private readonly TextBox _smtpHost = Ui.Field("SMTP-Server", "smtp.web.de");
    private readonly NumberBox _smtpPort = Number("SMTP-Port (SSL meist 465, STARTTLS 587)", 1, 65535);
    private readonly ComboBox _security = new() { Header = "Verschlüsselung", MinWidth = 200 };
    private readonly TextBox _smtpUser = Ui.Field("Benutzername (meist die E-Mail-Adresse)");
    private readonly PasswordBox _password = new() { Header = "Passwort / App-Passwort", PlaceholderText = "wird sicher in Windows gespeichert" };
    private readonly TextBox _imapHost = Ui.Field("IMAP-Server (Antworten lesen)", "imap.web.de");
    private readonly NumberBox _imapPort = Number("IMAP-Port", 1, 65535);
    private readonly ToggleSwitch _mailCheck = new() { Header = "Postfach regelmäßig nach Antworten durchsuchen", OnContent = "An", OffContent = "Aus" };
    private readonly TextBlock _passwordState = Ui.Hint();
    private UIElement? _view;

    private static readonly (string Key, string Label)[] SendModes =
        [("approval", "Freigabe – ich gebe jede Bewerbung frei (empfohlen)"), ("automatic", "Vollautomatisch – nur wenn alles eindeutig passt")];
    private static readonly (string Key, string Label)[] DraftStyles =
        [("template", "Aus meiner Vorlage"), ("ai", "Mit KI angepasst")];

    private static NumberBox Number(string header, double min, double max) =>
        new() { Header = header, Minimum = min, Maximum = max, SpinButtonPlacementMode = NumberBoxSpinButtonPlacementMode.Inline, MinWidth = 260 };

    public UIElement View => _view ??= Ui.Page(Ui.Column(12,
        Ui.Title("Einstellungen"),
        Ui.Card(Ui.Column(10, Ui.Heading("KI (läuft lokal über Ollama)"), _model,
            Ui.Hint("Ollama für Windows: ollama.com – danach z. B. „ollama pull gemma3:4b“ in der Eingabeaufforderung."))),
        Ui.Card(Ui.Column(10, Ui.Heading("Automatik"), _sendMode, _draftStyle, _minScore, _limit, _goal)),
        Ui.Card(Ui.Column(10, Ui.Heading("E-Mail-Konto"), _smtpHost, _smtpPort, _security, _smtpUser, _password, _passwordState,
            _imapHost, _imapPort, _mailCheck)),
        Ui.Row(Ui.Accent("Speichern", () => _ = Save(), Symbol.Save)),
        Ui.Hint($"Daten und Protokoll: {Kern.DataFolder}")));

    public async Task RefreshAsync()
    {
        _ = View;
        var all = await shell.Kern.GetAsync("settings");
        var s = all.Obj("settings");
        _model.Text = s.Str("model");
        _minScore.Value = s.Int("min_score") ?? 75;
        _limit.Value = s.Int("daily_limit") ?? 3;
        _goal.Value = s.Int("daily_goal") ?? 3;
        Select(_sendMode, SendModes, s.Str("send_mode"));
        Select(_draftStyle, DraftStyles, s.Str("draft_style"));
        _smtpHost.Text = s.Str("smtp_host");
        _smtpPort.Value = s.Int("smtp_port") ?? 465;
        _security.Items.Clear();
        _security.Items.Add("SSL");
        _security.Items.Add("STARTTLS");
        _security.SelectedIndex = s.Str("smtp_security") == "STARTTLS" ? 1 : 0;
        _smtpUser.Text = s.Str("smtp_user");
        _imapHost.Text = s.Str("imap_host");
        _imapPort.Value = s.Int("imap_port") ?? 993;
        _mailCheck.IsOn = s.Bool("mail_check");
        var status = await shell.Kern.GetAsync("status");
        _passwordState.Text = status.Bool("has_password") ? "Passwort ist hinterlegt." : "Noch kein Passwort hinterlegt – ohne geht kein Versand.";
    }

    private static void Select(ComboBox box, (string Key, string Label)[] options, string key)
    {
        box.Items.Clear();
        foreach (var (_, label) in options) box.Items.Add(label);
        box.SelectedIndex = Math.Max(0, Array.FindIndex(options, o => o.Key == key));
    }

    private static int Value(NumberBox box, int fallback) => double.IsNaN(box.Value) ? fallback : (int)box.Value;

    private Task Save() => shell.Run(async () =>
    {
        await shell.Kern.PostAsync("settings", new
        {
            settings = new Dictionary<string, object?>
            {
                ["model"] = _model.Text.Trim(), ["min_score"] = Value(_minScore, 75), ["daily_limit"] = Value(_limit, 3),
                ["daily_goal"] = Math.Min(Value(_goal, 3), Value(_limit, 3)),
                ["send_mode"] = SendModes[Math.Max(0, _sendMode.SelectedIndex)].Key,
                ["draft_style"] = DraftStyles[Math.Max(0, _draftStyle.SelectedIndex)].Key,
                ["smtp_host"] = _smtpHost.Text.Trim(), ["smtp_port"] = Value(_smtpPort, 465),
                ["smtp_security"] = _security.SelectedIndex == 1 ? "STARTTLS" : "SSL", ["smtp_user"] = _smtpUser.Text.Trim(),
                ["imap_host"] = _imapHost.Text.Trim(), ["imap_port"] = Value(_imapPort, 993), ["mail_check"] = _mailCheck.IsOn,
            },
        });
        if (_password.Password.Length > 0)
        {
            StorePassword(_smtpUser.Text.Trim(), _password.Password);
            await shell.Kern.PostAsync("password", new { password = _password.Password });
            _password.Password = "";
        }
        await RefreshAsync();
        shell.Notify("Einstellungen gespeichert.", InfoBarSeverity.Success);
    });

    private static void StorePassword(string user, string password)
    {
        var vault = new PasswordVault();
        try
        {
            foreach (var old in vault.FindAllByResource(VaultResource)) vault.Remove(old);   // nur ein Konto
        }
        catch (Exception)
        {
            // FindAllByResource wirft, wenn es noch nichts gibt
        }
        vault.Add(new PasswordCredential(VaultResource, user.Length > 0 ? user : "jobpilot", password));
    }

    /// <summary>Beim Start: gespeichertes Passwort an den Kern geben (nur in dessen Arbeitsspeicher).</summary>
    public static async Task RestorePasswordAsync(Kern kern)
    {
        string? password = null;
        try
        {
            var credential = new PasswordVault().FindAllByResource(VaultResource).FirstOrDefault();
            if (credential is not null)
            {
                credential.RetrievePassword();
                password = credential.Password;
            }
        }
        catch (Exception)
        {
            // noch kein Passwort gespeichert
        }
        if (password is { Length: > 0 }) await kern.PostAsync("password", new { password });
    }
}
