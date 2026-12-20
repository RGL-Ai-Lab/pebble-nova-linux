#!/bin/sh
set -eu
rm -f "$HOME/.local/bin/pebble-nova-linux" "$HOME/.local/share/pebble-nova-linux/panel.py" "$HOME/.local/share/pebble-nova-linux/rgl_pebble_rgb.py" "$HOME/.local/share/pebble-nova-linux/rgl_pebble_rgb_capabilities.json"
rmdir "$HOME/.local/share/pebble-nova-linux" 2>/dev/null || true
