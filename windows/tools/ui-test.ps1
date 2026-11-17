# Oberflächentest der Windows-App: bedient Jobpilot wie ein Mensch (Windows UI Automation) und prüft,
# ob Eingaben ankommen und nach einem Neustart noch da sind. Läuft auf dem GitHub-Windows-Rechner mit
# leeren Testdaten (JOBPILOT_HOME), nie mit echten Daten. Ergebnis: Tabelle + Bildschirmfotos in $OutDir.
#
# Abläufe:
#   1 Suche: Begriffe + Ort eintragen, „Nur speichern“, App neu starten -> Felder müssen gefüllt sein
#   2 Profil: Name + Wohnort speichern, Neustart -> noch da
#   3 Einstellungen: KI-Modell + SMTP-Server speichern, Neustart -> noch da
#   4 Assistentin: Frage tippen, „Fragen“ -> Antwort erscheint im Chat
#   5 Echte Suche: „Speichern und suchen“ -> Stellenliste hat Einträge, erste Stelle öffnen
#   6 Österreich: Wohnort mit 4-stelliger PLZ -> Österreich-Quelle wird eingeschaltet
param([string]$AppDir = "publish", [string]$OutDir = "uitest")

$ErrorActionPreference = "Stop"
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, System.Windows.Forms, System.Drawing
$AE = [System.Windows.Automation.AutomationElement]
$Scope = [System.Windows.Automation.TreeScope]
New-Item -ItemType Directory -Force $OutDir | Out-Null
$data = Join-Path (Resolve-Path $OutDir).Path "daten"
New-Item -ItemType Directory -Force $data | Out-Null
$env:JOBPILOT_HOME = $data
$results = [System.Collections.Generic.List[object]]::new()

function Save-Screen([string]$name) {
    $bounds = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bitmap = New-Object System.Drawing.Bitmap $bounds.Width, $bounds.Height
    [System.Drawing.Graphics]::FromImage($bitmap).CopyFromScreen($bounds.Location, [System.Drawing.Point]::Empty, $bounds.Size)
    $bitmap.Save((Join-Path $OutDir "$name.png"), [System.Drawing.Imaging.ImageFormat]::Png)
}

# App auf einer Seite starten und warten, bis Fenster und Kern bereit sind
function Start-Jobpilot([string]$page) {
    $env:JOBPILOT_START_PAGE = $page
    $process = Start-Process -FilePath (Join-Path $AppDir "Jobpilot.exe") -PassThru
    for ($i = 0; $i -lt 120 -and $process.MainWindowHandle -eq 0 -and -not $process.HasExited; $i++) {
        Start-Sleep -Milliseconds 500
        $process.Refresh()
    }
    if ($process.MainWindowHandle -eq 0) { throw "Fenster ging nicht auf" }
    Start-Sleep -Seconds 10                          # Python-Kern starten, Seite laden
    return @{ Process = $process; Root = $AE::FromHandle($process.MainWindowHandle) }
}

function Stop-Jobpilot($app) {
    if (-not $app.Process.HasExited) { Stop-Process -Id $app.Process.Id -Force }
    Start-Sleep -Seconds 2
    Get-Process jobpilot-kern -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep -Seconds 1
}

# Element über seinen Namen finden (wartet bis zu $seconds Sekunden)
function Find-Named($app, [string]$name, [int]$seconds = 20) {
    $condition = New-Object System.Windows.Automation.PropertyCondition($AE::NameProperty, $name)
    for ($i = 0; $i -lt $seconds * 2; $i++) {
        $element = $app.Root.FindFirst($Scope::Descendants, $condition)
        if ($element) { return $element }
        Start-Sleep -Milliseconds 500
    }
    throw "Nicht gefunden: $name"
}

function Set-Text($app, [string]$name, [string]$text) {
    $field = Find-Named $app $name
    $field.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($text)
}

function Get-Text($app, [string]$name) {
    (Find-Named $app $name).GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value
}

function Click($app, [string]$name) {
    (Find-Named $app $name).GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
}

# Alle sichtbaren Texte des Fensters (für Chat-Antworten und Meldungen)
function Get-AllText($app) {
    $condition = New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, [System.Windows.Automation.ControlType]::Text)
    ($app.Root.FindAll($Scope::Descendants, $condition) | ForEach-Object { $_.Current.Name }) -join "`n"
}

function Check([string]$test, [bool]$ok, [string]$detail) {
    $results.Add([pscustomobject]@{ Test = $test; Ergebnis = $(if ($ok) { "OK" } else { "FEHLER" }); Detail = $detail })
}

# Ein Ablauf darf die anderen nicht verhindern: Fehler werden vermerkt, dann geht es weiter
function Run-Test([string]$test, [scriptblock]$body) {
    try { & $body }
    catch { Check $test $false $_.Exception.Message; Save-Screen "fehler-$test" }
    finally { Get-Process Jobpilot, jobpilot-kern -ErrorAction SilentlyContinue | Stop-Process -Force; Start-Sleep -Seconds 1 }
}

$terms = "Suchbegriffe (mit Komma trennen)"
$termsField = "Berufe oder Suchbegriffe (mit Komma trennen)"
$placeField = "Ort oder PLZ (leer = überall)"

Run-Test "1 Suche merken" {
    $app = Start-Jobpilot "search"
    Set-Text $app $termsField "Elektriker, Monteur"
    Set-Text $app $placeField "Nürnberg"
    Click $app "Nur speichern"
    Start-Sleep -Seconds 3
    Save-Screen "1-suche-gespeichert"
    Stop-Jobpilot $app
    $app = Start-Jobpilot "search"
    $gotTerms = Get-Text $app $termsField
    $gotPlace = Get-Text $app $placeField
    Save-Screen "1-suche-nach-neustart"
    Check "1 Suche merken" ($gotTerms -eq "Elektriker, Monteur" -and $gotPlace -eq "Nürnberg") "nach Neustart: '$gotTerms' / '$gotPlace'"
}

Run-Test "2 Profil merken" {
    $app = Start-Jobpilot "profile"
    Set-Text $app "Vollständiger Name" "Max Test"
    Set-Text $app "PLZ und Wohnort" "90402 Nürnberg"
    Click $app "Speichern"
    Start-Sleep -Seconds 3
    Stop-Jobpilot $app
    $app = Start-Jobpilot "profile"
    $name = Get-Text $app "Vollständiger Name"
    $city = Get-Text $app "PLZ und Wohnort"
    Save-Screen "2-profil-nach-neustart"
    Check "2 Profil merken" ($name -eq "Max Test" -and $city -eq "90402 Nürnberg") "nach Neustart: '$name' / '$city'"
}

Run-Test "3 Einstellungen merken" {
    $app = Start-Jobpilot "settings"
    Set-Text $app "Ollama-Modell" "gemma3:12b"
    Set-Text $app "SMTP-Server" "smtp.example.at"
    Click $app "Speichern"
    Start-Sleep -Seconds 3
    Stop-Jobpilot $app
    $app = Start-Jobpilot "settings"
    $model = Get-Text $app "Ollama-Modell"
    $smtp = Get-Text $app "SMTP-Server"
    Save-Screen "3-einstellungen-nach-neustart"
    Check "3 Einstellungen merken" ($model -eq "gemma3:12b" -and $smtp -eq "smtp.example.at") "nach Neustart: '$model' / '$smtp'"
}

Run-Test "4 Assistentin antwortet" {
    $app = Start-Jobpilot "start"
    Set-Text $app "Frage an Lobo" "Was ist in der Freigabe?"
    Click $app "Fragen"
    Start-Sleep -Seconds 4
    $text = Get-AllText $app
    Save-Screen "4-assistentin"
    Check "4 Assistentin antwortet" ($text -match "In der Freigabe liegt gerade nichts|wartet|warten") "Chat enthält Antwort zur Freigabe"
}

Run-Test "5 Echte Suche" {
    $app = Start-Jobpilot "search"
    Set-Text $app $termsField "Elektriker"
    Set-Text $app $placeField "Nürnberg"
    Click $app "Speichern und suchen"
    # Suche im Netz (Bundesagentur + ggf. weitere Quellen) – bis zu 2 Minuten warten
    $found = $false
    for ($i = 0; $i -lt 60 -and -not $found; $i++) {
        Start-Sleep -Seconds 2
        $found = (Get-AllText $app) -match "(\d+) Stellen" -and [int]$Matches[1] -gt 0
    }
    $count = if ($found) { $Matches[1] } else { "0" }
    if ($found) {
        # erste Stelle öffnen
        $condition = New-Object System.Windows.Automation.PropertyCondition($AE::ControlTypeProperty, [System.Windows.Automation.ControlType]::ListItem)
        $first = $app.Root.FindFirst($Scope::Descendants, $condition)
        if ($first) { $first.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Select(); Start-Sleep -Seconds 5 }
    }
    Save-Screen "5-suche-ergebnis"
    Check "5 Echte Suche" $found "$count Stellen in der Liste"
}

Run-Test "6 Oesterreich" {
    $app = Start-Jobpilot "profile"
    Set-Text $app "PLZ und Wohnort" "8010 Graz"
    Click $app "Speichern"
    Start-Sleep -Seconds 3
    $text = Get-AllText $app
    Save-Screen "6-oesterreich-hinweis"
    Stop-Jobpilot $app
    $settings = Get-Content (Join-Path $data "daten\state.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    $on = $settings.search.sources -contains "eures"
    Check "6 Oesterreich" ($on -and $settings.search.at_region -eq "auto") "Quellen: $($settings.search.sources -join ', '), Region: $($settings.search.at_region), Hinweis gezeigt: $($text -match 'Österreich-Suche')"
}

$results | Format-Table -AutoSize -Wrap | Out-String -Width 200 | Write-Host
$log = Join-Path $data "protokoll.txt"
if (Test-Path $log) { Write-Host "--- Protokoll ---"; Get-Content $log | Write-Host }
if ($results | Where-Object Ergebnis -ne "OK") { throw "Oberflächentest: mindestens ein Ablauf fehlgeschlagen" }
