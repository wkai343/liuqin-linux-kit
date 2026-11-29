#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Exercise the camera/torch protocol on a private bus and an in-memory LED."""
import importlib.machinery
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from gi.repository import Gio, GLib

source = Path(__file__).resolve().parents[2] / 'build/kamoso/liuqin-flashlight-service'
loader = importlib.machinery.SourceFileLoader('camera_torch', str(source))
spec = importlib.util.spec_from_loader(loader.name, loader)
torch = importlib.util.module_from_spec(spec)
loader.exec_module(torch)


class TorchTests(unittest.TestCase):
    def setUp(self):
        self.bus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
        self.bus.up()
        self.addCleanup(self.bus.down)
        self.camera = self.client()
        self.tray = self.client()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.led = Path(tmp.name) / 'brightness'
        self.led.write_text('41')
        child = subprocess.Popen([sys.executable, __file__, '--service', str(self.led)])
        self.addCleanup(child.wait)
        self.addCleanup(child.terminate)
        deadline = time.monotonic() + 3
        while not self.tray.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                'NameHasOwner', GLib.Variant('(s)', (torch.NAME,)), None, Gio.DBusCallFlags.NONE,
                1000, None).unpack()[0]:
            self.assertIsNone(child.poll())
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)

    def client(self):
        connection = Gio.DBusConnection.new_for_address_sync(self.bus.get_bus_address(),
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        self.addCleanup(lambda: connection.close_sync(None) if not connection.is_closed() else None)
        return connection

    def call(self, client, method, number=None):
        params = None if number is None else GLib.Variant('(u)', (number,))
        result = client.call_sync(torch.NAME, torch.PATH, torch.NAME, method, params, None,
                                  Gio.DBusCallFlags.NONE, 1500, None).unpack()
        return result[0] if result else None

    def test_restore_then_apply_latest_intent(self):
        self.assertTrue(self.call(self.camera, 'Acquire'))
        self.assertEqual(int(self.led.read_text()), 0)
        self.assertEqual(self.call(self.tray, 'Get'), 41)
        with self.assertRaises(GLib.Error):
            self.call(self.tray, 'Release')
        self.call(self.camera, 'Release')
        self.assertEqual(int(self.led.read_text()), 41)

        self.call(self.camera, 'Acquire')
        for method, arg, result in [('Set',145,145), ('Toggle',64,0), ('Toggle',64,145), ('Set',87,87)]:
            self.assertEqual(self.call(self.tray, method, arg), result)
            self.assertEqual(int(self.led.read_text()), 0)
        self.call(self.camera, 'Release')
        self.assertEqual(int(self.led.read_text()), 87)

    def test_camera_disconnect_and_temporary_write_failure(self):
        self.call(self.camera, 'Acquire')
        self.call(self.tray, 'Set', 128)
        self.led.with_suffix('.busy').touch()
        self.camera.close_sync(None)
        deadline = time.monotonic() + 2
        while int(self.led.read_text()) != 128 and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertEqual(int(self.led.read_text()), 128)


def serve(led):
    def write(level):
        busy = led.with_suffix('.busy')
        if busy.exists():
            busy.unlink()
            raise OSError('Flash subdevice still closing')
        led.write_text(str(level))
    with patch.object(torch, 'write', write), patch.object(torch, 'LED', led):
        torch.main()


if __name__ == '__main__':
    if sys.argv[1:2] == ['--service']:
        serve(Path(sys.argv[2]))
    else:
        unittest.main()
