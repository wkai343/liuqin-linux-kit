#!/usr/bin/env python3
"""Check GT9764 power and autofocus across two PipeWire preview sessions on liuqin."""
import json
from pathlib import Path
import subprocess
import time

import gi
gi.require_version('Gst', '1.0')
from gi.repository import Gst


def camera_sources():
    graph = json.loads(subprocess.check_output(['pw-dump'], timeout=5))
    return {props['api.libcamera.location']: str(props['object.serial'])
            for obj in graph if obj['type'] == 'PipeWire:Interface:Node'
            for props in [obj['info']['props']]
            if props.get('media.class') == 'Video/Source' and 'api.libcamera.location' in props}


def wireplumber_pid():
    return int(subprocess.check_output(
        ['systemctl', '--user', 'show', '-p', 'MainPID', '--value', 'wireplumber.service']))


def check_idle(status, node, sources, pid):
    deadline = time.monotonic() + 15
    while status.read_text().strip() != 'suspended':
        if time.monotonic() >= deadline:
            subprocess.run(['fuser', '-v', node])
            raise RuntimeError('GT9764 did not autosuspend after preview stopped')
        time.sleep(0.1)
    holders = subprocess.run(['fuser', node], capture_output=True, text=True)
    if str(pid) in holders.stdout.split():
        raise RuntimeError('WirePlumber kept the idle lens open')
    if wireplumber_pid() != pid or camera_sources() != sources:
        raise RuntimeError('WirePlumber or the enumerated camera sources changed')
    print('idle: GT9764 suspended, both cameras enumerated', flush=True)


def preview(source, status, node, pid):
    pipeline = Gst.parse_launch('pipewiresrc name=camera ! '
                                'video/x-raw,format=NV12,width=4080,height=3060,framerate=30/1 ! '
                                'appsink name=frames max-buffers=1 drop=true sync=false')
    pipeline.get_by_name('camera').set_property('target-object', source)
    sink = pipeline.get_by_name('frames')
    try:
        pipeline.set_state(Gst.State.PLAYING)
        if not sink.emit('try-pull-sample', 12 * Gst.SECOND):
            raise RuntimeError('preview delivered no frame')
        holders = subprocess.run(['fuser', node], check=True, capture_output=True, text=True)
        if str(pid) not in holders.stdout.split() or status.read_text().strip() != 'active':
            raise RuntimeError('preview did not open the lens in WirePlumber')

        subprocess.run(['/usr/libexec/kamoso-liuqin-focus', 'tap', '0.5', '0.5'], check=True)
        positions = set()
        deadline = time.monotonic() + 12
        while len(positions) < 3 and time.monotonic() < deadline:
            output = subprocess.check_output(['v4l2-ctl', '-d', node, '-C', 'focus_absolute'], text=True)
            positions.add(int(output.split(':')[-1]))
            time.sleep(0.08)
        if len(positions) < 3:
            raise RuntimeError(f'autofocus did not scan: {positions}')
        print(f'preview: frames received, autofocus DACs {sorted(positions)}', flush=True)
    finally:
        pipeline.set_state(Gst.State.NULL)


def main():
    Gst.init(None)
    lens, = (p for p in Path('/sys/class/video4linux').glob('v4l-subdev*')
             if (p / 'name').read_text().startswith('gt9764 '))
    status = lens / 'device/power/runtime_status'
    node = '/dev/' + lens.name
    sources = camera_sources()
    pid = wireplumber_pid()
    if not pid or not {'front', 'back'} <= sources.keys():
        raise RuntimeError('both WirePlumber camera sources must be available')
    check_idle(status, node, sources, pid)
    for _ in range(2):
        preview(sources['back'], status, node, pid)
        check_idle(status, node, sources, pid)


if __name__ == '__main__':
    main()
