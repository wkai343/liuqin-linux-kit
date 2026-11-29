# SPDX-License-Identifier: MIT
"""KScreen access for the Liuqin panel and resume recovery services."""
import json
import os
from pathlib import Path
import re
import stat
import subprocess

DOCTOR = '/usr/bin/kscreen-doctor'


def external_outputs(config, internal):
    """Validate the active panel and return other outputs' connection and enable states."""
    outputs = config.get('outputs') if isinstance(config, dict) else None
    if not isinstance(outputs, list) or not all(isinstance(output, dict) for output in outputs):
        raise ValueError('missing output configuration')
    names = [output.get('name') for output in outputs]
    if any(not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', name) for name in names):
        raise ValueError('invalid output name')
    if len(names) != len(set(names)):
        raise ValueError('ambiguous output names')
    if not any(output['name'] == internal and output.get('connected') is True
               and output.get('enabled') is True for output in outputs):
        raise ValueError(f'active internal {internal} output unavailable')
    return [(output.get('connected'), output.get('enabled'))
            for output in outputs if output['name'] != internal]


class DisplayNotReady(ValueError):
    """Retry a missing compositor or socket after the panel service's short delay."""
    delay = 2


class KScreen:
    def __init__(self, uid, *, bus_connection=None):
        self.uid = uid
        self.bus_connection = bus_connection

    def environment(self):
        if self.bus_connection is None:
            # The board service can run before the session bus/compositor starts.
            result = subprocess.run(['/usr/bin/pgrep', '-u', str(self.uid), '-x', 'kwin_wayland'],
                                    capture_output=True, text=True, timeout=5)
            if result.returncode == 1 or (result.returncode == 0 and len(result.stdout.split()) != 1):
                raise DisplayNotReady('unique KWin compositor unavailable')
            result.check_returncode()
        runtime = Path('/run/user') / str(self.uid)
        if runtime.is_symlink() or runtime.stat().st_uid != self.uid:
            raise ValueError('runtime directory ownership mismatch')
        sockets = [p for p in runtime.glob('wayland-*') if not p.is_symlink()
                   and stat.S_ISSOCK(p.stat().st_mode) and p.stat().st_uid == self.uid]
        if len(sockets) != 1 or not stat.S_ISSOCK((runtime / 'bus').stat().st_mode):
            raise DisplayNotReady('unique Wayland session unavailable')
        address = 'unix:path=' + str(runtime / 'bus')
        if self.bus_connection is not None and not self.bus_connection(address).name_has_owner('org.kde.KWin'):
            raise DisplayNotReady('KWin unavailable')
        return dict(os.environ, XDG_RUNTIME_DIR=str(runtime), WAYLAND_DISPLAY=sockets[0].name,
                    DBUS_SESSION_BUS_ADDRESS=address, QT_QPA_PLATFORM='wayland')

    def external_outputs(self, env, internal, *, timeout):
        result = subprocess.run([DOCTOR, '--json'], env=env, capture_output=True,
                                text=True, timeout=timeout, check=True)
        return external_outputs(json.loads(result.stdout), internal)

    def power(self, env, mode, *, timeout):
        if mode not in ('off', 'on'):
            raise ValueError('invalid display power mode')
        result = subprocess.run([DOCTOR, '--dpms', mode], env=env, capture_output=True,
                                text=True, timeout=timeout)
        if result.returncode:
            raise RuntimeError('kscreen-doctor: ' + (result.stderr or result.stdout)[-512:].strip())
