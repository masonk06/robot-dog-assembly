"""Disarmed P2S tilt calibration and live display over the Pi's SSH session."""
import argparse
from collections import deque
from datetime import datetime
import json
import math
from pathlib import Path
import shlex
import subprocess
import sys
from threading import Thread
import time

import numpy as np
from tilt_filter import TiltFilter

ROOT = Path(__file__).resolve().parents[2]
# Run in memory on the Pi. On-demand queries leave no stream running on disconnect.
READER = r"""
import select, serial, subprocess, sys, time
port = '/dev/ttyACM0'
check = subprocess.run(['fuser', port], capture_output=True)
if check.returncode != 1 or check.stdout.strip() or check.stderr.strip():
    sys.exit('USB busy or unavailable. Close the keyboard and ROS bridge first.')
bus = serial.Serial(port=None, baudrate=115200, exclusive=True, timeout=.1, write_timeout=.2)
bus.dtr = bus.rts = False
bus.port = port
with bus:
    time.sleep(2)
    bus.reset_input_buffer()
    while not select.select([sys.stdin], [], [], 0)[0]:
        start = time.monotonic()
        bus.write(b'IMU\n')
        while True:
            line = bus.readline().decode('ascii', 'replace').strip()
            if line.startswith('IMU,'):
                print(line, flush=True)
                break
            if line.startswith(('ERR,','IMU_ERROR,','LIVE,','ARMED','STOPPED,')):
                sys.exit('Telemetry unavailable: ' + line)
            if time.monotonic() - start > .4:
                sys.exit('No IMU response from ESP32')
        time.sleep(max(0, start + .05 - time.monotonic()))
"""


def parse(line):
    fields = line.strip().split(',')
    if len(fields) != 8 or fields[0] != 'IMU':
        raise ValueError('Unexpected IMU frame')
    stamp = int(fields[1])
    v = np.array(fields[2:], dtype=float)
    if not 0 <= stamp < 2**32 or not np.isfinite(v).all():
        raise ValueError('Invalid sensor data')
    return stamp, v


def interval(a, b):
    return ((b - a) % 2**32) / 1e6


def stationary(samples):
    if len(samples) < 40 or any(not .02 <= interval(a[0], b[0]) <= .15
                                for a, b in zip(samples, samples[1:])):
        raise ValueError('Need 40 continuous samples')
    values = np.stack([v for _, v in samples])
    mean, std = values.mean(axis=0), values.std(axis=0)
    if not 8.8 <= np.linalg.norm(mean[:3]) <= 10.8:
        raise ValueError('Unexpected gravity magnitude. Check scale and mounting')
    if max(std[:3]) > .15 or max(std[3:]) > .025 or np.linalg.norm(mean[3:]) > .15:
        raise ValueError('Motion detected. Hold the chassis still')
    return mean


def unit(v):
    return v / np.linalg.norm(v)


def tilt(a):
    x, y, z = a
    return np.degrees([math.atan2(y, z), math.atan2(-x, math.hypot(y, z))])


def calibration(poses):
    # P2S +X rear, +Y right, +Z up. Nose down raises the rear.
    z = unit(poses['level'][:3])
    directions = []
    for name in ('nose_down', 'left_down'):
        v = unit(poses[name][:3])
        if not .81 <= v @ z <= .99:
            raise ValueError(f'{name} needs a distinct, moderate tilt (aim for 15-25 degrees)')
        directions.append(unit(v - (v @ z) * z))
    x, y = directions
    if np.cross(x, y) @ z < .9:
        raise ValueError('Tilt directions disagree. Check nose and left side, then repeat')
    x = unit(x + np.cross(y, z))
    matrix = np.stack([x, np.cross(z, x), z])
    angles = {name: tilt(matrix @ v[:3]) for name, v in poses.items()}
    for name, axis in [('nose_up', 1), ('right_down', 0)]:
        sign = 1 if axis else -1
        if not 8 <= sign * angles[name][axis] <= 36 or abs(angles[name][1-axis]) > 5:
            raise ValueError(f'{name} failed the independent direction check')
    if np.linalg.norm(angles['level_again']) > 3:
        raise ValueError('Level did not repeat within 3 degrees')
    rates = np.stack([v[3:] for v in poses.values()])
    if np.max(np.ptp(rates, axis=0)) > .025:
        raise ValueError('Gyroscope bias changed between poses')
    return dict(sensor_to_body=matrix.tolist(), gyro_bias_rad_s=rates.mean(axis=0).tolist(),
                angles_deg={k: v.tolist() for k, v in angles.items()},
                means={k: v.tolist() for k, v in poses.items()},
                use='disarmed tilt diagnostics only', absolute_heading=False, accelerometer_calibrated=False)


def capture(buffer, process, name, instruction):
    while True:
        input(f'\n{instruction}. Hold still and press Enter. ')
        buffer.clear()
        end = time.monotonic() + 6
        while len(buffer) < 45 and time.monotonic() < end:
            if process.poll() is not None:
                raise RuntimeError('Pi reader stopped')
            time.sleep(.05)
        samples = buffer.copy()
        samples = list(samples)[-45:]
        if not samples or time.monotonic() - samples[-1][0] > .5:
            raise RuntimeError('No fresh samples. Check the IMU and SSH connection')
        try:
            mean = stationary([(s, v) for _, s, v in samples])
        except ValueError as exc:
            print(exc)
            continue
        print(f'{name} recorded. Acceleration {np.linalg.norm(mean[:3]):.2f} m/s^2.')
        return mean


def display(buffer, process, record):
    received = time.monotonic()
    rotation = np.array(record['sensor_to_body'])
    bias = np.array(record['gyro_bias_rad_s'])
    last = None
    filt = TiltFilter()
    buffer.clear()
    print('Live tilt. Positive roll = left down, positive pitch = nose up. Ctrl+C exits.')
    while process.poll() is None:
        time.sleep(.1)
        if not buffer:
            if time.monotonic() - received > .5:
                print('\rSTALE - no fresh samples' + ' '*70, end='', flush=True)
                last = None
                filt = TiltFilter()
            continue
        if time.monotonic() - buffer[-1][0] > .5:
            print('\rSTALE - waiting for fresh IMU telemetry' + ' '*55, end='', flush=True)
            last = None
            filt = TiltFilter()
            buffer.clear()
            continue
        while buffer:
            received, stamp, v = buffer.popleft()
            dt = interval(last, stamp) if last is not None else .05
            if not .02 <= dt <= .15:
                filt = TiltFilter()
                dt = .05
            last = stamp
            accel, gyro = rotation @ v[:3], rotation @ (v[3:] - bias)
            roll, pitch, _ = filt.update(accel, gyro, dt)
        print(f'\rRoll {roll:+6.1f} deg   Pitch {pitch:+6.1f} deg   Turn {math.degrees(gyro[2]):+6.1f} deg/s   '
              f'Accel {np.linalg.norm(accel):5.2f} m/s^2    ', end='', flush=True)
    raise RuntimeError('IMU reader disconnected')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pi', default='masonkmarsden@luca.local')
    parser.add_argument('--reference', type=Path, help='Reuse a verified capture on the unchanged mount')
    args = parser.parse_args()
    print('Close keyboard control and ROS. Keep the body supported, feet clear, servo power OFF.')
    print('Leave Pi and ESP32 powered. Keep the cutoff accessible. No servo commands.')
    input('When ready, press Enter to connect. ')
    folder = ROOT / 'runs/imu' / datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    folder.mkdir(parents=True)
    print('Recording to', folder)
    buffer = deque(maxlen=120)
    cmd = ['ssh', '-T', '-o', 'ConnectTimeout=8', '--', args.pi, 'python3 -u -c ' + shlex.quote(READER)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    def read():
        with (folder / 'imu.csv').open('x', buffering=1) as out:
            for line in proc.stdout:
                stamp, v = parse(line)
                buffer.append((time.monotonic(), stamp, v))
                out.write(line)
    reader = Thread(target=read, daemon=True)
    reader.start()
    try:
        while not buffer and proc.poll() is None and reader.is_alive():
            time.sleep(.1)
        if not buffer:
            raise RuntimeError('No IMU samples. Check the connection and message above')
        print('IMU responding. Acceleration magnitude %.2f m/s^2' % np.linalg.norm(buffer[-1][2][:3]))
        if args.reference:
            record = json.loads(args.reference.read_text())
            test = capture(buffer, proc, 'level', 'Level the chassis')
            if np.linalg.norm(tilt(np.array(record['sensor_to_body']) @ test[:3])) > 3:
                raise ValueError('Mount or level changed. Repeat calibration')
            record['gyro_bias_rad_s'] = test[3:].tolist()
        else:
            instructions = [('level', 'Level the chassis on a stable support'),
                            ('nose_down', 'Lower the nose 15-25 degrees, keeping sides even'),
                            ('left_down', 'Lower Luca’s left side 15-25 degrees, keeping nose level'),
                            ('nose_up', 'Raise the nose 15-25 degrees, keeping sides even'),
                            ('right_down', 'Lower Luca’s right side 15-25 degrees, keeping nose level'),
                            ('level_again', 'Return the chassis to level')]
            while True:
                poses = {name: capture(buffer, proc, name, msg) for name, msg in instructions}
                try:
                    record = calibration(poses)
                    break
                except ValueError as exc:
                    print(exc, 'Repeat the poses or press Ctrl+C to exit.')
        (folder / 'reference.json').write_text(json.dumps(record, indent=2) + '\n')
        print('Reference saved. Tilt diagnostics only. Heading and position unavailable.')
        display(buffer, proc, record)
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait()
        reader.join(timeout=1)
        proc.stdout.close()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('\nStopped.')
    except (RuntimeError, ValueError, OSError, EOFError) as exc:
        sys.exit(str(exc))
