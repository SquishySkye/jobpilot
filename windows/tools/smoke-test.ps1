# Startet die fertige App auf dem Windows-Bauserver einmal je Seite und prüft, ob Fenster und Kern laufen.
# Macht je ein Bildschirmfoto. JOBPILOT_HOME hält alles vom Nutzerordner fern (leere Testdaten).
param([string]$AppDir = "publish", [string]$OutDir = "smoke")

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force $OutDir | Out-Null
$env:JOBPILOT_HOME = (Resolve-Path $OutDir).Path
Add-Type -AssemblyName System.Windows.Forms, System.Drawing

function Save-Screen([string]$path) {
    $bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bitmap = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height
    $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
    $graphics.CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
    $bitmap.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
}

$failed = $false
foreach ($page in "start", "jobs", "queue", "applications", "search", "profile", "documents", "settings") {
    $env:JOBPILOT_START_PAGE = $page
    $app = Start-Process -FilePath (Join-Path $AppDir "Jobpilot.exe") -PassThru
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline -and -not $app.HasExited -and $app.MainWindowHandle -eq 0) {
        Start-Sleep -Milliseconds 500
        $app.Refresh()
    }
    $opened = -not $app.HasExited -and $app.MainWindowHandle -ne 0
    # Zeit für den Start des Python-Kerns und die ersten Daten; danach muss die App noch laufen
    if ($opened) { Start-Sleep -Seconds 12 }
    $alive = -not $app.HasExited
    Save-Screen (Join-Path $OutDir "$page.png")
    Write-Host "$page`: Fenster offen: $opened, läuft noch: $alive"
    if ($alive) { Stop-Process -Id $app.Id -Force }
    Get-Process jobpilot-kern -ErrorAction SilentlyContinue | Stop-Process -Force
    if (-not ($opened -and $alive)) { $failed = $true }
    Start-Sleep -Seconds 1
}

# Der Kern muss ohne Fehler angelaufen sein (Protokoll enthält sonst "Kern:"-Zeilen mit Traceback)
$log = Join-Path $OutDir "protokoll.txt"
if (Test-Path $log) {
    Get-Content $log | Write-Host
    if (Select-String -Path $log -Pattern "Traceback|Exception" -Quiet) { $failed = $true }
}
if ($failed) { throw "Starttest fehlgeschlagen" }
