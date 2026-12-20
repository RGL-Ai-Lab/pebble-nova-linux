# RGL Pebble Nova Linux
Unofficial Creative Pebble Nova (MF1720) RGB control using BlueZ BLE, with a Qt6 panel and JSON CLI. USB audio remains independent. Tested hardware protocol: power, six presets, brightness 32–224, color in Chasers only. Visual effect verification and cross-distribution testing remain pending.
## Debian / Ubuntu
Install dependencies: bluez, python3-dbus, python3-gi, python3-pyqt6. Run as your desktop user: `/usr/bin/python3 panel.py`. CLI: `/usr/bin/python3 rgl_pebble_rgb.py state`. Requires a single BlueZ adapter and appropriate local Bluetooth permissions. No firmware writes. The backend may temporarily enable Bluetooth and restore its previous state. Do not run simultaneously with another RGB controller.
## Attribution
Protocol reference: https://github.com/godric/hass-creative-ble (MIT; see UPSTREAM-LICENSE).
