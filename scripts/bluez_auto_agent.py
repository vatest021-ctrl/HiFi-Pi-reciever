#!/usr/bin/env python3
"""Headless BlueZ Agent with NoInputNoOutput auto-pairing and single-active-client lock."""

import logging
import sys
import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("bluez-auto-agent")

AGENT_INTERFACE = "org.bluez.Agent1"
AGENT_PATH = "/org/bluez/AutoNoInputAgent"
ADAPTER_INTERFACE = "org.bluez.Adapter1"
DEVICE_INTERFACE = "org.bluez.Device1"
PROPS_INTERFACE = "org.freedesktop.DBus.Properties"


class Rejected(dbus.DBusException):
    _dbus_error_name = "org.bluez.Error.Rejected"


class ExclusiveBluetoothController:
    def __init__(self, bus):
        self.bus = bus
        self.active_device = None
        self.adapter_path = self._find_adapter()
        self.sync_state()

    def _find_adapter(self):
        om = dbus.Interface(
            self.bus.get_object("org.bluez", "/"),
            "org.freedesktop.DBus.ObjectManager",
        )
        for path, ifaces in om.GetManagedObjects().items():
            if ADAPTER_INTERFACE in ifaces:
                return str(path)
        raise RuntimeError("No Bluetooth adapter found on D-Bus")

    def _get_managed_objects(self):
        om = dbus.Interface(
            self.bus.get_object("org.bluez", "/"),
            "org.freedesktop.DBus.ObjectManager",
        )
        return om.GetManagedObjects()

    def get_connected_devices(self):
        connected = []
        for path, ifaces in self._get_managed_objects().items():
            dev = ifaces.get(DEVICE_INTERFACE)
            if dev and bool(dev.get("Connected", False)):
                connected.append(str(path))
        return connected

    def has_other_connected(self, device_path):
        for path in self.get_connected_devices():
            if path != str(device_path):
                return path
        return None

    def set_trusted(self, device_path):
        try:
            props = dbus.Interface(
                self.bus.get_object("org.bluez", device_path),
                PROPS_INTERFACE,
            )
            if not bool(props.Get(DEVICE_INTERFACE, "Trusted")):
                props.Set(DEVICE_INTERFACE, "Trusted", dbus.Boolean(True))
                log.info("Marked %s as Trusted", device_path)
        except Exception as exc:
            log.warning("Failed to set Trusted on %s: %s", device_path, exc)

    def disconnect_device(self, device_path):
        try:
            dev = dbus.Interface(
                self.bus.get_object("org.bluez", device_path),
                DEVICE_INTERFACE,
            )
            dev.Disconnect()
            log.info("Disconnected secondary device %s", device_path)
        except Exception as exc:
            log.warning("Failed to disconnect %s: %s", device_path, exc)

    def _set_adapter_open(self, open_for_new):
        try:
            props = dbus.Interface(
                self.bus.get_object("org.bluez", self.adapter_path),
                PROPS_INTERFACE,
            )
            props.Set(ADAPTER_INTERFACE, "Powered", dbus.Boolean(True))
            props.Set(ADAPTER_INTERFACE, "DiscoverableTimeout", dbus.UInt32(0))
            props.Set(ADAPTER_INTERFACE, "PairableTimeout", dbus.UInt32(0))
            props.Set(ADAPTER_INTERFACE, "Discoverable", dbus.Boolean(open_for_new))
            props.Set(ADAPTER_INTERFACE, "Pairable", dbus.Boolean(open_for_new))
            log.info(
                "Adapter %s state: Discoverable=%s, Pairable=%s",
                self.adapter_path,
                open_for_new,
                open_for_new,
            )
        except Exception as exc:
            log.error("Failed updating adapter %s: %s", self.adapter_path, exc)

    def sync_state(self):
        connected = self.get_connected_devices()
        if connected:
            if self.active_device not in connected:
                self.active_device = connected[0]
            for extra in connected:
                if extra != self.active_device:
                    self.disconnect_device(extra)
            self.set_trusted(self.active_device)
            self._set_adapter_open(False)
        else:
            self.active_device = None
            self._set_adapter_open(True)

    def on_properties_changed(self, interface, changed, invalidated, path=None):
        if interface != DEVICE_INTERFACE or "Connected" not in changed or not path:
            return
        path = str(path)
        is_connected = bool(changed["Connected"])
        if is_connected:
            if self.active_device and self.active_device != path:
                # Verify the existing active device is still connected before rejecting
                if self.active_device in self.get_connected_devices():
                    log.info(
                        "Rejecting %s because %s is currently connected",
                        path,
                        self.active_device,
                    )
                    GLib.idle_add(self._idle_disconnect, path)
                    return
            self.active_device = path
            self.set_trusted(path)
            self._set_adapter_open(False)
            log.info("Active Bluetooth client: %s", path)
        else:
            log.info("Bluetooth client disconnected: %s", path)
            self.sync_state()

    def _idle_disconnect(self, path):
        self.disconnect_device(path)
        return False

    def on_interfaces_added(self, path, interfaces):
        if DEVICE_INTERFACE not in interfaces:
            return
        dev = interfaces[DEVICE_INTERFACE]
        if bool(dev.get("Connected", False)):
            log.info("New connected Bluetooth interface added: %s", path)
            self.on_properties_changed(DEVICE_INTERFACE, {"Connected": True}, [], path=path)

    def on_interfaces_removed(self, path, interfaces):
        if DEVICE_INTERFACE in interfaces and str(path) == self.active_device:
            log.info("Active device interface removed: %s", path)
            self.sync_state()


class AutoNoInputAgent(dbus.service.Object):
    def __init__(self, bus, path, controller):
        super().__init__(bus, path)
        self.ctrl = controller

    def _ensure_allowed(self, device_path):
        other = self.ctrl.has_other_connected(device_path)
        if other:
            log.info(
                "Agent rejected %s: device %s already connected",
                device_path,
                other,
            )
            raise Rejected("Another Bluetooth device is already connected")

    @dbus.service.method(AGENT_INTERFACE, in_signature="", out_signature="")
    def Release(self):
        log.info("Agent released")

    @dbus.service.method(AGENT_INTERFACE, in_signature="os", out_signature="")
    def AuthorizeService(self, device, uuid):
        self._ensure_allowed(device)
        log.info("AuthorizeService accepted: %s (%s)", device, uuid)
        self.ctrl.set_trusted(device)
        GLib.timeout_add(300, self._sync_after_auth)

    def _sync_after_auth(self):
        self.ctrl.sync_state()
        return False

    @dbus.service.method(AGENT_INTERFACE, in_signature="o", out_signature="s")
    def RequestPinCode(self, device):
        self._ensure_allowed(device)
        log.info("RequestPinCode accepted: %s", device)
        self.ctrl.set_trusted(device)
        return "0000"

    @dbus.service.method(AGENT_INTERFACE, in_signature="o", out_signature="u")
    def RequestPasskey(self, device):
        self._ensure_allowed(device)
        log.info("RequestPasskey accepted: %s", device)
        self.ctrl.set_trusted(device)
        return dbus.UInt32(0)

    @dbus.service.method(AGENT_INTERFACE, in_signature="ouq", out_signature="")
    def DisplayPasskey(self, device, passkey, entered):
        log.info("DisplayPasskey: %s (%06u)", device, passkey)

    @dbus.service.method(AGENT_INTERFACE, in_signature="os", out_signature="")
    def DisplayPinCode(self, device, pincode):
        log.info("DisplayPinCode: %s (%s)", device, pincode)

    @dbus.service.method(AGENT_INTERFACE, in_signature="ou", out_signature="")
    def RequestConfirmation(self, device, passkey):
        self._ensure_allowed(device)
        log.info("RequestConfirmation auto-accepted: %s (%06u)", device, passkey)
        self.ctrl.set_trusted(device)

    @dbus.service.method(AGENT_INTERFACE, in_signature="o", out_signature="")
    def RequestAuthorization(self, device):
        self._ensure_allowed(device)
        log.info("RequestAuthorization auto-accepted: %s", device)
        self.ctrl.set_trusted(device)

    @dbus.service.method(AGENT_INTERFACE, in_signature="", out_signature="")
    def Cancel(self):
        log.info("Agent request canceled")


def main():
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()

    controller = ExclusiveBluetoothController(bus)
    agent = AutoNoInputAgent(bus, AGENT_PATH, controller)

    manager = dbus.Interface(
        bus.get_object("org.bluez", "/org/bluez"),
        "org.bluez.AgentManager1",
    )
    manager.RegisterAgent(AGENT_PATH, "NoInputNoOutput")
    manager.RequestDefaultAgent(AGENT_PATH)
    log.info("Registered default BlueZ agent (NoInputNoOutput, exclusive mode)")

    bus.add_signal_receiver(
        controller.on_properties_changed,
        dbus_interface=PROPS_INTERFACE,
        signal_name="PropertiesChanged",
        path_keyword="path",
    )
    bus.add_signal_receiver(
        controller.on_interfaces_added,
        dbus_interface="org.freedesktop.DBus.ObjectManager",
        signal_name="InterfacesAdded",
    )
    bus.add_signal_receiver(
        controller.on_interfaces_removed,
        dbus_interface="org.freedesktop.DBus.ObjectManager",
        signal_name="InterfacesRemoved",
    )

    loop = GLib.MainLoop()
    loop.run()


if __name__ == "__main__":
    main()
