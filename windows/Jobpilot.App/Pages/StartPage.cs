using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace Jobpilot.App.Pages;

/// <summary>
/// Startseite mit der Assistentin „Lobo“: links Fortschritt (Level, Tagesziel, Serie), rechts der Chat.
/// Antworten und Vorschläge kommen aus assistent.py; Aktionen erscheinen als Knöpfe und laufen erst nach Klick
/// (nur reine Seitenwechsel sofort) – gesendet wird von hier aus nie etwas.
/// </summary>
public sealed class StartPage : ISeite
{
    private static readonly (string Label, string Question)[] Quick =
        [("Tagesplan", "Was steht heute an?"), ("Neue Stellen", "Such neue Stellen"),
         ("Gespräch üben", "Vorstellungsgespräch üben"), ("Nachfassen", "Wo sollte ich nachfassen?")];

    private readonly IShell _shell;
    private readonly StackPanel _chat = new() { Spacing = 10 };
    private readonly ScrollViewer _chatScroll = new();
    private readonly TextBox _input = new() { PlaceholderText = "Frag Lobo etwas … (Enter)" };
    private readonly TextBlock _level = Ui.Subtitle("");
    private readonly ProgressBar _xp = new() { Maximum = 1, Height = 6, Margin = new Thickness(0, 6, 0, 2) };
    private readonly TextBlock _xpText = Ui.Hint();
    private readonly TextBlock _today = Ui.Subtitle("");
    private readonly TextBlock _streak = Ui.Hint();
    private readonly TextBlock _stats = Ui.Hint();
    private readonly StackPanel _badges = new() { Spacing = 4 };
    private bool _greeted;
    private bool _thinking;

    public UIElement View { get; }

    public StartPage(IShell shell)
    {
        _shell = shell;
        _input.KeyDown += (sender, e) =>
        {
            if (e.Key == Windows.System.VirtualKey.Enter) { e.Handled = true; _ = Ask(_input.Text); }
        };
        _chatScroll.Content = _chat;
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(_input, "Frage an Lobo");

        // Linke Spalte: Fortschritt wie bei Duolingo
        var progress = Ui.Column(4,
            Ui.Hint("FORTSCHRITT"), _level, _xp, _xpText,
            new Border { Height = 12 },
            Ui.Hint("HEUTE"), _today, _streak,
            new Border { Height = 12 },
            _stats,
            new Border { Height = 12 },
            Ui.Hint("ABZEICHEN"), _badges);
        var left = Ui.Card(progress);
        left.Width = 300;
        left.VerticalAlignment = VerticalAlignment.Top;

        // Rechte Spalte: Chat
        var quick = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6 };
        foreach (var (label, question) in Quick)
        {
            var chip = new Button { Content = label, CornerRadius = new CornerRadius(14) };
            chip.Click += (_, _) => _ = Ask(question);
            quick.Children.Add(chip);
        }
        var send = new Button { Content = new SymbolIcon(Symbol.Send), Style = Ui.Resource<Style>("AccentButtonStyle") };
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(send, "Fragen");
        send.Click += (_, _) => _ = Ask(_input.Text);
        var inputRow = new Grid { ColumnSpacing = 8 };
        inputRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        inputRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        Grid.SetColumn(send, 1);
        inputRow.Children.Add(_input);
        inputRow.Children.Add(send);

        var chatGrid = new Grid { RowSpacing = 10 };
        chatGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        chatGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        chatGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        chatGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        chatGrid.Children.Add(Ui.Column(2, Ui.Title("Lobo – deine Assistentin"),
            Ui.Hint("Frag nach dem Tagesplan, lass suchen, üb ein Vorstellungsgespräch. Senden tust immer du.")));
        Grid.SetRow(_chatScroll, 1);
        chatGrid.Children.Add(_chatScroll);
        var quickScroll = new ScrollViewer { Content = quick, HorizontalScrollBarVisibility = ScrollBarVisibility.Auto, VerticalScrollBarVisibility = ScrollBarVisibility.Disabled };
        Grid.SetRow(quickScroll, 2);
        chatGrid.Children.Add(quickScroll);
        Grid.SetRow(inputRow, 3);
        chatGrid.Children.Add(inputRow);

        var layout = new Grid { ColumnSpacing = 24, Padding = new Thickness(32, 24, 32, 24) };
        layout.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        layout.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        layout.Children.Add(left);
        Grid.SetColumn(chatGrid, 1);
        layout.Children.Add(chatGrid);
        View = layout;
    }

    public async Task RefreshAsync()
    {
        var status = await _shell.Kern.GetAsync("status");
        var p = status.Obj("progress");
        _level.Text = $"Level {p.Int("level")} · {p.Str("rank")}";
        var needed = Math.Max(1, p.Int("level_needed") ?? 1);
        _xp.Value = Math.Min(1, (p.Int("level_xp") ?? 0) / (double)needed);
        _xpText.Text = $"{p.Int("level_xp")} / {needed} XP bis zum nächsten Level";
        _today.Text = $"{p.Int("today")} von {p.Int("goal")} Bewerbungen";
        _streak.Text = $"🔥 Serie: {p.Int("streak")} Werktage" + (p.Bool("streak_at_risk") ? " – heute noch eine, sonst reißt sie!" : "");
        _stats.Text = $"{p.Int("total")} Bewerbungen insgesamt · Antwortquote {p.Int("answer_rate")} %";
        _badges.Children.Clear();
        foreach (var badge in status.Items("badges").Where(b => b.Bool("done")))
            _badges.Children.Add(Ui.Hint("🏅 " + badge.Str("title") + " – " + badge.Str("text")));
        if (_badges.Children.Count == 0) _badges.Children.Add(Ui.Hint("Noch keine – die erste Bewerbung bringt das erste."));

        if (!_greeted)
        {
            _greeted = true;
            ShowAnswer(await _shell.Kern.GetAsync("plan"));   // Tagesplan sofort (ohne KI)
        }
    }

    private async Task Ask(string text)
    {
        text = text.Trim();
        if (text.Length == 0 || _thinking) return;
        _input.Text = "";
        AddBubble(text, mine: true);
        await Answer(() => _shell.Kern.PostAsync("ask", new { text }));
    }

    /// <summary>Antwort holen (KI kann ein paar Sekunden brauchen) und mit „…“ als Platzhalter anzeigen.</summary>
    private async Task Answer(Func<Task<JsonElement>> request)
    {
        _thinking = true;
        var waiting = AddBubble("…", mine: false);
        try
        {
            ShowAnswer(await request());
        }
        catch (KernException e)
        {
            AddBubble("Ups: " + e.Message, mine: false);
        }
        finally
        {
            _chat.Children.Remove(waiting);
            _thinking = false;
        }
    }

    private void ShowAnswer(JsonElement answer)
    {
        var text = answer.Str("text");
        AddBubble(text, mine: false);
        var actions = answer.Items("aktionen").ToList();
        if (actions.Count > 0)
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6, Margin = new Thickness(8, 0, 0, 0) };
            foreach (var action in actions)
            {
                var button = new Button { Content = action.Str("titel") };
                var copy = action;
                button.Click += (_, _) => _ = RunAction(copy);
                row.Children.Add(button);
            }
            _chat.Children.Add(row);
            if (actions[0].Bool("sofort")) _ = RunAction(actions[0]);
        }
        // Entwürfe (Nachfass-Mail) zum Kopieren anbieten: Text steht nach der ersten Leerzeile
        if (text.Contains("Entwurf") && text.Contains("\n\n"))
        {
            var draft = text[(text.IndexOf("\n\n", StringComparison.Ordinal) + 2)..];
            var copy = Ui.Plain("Entwurf kopieren", () =>
            {
                var package = new Windows.ApplicationModel.DataTransfer.DataPackage();
                package.SetText(draft);
                Windows.ApplicationModel.DataTransfer.Clipboard.SetContent(package);
                _shell.Notify("Entwurf in der Zwischenablage.");
            }, Symbol.Copy);
            copy.Margin = new Thickness(8, 0, 0, 0);
            _chat.Children.Add(copy);
        }
    }

    private Border AddBubble(string text, bool mine)
    {
        var bubble = new Border
        {
            Child = new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap, IsTextSelectionEnabled = true,
                Foreground = mine ? Ui.Resource<Brush>("TextOnAccentFillColorPrimaryBrush") : Ui.Resource<Brush>("TextFillColorPrimaryBrush") },
            Background = mine ? Ui.Resource<Brush>("AccentFillColorDefaultBrush") : Ui.Resource<Brush>("CardBackgroundFillColorDefaultBrush"),
            BorderBrush = Ui.Resource<Brush>("CardStrokeColorDefaultBrush"),
            BorderThickness = new Thickness(mine ? 0 : 1),
            CornerRadius = new CornerRadius(12),
            Padding = new Thickness(12, 8, 12, 8),
            MaxWidth = 620,
            HorizontalAlignment = mine ? HorizontalAlignment.Right : HorizontalAlignment.Left,
        };
        _chat.Children.Add(bubble);
        _chatScroll.UpdateLayout();
        _chatScroll.ChangeView(null, _chatScroll.ScrollableHeight, null);
        return bubble;
    }

    /// <summary>Vorschlag der Assistentin ausführen (gleiche Typen wie assistent.Aktion).</summary>
    private async Task RunAction(JsonElement action)
    {
        var target = action.Str("ziel");
        switch (action.Str("typ"))
        {
            case "page": _shell.Navigate(target); break;
            case "show_job": _shell.ShowJob(target); break;
            case "search":
                await _shell.Run(async () => _shell.Notify((await _shell.Kern.PostAsync("search")).GetString() ?? "Suche fertig."), "Suche läuft …");
                break;
            case "review":
                await _shell.Run(async () => { await _shell.Kern.PostAsync("review", new { id = target }); _shell.ShowJob(target, "review"); }, "KI prüft …");
                break;
            case "prepare":
                await _shell.Run(async () => { await _shell.Kern.PostAsync("prepare", new { id = target }); _shell.ShowJob(target, "apply"); }, "Anschreiben entsteht …");
                break;
            case "check_mail":
                await _shell.Run(async () => { await _shell.Kern.PostAsync("check_mail"); _shell.Notify("Postfach geprüft."); }, "Postfach …");
                break;
            case "interview": await Answer(() => _shell.Kern.PostAsync("interview", new { id = target })); break;
            case "follow_up": await Answer(() => _shell.Kern.PostAsync("follow_up", new { id = target })); break;
            case "followed":
                await _shell.Run(async () => { await _shell.Kern.PostAsync("followed", new { id = target }); _shell.Notify("Vermerkt: nachgefasst."); });
                break;
        }
    }
}
