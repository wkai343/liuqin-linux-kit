#!/usr/bin/env python3
"""Exercise the Fedora updater without talking to hardware."""
import hashlib
import runpy
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[2] / 'device/folio-firmware'
tool = runpy.run_path(str(SOURCE / 'liuqin-folio-fw'))
CHUNK = tool['CHUNK']
Failure = tool['Failure']
VERSION = bytes.fromhex('23303880010b0703fa00412b12020000029d')


def response(cmd, payload):
    pkt = bytes([0x23, 0x30, 0x38, 0x80, cmd, len(payload)]) + payload
    return pkt + bytes([sum(pkt) & 255])


class Keyboard:
    def __init__(self, reject=None):
        self.reject = reject
        self.commands = []
        self.received = bytearray()

    def send(self, msg):
        assert len(msg) == 67 and msg[:3] == bytes.fromhex('4c3200')
        assert msg[4:7] == bytes.fromhex('308038') and sum(msg[3:9+msg[8]]) & 255 == msg[9+msg[8]]
        op = msg[7]
        offset = len(self.received)
        if op == 1:
            if self.reject in ('type', 'version'):
                version = 8 if self.reject == 'version' else 7
                model = 32 if self.reject == 'type' else 2
                self.reply = response(1, bytes([version, 3, 0, 0, 0, 0, 0, model]))
            else:
                self.reply = VERSION
            return
        self.commands.append(msg)
        if op == 0x11:
            assert msg[8] == 56 and msg[12] == CHUNK
            assert int.from_bytes(msg[9:12], 'little') == offset
            self.received.extend(msg[13:65])
        if self.reject == 'detach':
            self.reply = response(0xa2, bytes(4))
        else:
            echoed = offset + 52 if self.reject == 'offset' else offset
            code = 2 if op == self.reject else 0
            body = bytes([code, 0]) + echoed.to_bytes(3, 'little') if op == 0x11 else bytes([code])
            self.reply = response(0x91 if op == 0x11 else op, body)

    def read(self):
        return (bytes.fromhex('570039') + self.reply).ljust(68, b'\0')


def execute(bus, app):
    with patch('time.sleep'):
        tool['upload'](bus, app, lambda _: None)


def main():
    app = bytearray(tool['LENGTH'])
    app[200] = 2
    for reject, last in [('type', None), ('version', None), ('detach', 2), (2, 2), (0x11, 0x11),
                         ('offset', 0x11), (4, 4), (6, 6)]:
        bus = Keyboard(reject)
        try:
            execute(bus, app)
        except Failure:
            assert ([m[7] for m in bus.commands] or [None])[-1] == last
        else:
            raise AssertionError(reject)
    # A lost data ACK may repeat the identical block. A lost commit ACK must
    # never result in a second commit or a success report.
    for dropped in (0x11, 6):
        bus = Keyboard()
        real = tool['exchange']
        attempts = []
        def lose_first(bus, op, body, **kwargs):
            if op == dropped:
                attempts.append(body)
                if len(attempts) == 1:
                    raise TimeoutError('lost ACK')
            return real(bus, op, body, **kwargs)
        with patch.dict(tool['upload'].__globals__, exchange=lose_first):
            try:
                execute(bus, app)
            except TimeoutError:
                assert dropped == 6 and len(attempts) == 1
            else:
                assert dropped == 0x11 and attempts[0] == attempts[1]
    bus = Keyboard()
    execute(bus, app)
    assert bus.received[:len(app)] == app and not any(bus.received[len(app):])
    assert len(bus.commands) == 951
    # Invalid checksums and truncated subreports must never acknowledge a write.
    frame = bytes.fromhex('570039') + VERSION
    assert not list(tool['packets'](frame))
    corrupt = bytearray(frame.ljust(68, b'\0'))
    corrupt[len(frame)-1] ^= 1
    assert not list(tool['packets'](corrupt))
    if len(sys.argv) == 1:
        stock_path = SOURCE / 'images/stock.bin'
        custom_path = SOURCE / 'images/custom.bin'
    elif len(sys.argv) == 3:
        stock_path, custom_path = map(Path, sys.argv[1:])
    else:
        sys.exit('usage: folio-firmware.py [stock.bin custom.bin]')
    stock = stock_path.read_bytes()
    for path, golden in [(stock_path, '650f9ad421d2b819be3576617c8393ddffbbb4a5a7ac85918938b3c28e2f4479'),
                         (custom_path, '300ff5c7945c7afa190dcc39a788ae70c9ad4fd804da3ac66f13d23a6ad6e1ba')]:
        app, _ = tool['checked_image'](path, stock)
        bus = Keyboard()
        execute(bus, app)
        # Hash of all transaction bytes produced by the OEM Java builders.
        assert hashlib.sha256(b''.join(bus.commands)).hexdigest() == golden
        assert bus.received[:len(app)] == app
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / 'wrong.bin'
        for pos in (0, tool['MIRROR']+300, tool['START']+200, tool['START']+300):
            damaged = bytearray(stock)
            damaged[pos] ^= 4
            bad.write_bytes(damaged)
            try:
                tool['checked_image'](bad, stock)
            except Failure:
                pass
            else:
                raise AssertionError(pos)
    print('Firmware transport and refusal tests passed.')


if __name__ == '__main__':
    main()
