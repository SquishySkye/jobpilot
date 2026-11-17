using Microsoft.UI.Text;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;

namespace Jobpilot.App;

/// <summary>Gemeinsame Bausteine, damit alle Seiten wie die Windows-11-Einstellungen aussehen (Fluent/WinUI 3).</summary>
internal static class Ui
{
    public static T Resource<T>(string key) => (T)Application.Current.Resources[key];

    /// <summary>Karte mit dem Standard-Kartenhintergrund und abgerundeten Ecken.</summary>
    public static Border Card(UIElement content, double padding = 16) => new()
    {
        Child = content,
        Padding = new Thickness(padding),
        CornerRadius = Resource<CornerRadius>("OverlayCornerRadius"),
        BorderThickness = new Thickness(1),
        Background = Resource<Brush>("CardBackgroundFillColorDefaultBrush"),
        BorderBrush = Resource<Brush>("CardStrokeColorDefaultBrush"),
    };

    public static TextBlock Title(string text) => new() { Text = text, Style = Resource<Style>("TitleTextBlockStyle"), Margin = new Thickness(0, 0, 0, 8) };

    public static TextBlock Subtitle(string text) => new() { Text = text, Style = Resource<Style>("SubtitleTextBlockStyle") };

    public static TextBlock Heading(string text) => new() { Text = text, Style = Resource<Style>("BodyStrongTextBlockStyle"), TextWrapping = TextWrapping.Wrap };

    public static TextBlock Body(string text = "") => new() { Text = text, TextWrapping = TextWrapping.Wrap, IsTextSelectionEnabled = true };

    public static TextBlock Hint(string text = "") => new()
    {
        Text = text,
        TextWrapping = TextWrapping.Wrap,
        Style = Resource<Style>("CaptionTextBlockStyle"),
        Foreground = Resource<Brush>("TextFillColorSecondaryBrush"),
    };

    public static Button Plain(string text, Action action, Symbol? icon = null)
    {
        var button = new Button { Content = icon is null ? text : IconText(icon.Value, text) };
        // Fester Name für Bildschirmleser und den Oberflächentest (mit Symbol hätte der Knopf sonst keinen)
        AutomationProperties.SetName(button, text);
        button.Click += (_, _) => action();
        return button;
    }

    public static Button Accent(string text, Action action, Symbol? icon = null)
    {
        var button = Plain(text, action, icon);
        button.Style = Resource<Style>("AccentButtonStyle");
        return button;
    }

    public static StackPanel IconText(Symbol icon, string text)
    {
        var panel = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        panel.Children.Add(new SymbolIcon(icon));
        panel.Children.Add(new TextBlock { Text = text });
        return panel;
    }

    public static StackPanel Row(params UIElement[] children)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        foreach (var child in children) row.Children.Add(child);
        return row;
    }

    public static StackPanel Column(double spacing, params UIElement[] children)
    {
        var column = new StackPanel { Spacing = spacing };
        foreach (var child in children) column.Children.Add(child);
        return column;
    }

    /// <summary>Zeile mit Beschriftung links und Bedienelement rechts – wie in den Windows-Einstellungen.</summary>
    public static Border Setting(string title, string hint, FrameworkElement control)
    {
        var grid = new Grid { ColumnSpacing = 16 };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        var text = Column(2, Heading(title));
        if (hint.Length > 0) text.Children.Add(Hint(hint));
        text.VerticalAlignment = VerticalAlignment.Center;
        control.VerticalAlignment = VerticalAlignment.Center;
        Grid.SetColumn(control, 1);
        grid.Children.Add(text);
        grid.Children.Add(control);
        return Card(grid, 12);
    }

    /// <summary>Scrollbare Seite mit Rand und begrenzter Breite (lesbar auf großen Monitoren).</summary>
    public static ScrollViewer Page(UIElement content, double maxWidth = 980) => new()
    {
        Content = new Border { Child = content, Padding = new Thickness(32, 24, 32, 32), MaxWidth = maxWidth, HorizontalAlignment = HorizontalAlignment.Stretch },
    };

    /// <summary>Kleines farbiges Kästchen (Passung, Status).</summary>
    public static Border Badge(string text, string brushKey) => new()
    {
        Child = new TextBlock { Text = text, FontWeight = FontWeights.SemiBold, FontSize = 12, Foreground = Resource<Brush>("TextOnAccentFillColorPrimaryBrush") },
        Background = Resource<Brush>(brushKey),
        CornerRadius = new CornerRadius(4),
        Padding = new Thickness(6, 1, 6, 2),
        VerticalAlignment = VerticalAlignment.Center,
    };

    /// <summary>Farbe der Passung wie unter Linux: grün ab 75, gelb ab 50, sonst rot.</summary>
    public static string ScoreBrush(int score) => score >= 75 ? "SystemFillColorSuccessBrush" : score >= 50 ? "SystemFillColorCautionBrush" : "SystemFillColorCriticalBrush";

    public static TextBox Field(string header, string placeholder = "", bool multiline = false, double height = 0)
    {
        var box = new TextBox { Header = header, PlaceholderText = placeholder };
        AutomationProperties.SetName(box, header);       // Bildschirmleser und Oberflächentest finden es so
        if (multiline)
        {
            box.AcceptsReturn = true;
            box.TextWrapping = TextWrapping.Wrap;
            box.Height = height > 0 ? height : 180;
            ScrollViewer.SetVerticalScrollBarVisibility(box, ScrollBarVisibility.Auto);
        }
        return box;
    }
}
