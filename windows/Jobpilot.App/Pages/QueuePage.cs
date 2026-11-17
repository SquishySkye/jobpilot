using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Jobpilot.App.Pages;

/// <summary>
/// Freigabe: Karten der von der Automatik vorbereiteten Bewerbungen. „Ja, bewerben“ sendet per E-Mail
/// (nach Rückfrage mit der genauen Mail) oder öffnet bei Portalen die Anzeige und die fertige Mappe.
/// „Nein“ blendet die Stelle aus. Wie unter Linux bleibt der Mensch die letzte Instanz.
/// </summary>
public sealed class QueuePage(IShell shell) : ISeite
{
    private readonly StackPanel _cards = new() { Spacing = 12 };
    private readonly TextBlock _empty = Ui.Hint();
    private UIElement? _view;

    public UIElement View => _view ??= Ui.Page(Ui.Column(12,
        Ui.Title("Zur Freigabe"),
        Ui.Hint("Jede Karte ist eine fertige Bewerbung. Grün: passt · Gelb: fehlt dir noch · Rot: vorher klären."),
        Ui.Row(Ui.Plain("Automatik-Lauf jetzt", () => _ = Cycle(), Symbol.Play)),
        _empty, _cards));

    public async Task RefreshAsync()
    {
        var items = (await shell.Kern.GetAsync("queue")).Items().ToList();
        _cards.Children.Clear();
        _empty.Text = items.Count == 0 ? "Gerade wartet nichts. Die Automatik oder „Stellen“ → „Mit Profil prüfen“ füllt diese Liste." : "";
        foreach (var job in items) _cards.Children.Add(Card(job));
    }

    private UIElement Card(JsonElement job)
    {
        var id = job.Str("id");
        var review = job.Obj("review");
        var head = Ui.Row(Ui.Subtitle(job.Str("title")));
        if (review.Int("score") is int score) head.Children.Add(Ui.Badge($"{score}/100", Ui.ScoreBrush(score)));
        var body = Ui.Column(6, head,
            Ui.Hint($"{job.Str("company")} · {job.Str("location")}" + (job.Str("salary") is { Length: > 0 } pay ? $" · {pay}" : "")),
            Ui.Body(review.Str("summary")));
        foreach (var strength in review.Items("strengths").Take(3)) body.Children.Add(Ui.Body("✅ " + strength.GetString()));
        foreach (var gap in review.Items("gaps").Take(3)) body.Children.Add(Ui.Body("🟡 " + gap.GetString()));
        var address = job.Obj("address");
        body.Children.Add(address.ValueKind == JsonValueKind.Object
            ? Ui.Hint($"Anschrift: {address.Str("street")}, {address.Str("postcode")} {address.Str("city")} (Quelle: {address.Str("source")})")
            : Ui.Hint("🔴 Anschrift der Firma fehlt – unter „Bearbeiten“ eintragen."));
        body.Children.Add(Ui.Hint($"🗎 Format: {job.Str("country")} ({job.Str("norm")})"));
        foreach (var hint in job.Items("hints")) body.Children.Add(Ui.Body("💡 " + hint.GetString()));
        body.Children.Add(Ui.Hint(job.Str("route") == "email" ? $"Weg: E-Mail an {job.Str("route_target")}" : $"Weg: {job.Str("route")} {job.Str("route_target")}"));
        body.Children.Add(Ui.Row(
            Ui.Accent("Ja, bewerben", () => _ = Approve(job), Symbol.Accept),
            Ui.Plain("Nein", () => _ = shell.Run(async () => { await shell.Kern.PostAsync("ignore", new { id }); await RefreshAsync(); }), Symbol.Cancel),
            Ui.Plain("Bearbeiten", () => shell.ShowJob(id, "apply"), Symbol.Edit)));
        return Ui.Card(body);
    }

    private async Task Approve(JsonElement job)
    {
        var id = job.Str("id");
        // Bei E-Mail genau zeigen, was rausgeht (Absender, Empfänger, Betreff, Anhänge als [Name, Bytes])
        if (job.Str("route") == "email")
        {
            JsonElement mail = default;
            await shell.Run(async () => mail = await shell.Kern.PostAsync("mail_preview", new { id }), "Mail wird vorbereitet …");
            if (mail.ValueKind != JsonValueKind.Object) return;
            var attachments = string.Join("\n", mail.Items("attachments").Select(a => "📎 " + (a.ValueKind == JsonValueKind.Array ? a[0].GetString() : a.ToString())));
            var dialog = new ContentDialog
            {
                XamlRoot = shell.XamlRoot, Title = "Diese Bewerbung senden?",
                Content = new ScrollViewer
                {
                    Content = Ui.Body($"Von: {mail.Str("from")}\nAn: {mail.Str("to")}\nBetreff: {mail.Str("subject")}\n\n{mail.Str("body")}\n\n{attachments}"),
                    MaxHeight = 480,
                },
                PrimaryButtonText = "Senden", CloseButtonText = "Abbrechen", DefaultButton = ContentDialogButton.Close,
            };
            if (await dialog.ShowAsync() != ContentDialogResult.Primary) return;
        }
        await shell.Run(async () =>
        {
            var result = await shell.Kern.PostAsync("approve", new { id });
            if (result.Str("route") == "refreshed")
            {
                shell.Notify(result.Str("message"), InfoBarSeverity.Warning);   // neuer Text: erst prüfen
                shell.ShowJob(id, "apply");
                return;
            }
            if (result.Str("route") == "portal")
            {
                if (result.Str("url") is { Length: > 0 } url) JobsPage.Open(url);
                var files = result.Items("files").Select(f => f.GetString() ?? "").ToList();
                if (files.Count > 1) JobsPage.Open(Path.GetDirectoryName(files[1])!);
                var package = new Windows.ApplicationModel.DataTransfer.DataPackage();
                package.SetText(result.Str("text"));                              // Anschreiben für Portal-Textfelder
                Windows.ApplicationModel.DataTransfer.Clipboard.SetContent(package);
            }
            shell.Notify(result.Str("message"), InfoBarSeverity.Success);
            await RefreshAsync();
        }, "Bewerbung geht raus …");
    }

    private Task Cycle() => shell.Run(async () =>
    {
        shell.Notify((await shell.Kern.PostAsync("cycle", new { search = true })).ToString());
        await RefreshAsync();
    }, "Automatik: suchen, prüfen, vorbereiten …");
}
