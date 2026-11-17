#!/usr/bin/env bash
# Legt Programmsymbol und Starter für die Programmsuche an (nur für diesen Benutzer).
# Es werden Verknüpfungen gesetzt, damit Änderungen im Projekt sofort wirken.
set -euo pipefail
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
icons="$HOME/.local/share/icons/hicolor/scalable/apps"
apps="$HOME/.local/share/applications"
mkdir -p "$icons" "$apps"
ln -sfn "$root/data/de.skye.Jobpilot.svg" "$icons/de.skye.Jobpilot.svg"
ln -sfn "$root/data/de.skye.Jobpilot.desktop" "$apps/de.skye.Jobpilot.desktop"
# Caches auffrischen, falls die Werkzeuge vorhanden sind
gtk-update-icon-cache -q -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
update-desktop-database -q "$apps" 2>/dev/null || true
echo "Jobpilot ist jetzt in der Programmsuche."
