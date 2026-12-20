#!/bin/sh
set -eu
base=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
for mod in dbus gi PyQt6; do /usr/bin/python3 -c "import $mod" || { echo 'Install bluez python3-dbus python3-gi python3-pyqt6 first.'; exit 1; }; done
dest="$HOME/.local/share/pebble-nova-linux"
mkdir -p "$dest" "$HOME/.local/bin"
for f in panel.py rgl_pebble_rgb.py rgl_pebble_rgb_capabilities.json; do install -m 644 "$base/$f" "$dest/$f"; done
printf '%s\n' '#!/bin/sh' 'exec /usr/bin/python3 "$HOME/.local/share/pebble-nova-linux/panel.py" "$@"' > "$HOME/.local/bin/pebble-nova-linux"
chmod 755 "$HOME/.local/bin/pebble-nova-linux"
