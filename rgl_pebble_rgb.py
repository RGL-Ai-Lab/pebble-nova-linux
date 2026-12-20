#!/usr/bin/python3
"""Verified lighting-only control on the local ZBook BlueZ bus."""

import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

import dbus
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib


BLUEZ = "org.bluez"
PROPS = "org.freedesktop.DBus.Properties"
ADAPTER = BLUEZ + ".Adapter1"
DEVICE = BLUEZ + ".Device1"
GATT_SERVICE = BLUEZ + ".GattService1"
CHAR = BLUEZ + ".GattCharacteristic1"
UUID = "9e0976dc-9dc0-{}-b836-5b4c3d1bfe19"
NAME = "BLE MF1720"
STATE = Path.home() / ".local/state/rgl/pebble-nova"
CAPABILITIES = Path(__file__).with_name("rgl_pebble_rgb_capabilities.json")
ACTIONS = ("state", "on", "off", "brightness", "preset", "color")
MODES = {1: "Cykl kolorów", 3: "Stały kolor", 4: "Fala", 7: "Przenikanie",
         8: "Aurora", 9: "Pulsowanie", 10: "Wskaźnik poziomu", 11: "Chasers"}


class RGBError(Exception):
    pass


class Timeout(RGBError):
    pass


def data_file(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save(values):
    with tempfile.NamedTemporaryFile(mode="w", dir=STATE, delete=False) as out:
        path = Path(out.name)
        try:
            json.dump(values, out, ensure_ascii=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
            os.replace(path, STATE / "verified.json")
        finally:
            path.unlink(missing_ok=True)


@contextmanager
def lock():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / "ble.lock").open("a") as out:
        try:
            fcntl.flock(out, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RGBError("Inna operacja RGB jest w toku. Spróbuj ponownie.") from None
        yield


class BlueZ:
    def __init__(self, identity):
        DBusGMainLoop(set_as_default=True)
        self.bus = dbus.SystemBus(private=True)
        self.context = GLib.MainContext.default()
        self.objects = dbus.Interface(self.bus.get_object(BLUEZ, "/"),
                                      "org.freedesktop.DBus.ObjectManager")
        self.request_until = time.monotonic() + 16
        self.identity = identity
        self.frames = []
        self.cleanup = ExitStack()
        self.cleanup.callback(self.bus.close)

    def interface(self, path, interface):
        return dbus.Interface(self.bus.get_object(BLUEZ, path, introspect=False), interface)

    def managed(self):
        return self.objects.GetManagedObjects(timeout=1)

    def prop(self, path, iface, name, value=None):
        props = self.interface(path, PROPS)
        if value is not None:
            return props.Set(iface, name, dbus.Boolean(value, variant_level=1), timeout=1)
        return props.Get(iface, name, timeout=1)

    def wait(self, read, seconds, message):
        end = min(self.request_until, time.monotonic() + seconds)
        while time.monotonic() < end:
            while self.context.pending():
                self.context.iteration(False)
            if value := read():
                return value
            time.sleep(.035)
        raise Timeout(message)

    def target(self, adapter):
        found = []
        for path, obj in self.managed().items():
            dev = obj.get(DEVICE, {})
            if dev.get("Adapter") != adapter:
                continue
            if dev.get("Address") == self.identity and self.identity:
                return path, dev
            if not self.identity and dev.get("Name") == NAME:
                found.append((path, dev))
        if len(found) > 1:
            raise RGBError("Znaleziono kilka urządzeń Pebble Nova BLE.")
        return found[0] if found else None

    def power_back(self, adapter):
        # If someone connected another device while RGB was running, leave their session alone.
        if not any(d.get("Adapter") == adapter and d.get("Connected")
                   for o in self.managed().values() if (d := o.get(DEVICE))):
            self.prop(adapter, ADAPTER, "Powered", False)
            if self.prop(adapter, ADAPTER, "Powered"):
                raise RGBError("Nie udało się przywrócić początkowego stanu Bluetooth.")

    def own_discovery(self, adapter):
        self.interface(adapter, ADAPTER).StopDiscovery(timeout=1)

    def disconnect(self, path):
        if self.prop(path, DEVICE, "Connected"):
            try:
                self.interface(path, DEVICE).Disconnect(timeout=4)
            except dbus.DBusException:
                if self.prop(path, DEVICE, "Connected"):
                    raise

    def received(self, _interface, changes, _invalid):
        raw = bytes(changes.get("Value", ()))
        if len(raw) >= 5 and raw[0] == 0x6A and int.from_bytes(raw[2:4], "little") == len(raw) - 4:
            if len(self.frames) < 64:
                self.frames.append((raw[1], raw[4:]))

    @contextmanager
    def connect(self):
        with self.cleanup:
            adapters = [(p, o[ADAPTER]) for p, o in self.managed().items() if ADAPTER in o]
            if len(adapters) != 1:
                raise RGBError("Adapter Bluetooth ZBooka jest niedostępny.")
            adapter, info = adapters[0]
            if not info.get("Powered"):
                self.prop(adapter, ADAPTER, "Powered", True)
                self.cleanup.callback(self.power_back, adapter)
            target = self.target(adapter)
            scanning = not target
            if scanning:
                scan = self.interface(adapter, ADAPTER)
                scan.SetDiscoveryFilter(dbus.Dictionary({"Transport": "le", "DuplicateData": dbus.Boolean(False)},
                                                       signature="sv"), timeout=1)
                scan.StartDiscovery(timeout=1)
            try:
                if scanning:
                    target = self.wait(lambda: self.target(adapter), 5, "Pebble Nova BLE poza zasięgiem.")
                path, info = target
                self.identity = str(info["Address"])
                if not info.get("Connected"):
                    # BlueZ can still complete the connection after a reply timeout.
                    self.cleanup.callback(self.disconnect, path)
                    self.interface(path, DEVICE).Connect(timeout=4)
            finally:
                if scanning:
                    self.own_discovery(adapter)
            self.wait(lambda: self.prop(path, DEVICE, "ServicesResolved"), 2, "Usługa RGB BLE nie odpowiada.")
            objects = self.managed()
            services = [p for p, o in objects.items() if (s := o.get(GATT_SERVICE, {})).get("Device") == path
                        and s.get("UUID") == UUID.format("4340")]
            chars = {str(c["UUID"]): (p, c) for p, o in objects.items() if (c := o.get(CHAR, {})).get("Service") in services}
            write, wprops = chars.get(UUID.format("4540"), (None, {}))
            notify, nprops = chars.get(UUID.format("4440"), (None, {}))
            if len(services) != 1 or "write-without-response" not in wprops.get("Flags", ()):
                raise RGBError("Brak kanału zapisu RGB Pebble Nova.")
            if "notify" not in nprops.get("Flags", ()):
                raise RGBError("Brak kanału potwierdzeń RGB Pebble Nova.")
            self.writer = self.interface(write, CHAR)
            notifier = self.interface(notify, CHAR)
            signal = self.interface(notify, PROPS).connect_to_signal("PropertiesChanged", self.received)
            self.cleanup.callback(signal.remove)
            notifier.StartNotify(timeout=1)
            self.cleanup.callback(notifier.StopNotify, timeout=1)
            yield self

    def transfer(self, payload, response, prefix, timeout=1.1):
        while self.context.pending():
            self.context.iteration(False)
        self.frames.clear()
        cmd = bytes((0x6A, 0x3A, len(payload), 0)) + payload
        if time.monotonic() >= self.request_until:
            raise Timeout("Minął czas operacji RGB.")
        self.writer.WriteValue(dbus.Array(cmd, signature="y"),
                               dbus.Dictionary({"type": "command"}, signature="sv"), timeout=1)

        def match():
            for kind, body in self.frames:
                if kind == response and body.startswith(prefix):
                    return body
                if kind == 2 and len(body) >= 3 and body[0] == 0x3A and body[1] and body[2] == payload[0]:
                    raise RGBError(f"Pebble Nova odrzucił zmianę RGB (kod {body[1]:02X}).")
            return None

        return self.wait(match, timeout, f"Brak odczytu lub potwierdzenia RGB ({payload[0]:02X}).")

    def get(self, sub, *args):
        return self.transfer(bytes((sub, *args)), 0x3A, bytes((sub, *args)))[1 + len(args):]

    def set(self, sub, *args):
        self.transfer(bytes((sub, *args)), 2, bytes((0x3A, 0, sub)))

    def byte(self, sub, *args):
        value = self.get(sub, *args)
        if len(value) != 1:
            raise RGBError("Niepoprawny odczyt stanu podświetlenia.")
        return value[0]

    def power(self):
        value = self.byte(0x26)
        if value not in (0, 1):
            raise RGBError("Niepoprawny odczyt ON/OFF.")
        return bool(value)

    def verified_change(self, read, write, value):
        previous = read()
        if previous == value:
            return
        try:
            write(value)
            if read() != value:
                raise RGBError("Głośniki nie potwierdziły zadanej wartości RGB.")
        except (RGBError, dbus.DBusException):
            # Keep the last known setting when BlueZ or the device reports a partial write.
            try:
                if read() != previous:
                    write(previous)
                    if read() != previous:
                        raise RGBError("Odczyt po przywróceniu różni się od poprzedniej wartości.")
            except (RGBError, dbus.DBusException) as exc:
                raise RGBError("Nie udało się potwierdzić przywrócenia poprzedniej wartości RGB.") from exc
            raise

    def select(self, preset):
        self.set(0x2D, preset)
        if self.byte(0x2E) != preset:
            raise RGBError("Głośniki nie potwierdziły wybranego presetu.")

    def rgb(self, preset):
        data = self.get(0x2C, preset, 1)
        if len(data) != 5 or data[0] != 1 or data[1] != 255:
            raise RGBError("Preset nie potwierdził pojedynczego koloru RGB.")
        return bytes(reversed(data[2:])).hex()

    def set_rgb(self, preset, color):
        self.set(0x2B, preset, 1, 1, 255, *reversed(bytes.fromhex(color)))
        if self.rgb(preset) != color:
            raise RGBError("Głośniki nie potwierdziły wybranego koloru.")


def validate(action, value, caps):
    if action not in ACTIONS:
        raise RGBError("Nieobsługiwane polecenie RGB.")
    if action == "brightness":
        bounds = caps.get("brightness")
        if not bounds or type(value) is not int or not bounds["min"] <= value <= bounds["max"]:
            raise RGBError("Ten poziom jasności RGB jest niedostępny.")
    elif action == "preset":
        if type(value) is not int or str(value) not in caps.get("presets", {}):
            raise RGBError("Ten preset RGB nie został potwierdzony.")
    elif action == "color":
        if not caps.get("color_presets") or not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{6}", value):
            raise RGBError("Ustawienie koloru RGB jest niedostępne.")
    elif value is not None:
        raise RGBError("To polecenie RGB nie przyjmuje dodatkowej wartości.")


def perform(action, value=None):
    caps = data_file(CAPABILITIES)
    validate(action, value, caps)
    with lock():
        last = data_file(STATE / "verified.json")
        bluez = BlueZ(last.get("identity", ""))
        with bluez.connect() as radio:
            on = radio.power()
            preset = radio.byte(0x2E)
            recovered = False
            if action == "on":
                if not on:
                    radio.set(0x25, 1)
                    on = radio.power()
                if not on and preset == 7:
                    # Preset 7 can acknowledge ON without changing the state.
                    good = last.get("last_good_preset", 1)
                    if good not in (1, 2, 3, 4, 5, 6):
                        good = 1
                    radio.select(good)
                    recovered = True
                    if not radio.power():
                        radio.set(0x25, 1)
                if not radio.power():
                    raise RGBError("Głośniki potwierdziły, że RGB nadal jest wyłączone.")
            elif action == "off" and on:
                radio.set(0x25, 0)
                if radio.power():
                    raise RGBError("Głośniki potwierdziły, że RGB nadal jest włączone.")
            elif action == "preset":
                if not on:
                    raise RGBError("Włącz RGB przed zmianą efektu.")
                if radio.byte(0x2A, value) != caps["presets"][str(value)]["mode"]:
                    raise RGBError("Tryb presetu został zmieniony poza RGL.")
                radio.verified_change(lambda: radio.byte(0x2E), radio.select, value)
            elif action == "brightness":
                if not on or str(preset) not in caps["brightness"]["presets"]:
                    raise RGBError("Jasność jest dostępna po włączeniu RGB w obsługiwanym presecie.")
                if radio.byte(0x2A, preset) != caps["presets"][str(preset)]["mode"]:
                    raise RGBError("Tryb presetu został zmieniony poza RGL.")
                radio.verified_change(lambda: radio.byte(0x28), lambda v: radio.set(0x27, v), value)
            elif action == "color":
                if not on or preset not in caps["color_presets"] or radio.byte(0x2A, preset) != 11:
                    raise RGBError("Kolor jest dostępny po włączeniu RGB w zgodnym presecie.")
                radio.verified_change(lambda: radio.rgb(preset), lambda v: radio.set_rgb(preset, v), value.lower())

            on = radio.power()
            preset = radio.byte(0x2E)
            if (action == "on" and not on) or (action == "off" and on) or (action == "preset" and preset != value):
                raise RGBError("Końcowy odczyt RGB różni się od żądanego stanu.")
            mode = radio.byte(0x2A, preset) if 1 <= preset <= 6 else None
            brightness = radio.byte(0x28)
            color = radio.rgb(preset) if on and preset in caps.get("color_presets", []) and mode == 11 else None
            if (action == "brightness" and brightness != value) or (action == "color" and color != value.lower()):
                raise RGBError("Końcowy odczyt RGB różni się od żądanego stanu.")
            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            state = {"on": on, "preset": preset, "mode": mode, "mode_name": MODES.get(mode),
                     "brightness_raw": brightness, "color": color, "verified_at": now,
                     "recovered_preset": recovered,
                     "capabilities": {"presets": caps.get("presets", {}),
                                      "brightness": caps["brightness"] if on and str(preset) in
                                      caps.get("brightness", {}).get("presets", []) and mode ==
                                      caps["presets"][str(preset)]["mode"] else None,
                                      "color": color is not None}}
        # Save only values read from the device and preserve settings for inactive presets.
        if 1 <= preset <= 6 and mode in MODES:
            last["last_good_preset"] = preset
            stored = last.setdefault("presets", {}).setdefault(str(preset), {})
            stored.update({"mode": mode, "brightness_raw": brightness})
            if color:
                stored["color"] = color
        last.update({"identity": bluez.identity, "on": on, "preset": preset, "verified_at": now})
        save(last)
        return state


def response(action, value=None):
    try:
        return {"ok": True, "data": perform(action, value)}
    except RGBError as exc:
        return {"ok": False, "error": str(exc)}
    except dbus.DBusException as exc:
        kind = exc.get_dbus_name().split(".")[-1]
        return {"ok": False, "error": f"Nie udało się potwierdzić stanu RGB przez BlueZ ({kind})."}
    except (OSError, ValueError, TypeError):
        return {"ok": False, "error": "Lokalny adapter RGB jest niedostępny."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=ACTIONS)
    parser.add_argument("value", nargs="?")
    args = parser.parse_args()
    value = args.value
    if args.action in ("brightness", "preset") and value is not None:
        try:
            value = int(value)
        except ValueError:
            parser.error("Wartość musi być liczbą całkowitą.")
    result = response(args.action, value)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
