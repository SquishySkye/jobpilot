using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Jobpilot.App.Pages;

/// <summary>Bewerbungen: alles Abgeschickte mit Stand (Offen, Einladung, Absage …) und den Antworten aus dem Postfach.</summary>
public sealed class ApplicationsPage(IShell shell) : ISeite
{
    private readonly StackPanel _list = new() { Spacing = 10 };
    private UIElement? _view;

    public UIElement View => _view ??= Ui.Page(Ui.Column(12,
        Ui.Title("Bewerbungen"),
        Ui.Hint("Antworten im Postfach ordnet Jobpilot automatisch zu (nur lesend – es wird nichts gelöscht oder verschoben)."),
        Ui.Row(Ui.Plain("Postfach prüfen", () => _ = shell.Run(async () =>
        {
            await shell.Kern.PostAsync("check_mail");
            await RefreshAsync();
            shell.Notify("Postfach geprüft.");
        }, "Postfach …"), Symbol.Mail)),
        _list));

    public async Task RefreshAsync()
    {
        var items = (await shell.Kern.GetAsync("applications")).Items().ToList();
        _list.Children.Clear();
        if (items.Count == 0) _list.Children.Add(Ui.Hint("Noch keine Bewerbung abgeschickt."));
        foreach (var job in items) _list.Children.Add(Entry(job));
    }

    private UIElement Entry(JsonElement job)
    {
        var column = Ui.Column(4, Ui.Heading($"{job.Str("title")} – {job.Str("company")}"),
            Ui.Hint($"{job.Str("status")} · Stand: {(job.Str("outcome") is { Length: > 0 } o ? o : "Offen")}"));
        foreach (var reply in job.Items("replies").Where(r => r.Str("direction") == "in"))
        {
            var text = reply.Str("text");
            column.Children.Add(Ui.Card(Ui.Column(2,
                Ui.Hint($"📬 {reply.Str("date")} · {reply.Str("kind")} · {reply.Str("from_addr")}"),
                Ui.Heading(reply.Str("subject")),
                Ui.Body(text.Length > 600 ? text[..600] + " …" : text)), 10));
        }
        var id = job.Str("id");
        column.Children.Add(Ui.Row(Ui.Plain("Öffnen", () => shell.ShowJob(id), Symbol.OpenFile)));
        return Ui.Card(column);
    }
}
