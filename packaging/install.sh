#!/usr/bin/env bash
# Installs PhoneBridge for the current user — no root required.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_DIR="${PHONEBRIDGE_HOME:-$HOME/.local/share/phonebridge}/venv"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"

echo "==> Checking for GTK4/libadwaita system libraries"
python3 -c "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1'); from gi.repository import Gtk, Adw" 2>/dev/null \
  || { echo "ERROR: python3-gobject with GTK4 + libadwaita bindings not found. Install your distro's gtk4/libadwaita + python3-gobject packages first (Debian/Ubuntu: python3-gi gir1.2-gtk-4.0 gir1.2-adw-1)." >&2; exit 1; }
python3 -c "import gi; gi.require_version('Gst', '1.0'); gi.require_version('GstApp', '1.0'); from gi.repository import Gst" 2>/dev/null \
  || { echo "ERROR: GStreamer GObject bindings not found; PhoneBridge cannot start without them. Install them first (Debian/Ubuntu: gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav)." >&2; exit 1; }

echo "==> Creating virtualenv at $VENV_DIR"
mkdir -p "$(dirname "$VENV_DIR")"
python3 -m venv --system-site-packages "$VENV_DIR"
"$VENV_DIR/bin/pip" install --upgrade pip --quiet
"$VENV_DIR/bin/pip" install "$REPO_ROOT/linux" --quiet

echo "==> Installing launcher to $BIN_DIR/phonebridge"
mkdir -p "$BIN_DIR"
cat > "$BIN_DIR/phonebridge" <<EOF
#!/usr/bin/env bash
exec "$VENV_DIR/bin/phonebridge" "\$@"
EOF
chmod +x "$BIN_DIR/phonebridge"

echo "==> Installing desktop entry and icon"
mkdir -p "$DATA_HOME/applications" "$DATA_HOME/icons/hicolor/scalable/apps"
# The desktop session may not have $BIN_DIR on its PATH (a ~/.local/bin created just now is added at the next login at the
# earliest), and an entry whose command isn't found does not start or even show: name the launcher in full. A path with
# characters that the desktop-entry format would need escaped keeps the plain command name.
ENTRY="$REPO_ROOT/linux/data/dev.phonebridge.Linux.desktop"
case $BIN_DIR in
  *[\"\`\$\\%]*) cp "$ENTRY" "$DATA_HOME/applications/" ;;
  *) while IFS= read -r line || [ -n "$line" ]; do
       case $line in Exec=*) line="Exec=\"$BIN_DIR/phonebridge\"" ;; esac
       printf '%s\n' "$line"
     done < "$ENTRY" > "$DATA_HOME/applications/dev.phonebridge.Linux.desktop" ;;
esac
cp "$REPO_ROOT/linux/data/icons/dev.phonebridge.Linux.svg" "$DATA_HOME/icons/hicolor/scalable/apps/"

command -v update-desktop-database >/dev/null && update-desktop-database "$DATA_HOME/applications" || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q "$DATA_HOME/icons/hicolor" || true

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "NOTE: $BIN_DIR is not on your PATH — add it to your shell profile to run 'phonebridge' directly." ;;
esac

echo "==> Done. Launch from your app menu (PhoneBridge) or run: phonebridge"
