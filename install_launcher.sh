#!/usr/bin/env bash
# Adds "Autoclicker" to your app menu (Activities / app grid).
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/autoclicker.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Autoclicker
Comment=Small autoclicker with custom key and speed
Exec=$DIR/run.sh
Path=$DIR
Icon=input-mouse
Terminal=false
Categories=Utility;
DESKTOP
chmod +x "$HOME/.local/share/applications/autoclicker.desktop"
echo "Installed. Search for 'Autoclicker' in your app menu."
