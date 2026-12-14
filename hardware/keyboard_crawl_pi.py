"""Pi end of the SSH keyboard controller. Default mode previews model angles."""
import argparse
import csv
import hmac
import json
import os
import socket
import math
from pathlib import Path
from queue import Empty, Queue
import secrets
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "simulation/p2s_crawl"))
from generate_ik_crawl import LEGS, foot_target, leg_phase
from generate_ik_diagnostic import JOINTS, NEUTRAL_FOOT, inverse_kinematics, smoothstep
from prepare_supported_gait import prepare

KEY_HZ = 20
HZ = 100
CYCLE = 6 * HZ  # sideways and previous longitudinal profiles
LEASE = 0.25
# In P2S body coordinates, the nose is -X and the left side is -Y.
AXES = {"w": (1, 0), "s": (-1, 0), "a": (0, 1), "d": (0, -1)}
NAMES = {"w": "Forward", "s": "Back", "a": "Left", "d": "Right"}
PITCH_BELOW_ROLL = 0.013000002  # active XML upper-link origin, metres


def cycle(key, stroke_mm=16):
    if stroke_mm not in (8, 12, 16, 36, 38):
        raise ValueError("Choose an 8, 12, 16, 36 or 38 mm stroke")
    along, lateral = AXES[key]
    if along and stroke_mm in (36, 38):
        high_step = stroke_mm == 36
        # Standard-library equivalent of benchmark_ground.cycle, also mirrored for S.
        rows = []
        count = round(1.6 * HZ)
        for i in range(count):
            roll = -.10 * math.cos(2 * math.pi * (i / count + .08)) if high_step else 0.
            row = {"time_seconds": i / HZ}
            for leg in LEGS:
                p = leg_phase(leg, i / count)
                x, z = NEUTRAL_FOOT
                z -= .005 if high_step else .008
                if p < .25:
                    x += along * stroke_mm / 1000 * (.5 - smoothstep(4 * p))
                    if high_step:
                        z += .015 * min(8 * p, 2 - 8 * p)
                    else:
                        z += .009 * math.sin(4 * math.pi * p) ** 2
                else:
                    x += along * stroke_mm / 1000 * ((p - .25) / .75 - .5)
                hip, knee = inverse_kinematics(x, z)
                if high_step and not all(abs(q) <= .30 for q in (roll, hip, knee)):
                    raise ValueError("High step exceeds the diagnostic joint envelope")
                row.update({f"{leg}_hip_roll": roll, f"{leg}_hip_pitch": hip,
                            f"{leg}_knee_pitch": knee})
            rows.append(row)
        return rows
    samples = 4 * HZ if along and stroke_mm == 16 else CYCLE
    stroke = stroke_mm / 1000 if along else 0.008
    x0, _ = NEUTRAL_FOOT
    rows = []
    for index in range(samples):
        row = {"time_seconds": index / HZ}
        for leg in LEGS:
            x, z = foot_target(leg_phase(leg, index / samples), stroke, 0.005)
            travel = x - x0
            y = lateral * travel
            depth = PITCH_BELOW_ROLL - z
            roll = math.atan2(y, depth)
            hip, knee = inverse_kinematics(x0 + along * travel,
                                            PITCH_BELOW_ROLL - math.hypot(y, depth))
            row.update({f"{leg}_hip_roll": roll, f"{leg}_hip_pitch": hip,
                        f"{leg}_knee_pitch": knee})
        if any(not abs(row[joint]) <= 0.30 for joint in JOINTS):
            raise ValueError("Reference exceeds the diagnostic joint envelope")
        rows.append(row)
    return rows


def hardware_plans(models):
    folder = ROOT / "hardware/calibrations"
    def load(name):
        return json.loads((folder / name).read_text())

    zeros = load("zero-points-current.json")
    signs = load("manual-physical-directions-20261028.json")
    limits = load("current-frame-limits-20261029.json")["joints"]
    for record in (zeros["joints"], signs["joints"], limits):
        if set(record) != set(JOINTS) or {v["id"] for v in record.values()} != set(range(1, 13)):
            raise ValueError("Calibration must cover the twelve P2S joints and IDs")
        if any(record[j]["id"] != zeros["joints"][j]["id"] for j in JOINTS):
            raise ValueError("Joint IDs disagree between calibration records")
    bounds = {v["id"]: (v["minimum_ticks"] + 15, v["maximum_ticks"] - 15)
              for v in limits.values()}
    plans = {}
    with TemporaryDirectory() as temp:
        # Use the same unclamped converter as the supported CSV replay tools.
        path = Path(temp) / "reference.csv"
        for key, rows in models.items():
            with path.open("w", newline="") as stream:
                writer = csv.DictWriter(stream, ("time_seconds", *JOINTS))
                writer.writeheader()
                writer.writerows(rows)
            ticks = prepare(path, zeros, signs, limits, margin=15)
            frames = [tuple(row[str(s)] for s in range(1, 13)) for row in ticks]
            for i, frame in enumerate(frames):
                if any(abs(a - b) > 20 for a, b in zip(frame, frames[i - 1])):
                    raise ValueError("Reference exceeds receiver frame delta")
            plans[key] = frames
    return plans, bounds


def status(message):
    print(message, file=sys.stderr, flush=True)


class Receiver:
    def __init__(self, port, bounds):
        self.port = port
        self.bounds = bounds
        self.needs_stop = False
        self.live_ids = set()
        self.live_count = 0

    def exchange(self, command, expected, timeout=0.25):
        self.port.write((command + "\n").encode("ascii"))
        deadline = time.perf_counter() + timeout
        starts = {}
        while time.perf_counter() < deadline:
            msg = self.port.readline().decode("ascii").strip()
            if msg.startswith("LIVE,") and command.startswith("FRAME,"):
                self.live_ids.add(int(msg.split(",")[1]))
                self.live_count += 1
            if msg == expected:
                if command.startswith("FRAME,") and time.perf_counter() >= deadline:
                    raise TimeoutError("Late FRAME acknowledgment")
                return starts
            if msg.startswith("STARTPOS,") and command == "ARM":
                _, sid, ticks = msg.split(",")
                starts[int(sid)] = int(ticks)
            if msg.startswith(("ERR,", "STOPPED,", "READ_ERROR,", "IMU_ERROR,")):
                # STOP may first read the fault that triggered cleanup.
                if command != "STOP" or msg == "STOPPED,RELEASE_UNCONFIRMED":
                    raise RuntimeError(msg)
                status(msg)
        raise TimeoutError(f"Receiver did not acknowledge {command.split(',')[0]}")

    def configure(self):
        self.exchange("READ", "READ_DONE", 2)
        for sid, (low, high) in sorted(self.bounds.items()):
            self.exchange(f"LIMIT,{sid},{low},{high}", f"OK,LIMIT,{sid}")

    def arm(self):
        self.live_ids.clear()
        self.live_count = 0
        self.needs_stop = True
        starts = self.exchange("ARM", "ARMED", 2)
        if starts.keys() != self.bounds.keys() or any(
                not low <= starts[sid] <= high for sid, (low, high) in self.bounds.items()):
            raise RuntimeError("Invalid measured start positions")
        return tuple(starts[sid] for sid in sorted(starts))

    def frame(self, values):
        self.exchange("FRAME," + ",".join(map(str, values)), "OK,FRAME", .05)

    def stop(self):
        if self.needs_stop:
            try:
                self.exchange("STOP", "STOPPED,RELEASE_VERIFIED", 3)
            except Exception:
                status("Torque release unconfirmed. Use the physical cutoff.")
                raise
            self.needs_stop = False
            status("Torque release verified.")
            status(f"Feedback during motion: {self.live_count} reports from {len(self.live_ids)}/12 servos")


class LatePoll(TimeoutError):
    """Only a missed keyboard deadline can enter the stopped reset state."""


def serve(plans, poll_key, receiver=None):
    active = None
    ready = False
    locked = False
    # perf_counter also provides sub-10 ms resolution on Windows Python 3.12.
    deadline = time.perf_counter()
    def report():
        if count >= 2:
            rate = (count - 1) / max(last - first, 1e-9)
            status(f"Gait {rate:.1f} Hz | {count} frames | longest gap {gap*1000:.1f} ms")
    try:
        while True:
            time.sleep(max(0, deadline - time.perf_counter()))
            start = time.perf_counter()
            # Stay on the local clock. Never skip poses or burst after a stall.
            deadline = max(deadline + 1 / HZ, start + .8 / HZ)
            try:
                key = poll_key()
            except LatePoll:
                if receiver:
                    receiver.stop()
                if not active and not locked and isinstance(poll_key, DatagramLink):
                    ready = False
                    status("Keyboard gap while idle. Release all keys to continue.")
                    continue
                if active:
                    report()
                active = None
                ready = False
                if not locked:
                    status("Keyboard link timed out. Stopped. Release all keys, then press R to reset.")
                locked = True
                continue
            if key is None:  # Awaiting a fresh sample after startup or ARM.
                continue
            if locked and key != "quit":
                if key == "reset" and ready:
                    locked = False
                    status("Reset complete. Release R before choosing a direction.")
                ready = key == "idle"
                continue
            if active and key != active:
                if receiver:
                    receiver.stop()
                report()
                active = None
                ready = False
                status("Stopped")
            if key == "quit":
                return
            if key == "reset":
                ready = False
            elif key == "idle":
                ready = True
            elif key in AXES and ready:
                if active is None:
                    active = key
                    index = 0
                    count = 0
                    gap = 0.
                    current = receiver.arm() if receiver else None
                    if receiver and isinstance(poll_key, KeyboardLink):
                        poll_key.require_fresh()
                    next_step = 0.0
                    status(NAMES[key] + (" | approaching start pose" if receiver else " | preview"))
                    # Poll again after ARM before moving any joint.
                elif current is not None and current != plans[key][0]:
                    if start >= next_step:
                        current = tuple(a + max(-4, min(4, b - a))
                                        for a, b in zip(current, plans[key][0]))
                        next_step = start + 0.25
                    receiver.frame(current)
                else:
                    current = None
                    if receiver:
                        receiver.frame(plans[key][index])
                    if count:
                        gap = max(gap, start - last)
                    else:
                        first = start
                    last = start
                    count += 1
                    samples = len(plans[key])
                    if index % (samples // len(LEGS)) == 0:
                        swing_leg = LEGS[index // (samples // len(LEGS))].replace("_", " ")
                        status(f"{NAMES[key]} | {swing_leg} swing")
                    index = (index + 1) % samples
            elif key not in AXES:
                raise ValueError("Invalid keyboard command")
    finally:
        if receiver:
            receiver.stop()


class KeyboardLink:
    """Nonblocking 20 Hz challenges. Never extend a key past its original lease."""

    def __init__(self, replies):
        self.replies = replies
        self.token = None
        self.next_request = 0.
        self.sent = 0.
        self.expiry = None
        self.key = None
        self.fresh_after = 0.
        self.drain_until = None

    def require_fresh(self):
        self.fresh_after = time.perf_counter()
        self.key = None

    def __call__(self):
        now = time.perf_counter()
        if self.drain_until is not None and now >= self.drain_until:
            raise TimeoutError("Keyboard link timed out while stopped")
        if self.expiry is not None and now >= self.expiry:
            self.key = self.expiry = None
            if self.token is not None:
                self.drain_until = now + 2
            raise LatePoll()
        try:
            line = self.replies.get_nowait()
        except Empty:
            pass
        else:
            if line is None:
                return "quit"
            fields = line.split()
            if len(fields) != 2 or fields[0] != self.token:
                raise RuntimeError("Stale keyboard reply")
            self.token = None
            if self.drain_until is not None:
                self.drain_until = None  # Discard late input, even a reset.
            elif self.sent >= self.fresh_after or fields[1] not in AXES:
                self.key = fields[1]
                self.expiry = self.sent + LEASE
        if self.token is None and now + .002 >= self.next_request:
            self.token = secrets.token_hex(8)
            self.sent = now
            if not self.next_request or now - self.next_request >= 1 / KEY_HZ:
                self.next_request = now
            self.next_request = max(self.next_request + 1 / KEY_HZ, now + .8 / KEY_HZ)
            if self.expiry is None:
                self.expiry = now + LEASE
            print("KEY?", self.token, flush=True)
        return self.key


def packet(secret, message):
    data = message.encode("ascii")
    return hmac.digest(secret, data, "sha256") + data


def unpack(secret, data):
    if not hmac.compare_digest(data[:32], hmac.digest(secret, data[32:], "sha256")):
        return ""
    return data[32:].decode("ascii")


class DatagramLink(KeyboardLink):
    """Each challenge stands alone. A lost packet never blocks later input."""

    def __init__(self, replies, sock, secret):
        super().__init__(replies)
        self.sock = sock
        self.secret = secret
        self.pending = {}
        self.sequence = self.accepted = 0
        self.revision = None
        self.last_key = None
        self.missed = 0
        self.last_ok = time.perf_counter()
        self.connected = False

    def __call__(self):
        now = time.perf_counter()
        if not self.replies.empty():  # SSH EOF or unexpected control input
            return "quit"
        if now - self.last_ok > 4:
            raise TimeoutError("No authenticated keyboard reply for 4 s. Check the LAN or use --ssh-only.")
        if self.expiry is not None and now >= self.expiry:
            self.pending.clear()
            self.key = self.expiry = None
            raise LatePoll()
        if now + .002 >= self.next_request:
            if now - self.next_request >= 1 / KEY_HZ:
                self.next_request = now
            self.next_request = max(self.next_request + 1 / KEY_HZ, now + .8 / KEY_HZ)
            self.sequence += 1
            self.pending[self.sequence] = now
            self.sock.send(packet(self.secret, f"poll {self.sequence}"))
        for seq, sent in list(self.pending.items()):
            if now - sent >= LEASE:
                del self.pending[seq]
                self.missed += 1
        for _ in range(16):
            try:
                fields = unpack(self.secret, self.sock.recv(256)).split()
            except BlockingIOError:
                break
            if len(fields) != 4 or fields[0] != "key":
                continue
            seq, revision, key = int(fields[1]), int(fields[2]), fields[3]
            sent = self.pending.pop(seq, None)
            if sent is None or seq <= self.accepted or sent < self.fresh_after:
                continue
            if key not in (*AXES, "idle", "reset", "quit"):
                raise ValueError("Invalid key")
            self.accepted = seq
            self.last_ok = now
            if not self.connected:
                self.connected = True
                status("Keyboard connected. Release all keys before moving.")
            # A missed release between identical direction samples must still stop.
            if self.last_key in AXES and key == self.last_key and revision != self.revision:
                self.key = self.expiry = None
                self.last_key = None
                self.pending.clear()
                raise LatePoll()
            self.revision = revision
            self.last_key = key
            self.key = key
            self.expiry = sent + LEASE
            if key not in AXES:
                break
        return self.key


def datagram_socket():
    client, _, server, _ = os.environ["SSH_CONNECTION"].split()
    sock = socket.socket(socket.AF_INET6 if ":" in server else socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((server, 0))
    print("UDP?", server, sock.getsockname()[1], flush=True)
    secret = bytes.fromhex(sys.stdin.readline().strip())
    if len(secret) != 32:
        raise ValueError("Missing keyboard session key")
    deadline = time.perf_counter() + 4
    while time.perf_counter() < deadline:
        sock.settimeout(max(.001, deadline - time.perf_counter()))
        try:
            data, peer = sock.recvfrom(256)
        except socket.timeout:
            break
        if peer[0] == client and unpack(secret, data) == "hello":
            sock.connect(peer)
            sock.setblocking(False)
            return sock, secret
    sock.close()
    raise TimeoutError("Keyboard UDP unavailable. Check LAN access or use --ssh-only.")


def keyboard_link(udp=False):
    if udp:
        sock, secret = datagram_socket()
    replies = Queue(maxsize=1)

    def reader():
        try:
            for line in sys.stdin:
                replies.put(line.strip())
        finally:
            replies.put(None)

    Thread(target=reader, daemon=True).start()
    return DatagramLink(replies, sock, secret) if udp else KeyboardLink(replies)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--supported", action="store_true", help="Enable supported hardware mode")
    parser.add_argument("--check", action="store_true", help="Validate saved limits and exit without USB")
    parser.add_argument("--udp", action="store_true")
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--gait-hz", type=int, choices=(HZ,), default=HZ,
                        help="Confirm this worker supports the requested gait rate")
    parser.add_argument("--stroke-mm", type=int, choices=(8, 12, 16, 36, 38), default=16)
    args = parser.parse_args()
    if args.check and args.supported:
        parser.error("Choose either --check or --supported")
    if args.supported and args.stroke_mm == 38:
        parser.error("38 mm is a simulation preview only")
    models = {key: cycle(key, args.stroke_mm) for key in AXES}
    plans, bounds = hardware_plans(models)
    if args.check:
        print(f"Verified {args.stroke_mm} mm stroke, {HZ} Hz, four directions, 12 joint limits. USB untouched.")
        return
    poll = keyboard_link(args.udp)
    if not args.supported:
        status("Preview ready. Limits checked. Keyboard 20 Hz / gait 100 Hz.")
        timer = None
        if sys.platform == "win32":
            import ctypes
            dll = ctypes.WinDLL("winmm")
            if dll.timeBeginPeriod(1) == 0:
                timer = dll
        try:
            serve(models, poll)
        finally:
            if timer is not None:
                timer.timeEndPeriod(1)
        return
    import serial
    bus = serial.Serial(port=None, baudrate=115200, exclusive=True, timeout=.025, write_timeout=.1)
    bus.dtr = bus.rts = False
    bus.port = args.port
    with bus:
        time.sleep(2)  # allow for a USB-triggered ESP32 reboot
        receiver = Receiver(bus, bounds)
        receiver.configure()
        status("Supported mode ready. Torque off. Keyboard 20 Hz / gait 100 Hz.")
        serve(plans, poll, receiver)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, EOFError) as error:
        sys.exit(str(error))
