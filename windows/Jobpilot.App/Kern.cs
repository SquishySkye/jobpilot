using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace Jobpilot.App;

/// <summary>Fehlermeldung des Kerns, so formuliert, dass sie direkt angezeigt werden kann.</summary>
public sealed class KernException(string message) : Exception(message);

/// <summary>
/// Startet den Python-Kern (kern\jobpilot-kern.exe, gebaut mit PyInstaller aus jobpilot/api.py) und spricht
/// mit ihm über HTTP auf 127.0.0.1. Ein zufälliger Schlüssel je Start schützt vor fremden Aufrufen.
/// Der Kern beendet sich selbst, sobald seine Eingabe (stdin) schließt – also auch, wenn die App abstürzt.
/// </summary>
public sealed class Kern : IDisposable
{
    /// <summary>Datenordner: %LOCALAPPDATA%\Jobpilot (JOBPILOT_HOME überschreibt, z. B. für den Starttest).</summary>
    public static string DataFolder =>
        Environment.GetEnvironmentVariable("JOBPILOT_HOME") is { Length: > 0 } home
            ? home
            : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Jobpilot");

    private readonly string _token = Convert.ToHexString(RandomNumberGenerator.GetBytes(24));
    private Process? _process;
    private HttpClient? _http;

    public static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = null };

    /// <summary>Kern starten und auf seine Startzeile ({"port": …}) warten.</summary>
    public async Task StartAsync()
    {
        var start = KernCommand();
        start.ArgumentList.Add("--token");
        start.ArgumentList.Add(_token);
        start.ArgumentList.Add("--daten");
        start.ArgumentList.Add(DataFolder);
        start.RedirectStandardInput = true;
        start.RedirectStandardOutput = true;
        start.RedirectStandardError = true;
        start.UseShellExecute = false;
        start.CreateNoWindow = true;           // kein Konsolenfenster neben der App
        start.StandardOutputEncoding = Encoding.UTF8;
        start.Environment["PYTHONIOENCODING"] = "utf-8";
        start.Environment["PYTHONUTF8"] = "1";

        _process = Process.Start(start) ?? throw new KernException("Der Jobpilot-Kern ließ sich nicht starten.");
        // Fehlerausgabe des Kerns ins Protokoll, damit Startprobleme nachvollziehbar sind
        _process.ErrorDataReceived += (_, e) => { if (e.Data is { Length: > 0 }) CrashLog.Write("Kern: " + e.Data); };
        _process.BeginErrorReadLine();

        var lineTask = _process.StandardOutput.ReadLineAsync();
        if (await Task.WhenAny(lineTask, Task.Delay(TimeSpan.FromSeconds(60))) != lineTask || lineTask.Result is null)
            throw new KernException("Der Jobpilot-Kern hat nicht geantwortet. Details: " + CrashLog.LogPath);
        using var announce = JsonDocument.Parse(lineTask.Result);
        var port = announce.RootElement.GetProperty("port").GetInt32();
        // KI-Schritte (Ollama) und Suchläufe dauern mitunter Minuten
        _http = new HttpClient { BaseAddress = new Uri($"http://127.0.0.1:{port}/api/"), Timeout = TimeSpan.FromMinutes(10) };
        _http.DefaultRequestHeaders.Add("X-Jobpilot-Token", _token);
    }

    /// <summary>
    /// Fertige App: kern\jobpilot-kern.exe. Zum Entwickeln: JOBPILOT_PYTHON=python.exe und JOBPILOT_SRC=Quellordner,
    /// dann läuft "python -m jobpilot.api" direkt aus den Quellen.
    /// </summary>
    private static ProcessStartInfo KernCommand()
    {
        var bundled = Path.Combine(AppContext.BaseDirectory, "kern", "jobpilot-kern.exe");
        if (File.Exists(bundled)) return new ProcessStartInfo(bundled);
        var python = Environment.GetEnvironmentVariable("JOBPILOT_PYTHON") ?? "python";
        var info = new ProcessStartInfo(python) { WorkingDirectory = Environment.GetEnvironmentVariable("JOBPILOT_SRC") ?? "" };
        info.ArgumentList.Add("-m");
        info.ArgumentList.Add("jobpilot.api");
        return info;
    }

    public Task<JsonElement> GetAsync(string path) => SendAsync(() => _http!.GetAsync(path));

    /// <summary>
    /// JSON senden. Bewusst als fertiger Text (StringContent, mit Content-Length): PostAsJsonAsync sendet in
    /// Teilstücken ohne Längenangabe, das kam beim Kern früher leer an – Speichern ging verloren.
    /// </summary>
    public Task<JsonElement> PostAsync(string path, object? body = null) =>
        SendAsync(() => _http!.PostAsync(path, new StringContent(JsonSerializer.Serialize(body ?? new { }, Json), Encoding.UTF8, "application/json")));

    private async Task<JsonElement> SendAsync(Func<Task<HttpResponseMessage>> request)
    {
        if (_http is null) throw new KernException("Der Jobpilot-Kern läuft noch nicht.");
        HttpResponseMessage response;
        try
        {
            response = await request();
        }
        catch (HttpRequestException)
        {
            throw new KernException("Keine Verbindung zum Jobpilot-Kern. Bitte Jobpilot neu starten.");
        }
        using (response)
        {
            var document = await JsonDocument.ParseAsync(await response.Content.ReadAsStreamAsync());
            var root = document.RootElement.Clone();
            if (!root.GetProperty("ok").GetBoolean())
                throw new KernException(root.GetProperty("error").GetString() ?? "Unbekannter Fehler.");
            return root.GetProperty("result");
        }
    }

    public void Dispose()
    {
        _http?.Dispose();
        try
        {
            if (_process is { HasExited: false })
            {
                _process.StandardInput.Close();          // Kern beendet sich dann selbst
                if (!_process.WaitForExit(3000)) _process.Kill(true);
            }
        }
        catch (Exception e) when (e is InvalidOperationException or System.ComponentModel.Win32Exception)
        {
        }
    }
}

/// <summary>Bequemer Zugriff auf JSON-Antworten des Kerns (fehlende Felder ergeben leere Werte statt Fehlern).</summary>
public static class JsonExtensions
{
    public static string Str(this JsonElement element, string name) =>
        element.ValueKind == JsonValueKind.Object && element.TryGetProperty(name, out var value)
            ? value.ValueKind switch
            {
                JsonValueKind.String => value.GetString() ?? "",
                JsonValueKind.Null or JsonValueKind.Undefined => "",
                _ => value.ToString(),
            }
            : "";

    public static int? Int(this JsonElement element, string name) =>
        element.ValueKind == JsonValueKind.Object && element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.Number
            ? (int)value.GetDouble()
            : null;

    public static bool Bool(this JsonElement element, string name) =>
        element.ValueKind == JsonValueKind.Object && element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.True;

    public static IEnumerable<JsonElement> Items(this JsonElement element, string? name = null)
    {
        var list = name is null ? element : element.ValueKind == JsonValueKind.Object && element.TryGetProperty(name, out var value) ? value : default;
        return list.ValueKind == JsonValueKind.Array ? list.EnumerateArray() : [];
    }

    public static JsonElement Obj(this JsonElement element, string name) =>
        element.ValueKind == JsonValueKind.Object && element.TryGetProperty(name, out var value) ? value : default;
}
