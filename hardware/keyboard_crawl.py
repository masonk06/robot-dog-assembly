"""Use a Windows keyboard to drive Luca's Pi-side supported crawl over SSH."""
import argparse
import ctypes
import hashlib
import json
import secrets
import select
import socket
import time
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
import shlex
import subprocess
import sys
from threading import Event, Thread
import tkinter as tk
from tkinter import ttk
from keyboard_crawl_pi import packet, unpack


class KeyDatagrams:
    def __init__(self, host, port):
        self.secret = secrets.token_bytes(32)
        self.sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.connect((host, int(port)))
        self.sock.setblocking(False)
        self.last_hello = 0.
        self.last_seq = self.revision = 0
        self.previous = "idle"
        self.release_polls = 0
        self.require_release = False
        self.retry = None
        self.last_poll = None
        self.last_tick = None
        self.worst_tick = 0.
        self.worst_gap = 0.
        self.skipped = 0

    def pump(self, key):
        now = time.perf_counter()
        if self.last_tick is not None:
            self.worst_tick = max(self.worst_tick, now - self.last_tick)
        self.last_tick = now
        if self.previous in ("w", "a", "s", "d") and key != self.previous:
            self.release_polls = 2
        if self.release_polls or self.require_release:
            self.require_release = key != "idle"
            key = "idle"
        if key != self.previous:
            self.revision += 1
            self.previous = key
            self.retry = None
        if self.retry and now >= self.retry[0]:
            # Repeat an unchanged reply once. Same sequence, same expiry on the Pi.
            if now - self.retry[0] < .025:
                self.sock.send(self.retry[1])
            self.retry = None
        if not self.last_seq and now - self.last_hello >= .1:
            self.sock.send(packet(self.secret, "hello"))
            self.last_hello = now
        for _ in range(16):
            try:
                fields = unpack(self.secret, self.sock.recv(256)).split()
            except BlockingIOError:
                return
            if len(fields) != 2 or fields[0] != "poll":
                continue
            seq = int(fields[1])
            if seq > self.last_seq:
                if self.last_poll is not None:
                    self.worst_gap = max(self.worst_gap, now - self.last_poll)
                    self.skipped += seq - self.last_seq - 1
                self.last_poll = now
                self.last_seq = seq
                reply = packet(self.secret, f"key {seq} {self.revision} {key}")
                self.sock.send(reply)
                self.retry = (now + .012, reply)
                if self.release_polls:
                    self.release_polls -= 1

    def serve(self, sample, stop, messages):
        try:
            while not stop.is_set():
                self.pump(sample())
                select.select([self.sock], [], [], .005)
        except (ValueError, OSError) as error:
            messages.put(error)

    def timing(self):
        return (f"PC input: max poll gap {1000*self.worst_gap:.1f} ms, "
                f"max input loop gap {1000*self.worst_tick:.1f} ms, "
                f"skipped poll numbers {self.skipped}, last key {self.previous}, "
                f"revision {self.revision}")


REMOTE_START = """import json, sys
from pathlib import Path
worker = Path('hardware/keyboard_crawl_pi.py').resolve()
sys.path.insert(0, str(worker.parent))
print('WORKER?', flush=True)
source = json.loads(sys.stdin.readline())
exec(compile(source, str(worker), 'exec'), {'__name__': '__main__', '__file__': str(worker)})
"""


def worker_source():
    # One JSON line keeps the remaining SSH input available for keyboard replies.
    return json.dumps(Path(__file__).with_name("keyboard_crawl_pi.py").read_text(encoding="utf-8-sig"))


# Stage alongside the Pi's existing worker so imports and calibration paths are
# identical. Publish only a verified file under a new, content-specific name.
INSTALL = """import hashlib, os, subprocess, sys, tempfile
from pathlib import Path
digest = sys.argv[1]
data = sys.stdin.buffer.read()
if hashlib.sha256(data).hexdigest() != digest:
    sys.exit('Upload incomplete. No worker installed.')
target = Path('hardware') / ('keyboard_crawl_' + digest + '.py')
with tempfile.NamedTemporaryFile(dir=target.parent, suffix='.py', delete=False) as tmp:
    staged = Path(tmp.name)
try:
    staged.write_bytes(data)
    subprocess.run([sys.executable, str(staged), '--stroke-mm', '36', '--check'], check=True)
    if not target.exists():
        os.link(staged, target)
    if target.read_bytes() != data:
        sys.exit('Installed file differs. Existing copy left untouched.')
    print('Installed and verified', target)
finally:
    staged.unlink()
"""


def installed_worker(digest):
    return f"hardware/keyboard_crawl_{digest}.py"


def run_window(command, supported, stroke_mm):
    source = worker_source() if command[0] == "ssh" else None
    root = tk.Tk()
    root.title("Luca keyboard control")
    panel = ttk.Frame(root, padding=24)
    panel.pack()
    ttk.Label(panel, text="Supported hardware" if supported else "Model preview",
              font=("Segoe UI", 16)).pack()
    lift = {36: 15, 38: 9}.get(stroke_mm, 5)
    seconds = {36: 1.6, 38: 1.6, 16: 4}.get(stroke_mm, 6)
    ttk.Label(panel, text=f"W / S   {stroke_mm} mm stroke   |   {lift} mm lift   |   {seconds} s cycle",
              padding=10).pack()
    pad = ttk.Frame(panel)
    pad.pack(pady=8)
    tiles = {}
    for key, label, row, col in [("w", "Forward", 0, 1), ("a", "Left", 1, 0),
                                 ("s", "Back", 1, 1), ("d", "Right", 1, 2)]:
        tile = tk.Label(pad, text=f"{key.upper()}\n{label}", width=10, height=3,
                        font=("Segoe UI", 12, "bold"), bg="#25364a", fg="white")
        tile.grid(row=row, column=col, padx=3, pady=3)
        tiles[key] = tile
    highlighted = "idle"
    def highlight(key):
        nonlocal highlighted
        if key != highlighted:
            for name, tile in tiles.items():
                tile.configure(bg="#007763" if key == name else "#25364a")
            highlighted = key

    ttk.Label(panel, text="Hold one key to move. Release or press Space to stop.\n"
                          "After a timeout, release all keys and press R. Esc exits.", justify="center",
              padding=10).pack()
    state = tk.StringVar(value="Connecting… Check the terminal for an SSH prompt.")
    tk.Label(panel, textvariable=state, width=52, height=3, wraplength=390,
             font=("Segoe UI", 10)).pack()

    # Sample the actual Windows key state. OS repeat rate and missed Tk key-up
    # events cannot keep a movement command alive.
    user32 = ctypes.windll.user32
    get_foreground = user32.GetForegroundWindow
    get_foreground.restype = ctypes.c_void_p
    get_ancestor = user32.GetAncestor
    get_ancestor.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    get_ancestor.restype = ctypes.c_void_p
    def down(vk):
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    folder = Path(__file__).resolve().parents[1] / "runs" / "keyboard"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / datetime.now().strftime("%Y%m%d-%H%M%S-%f.log")
    print(f"Controller log: {path}", flush=True)
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                               errors="replace", bufsize=1)
    messages = Queue()
    def read_output():
        try:
            for line in process.stdout:
                messages.put(line.strip())
        finally:
            messages.put(None)
    reader = Thread(target=read_output, daemon=True)
    reader.start()
    def record(message):
        try:
            with path.open("a", encoding="utf-8") as stream:
                print(datetime.now().isoformat(timespec="milliseconds"), message, file=stream)
        except OSError as error:
            print(f"Log unavailable: {error}", file=sys.stderr)
    record(f"{'Supported' if supported else 'Preview'} {stroke_mm} mm via {command[0]}")

    closing = False
    stop_input = Event()
    input_thread = None
    heartbeat = time.perf_counter()
    hwnd = None
    inhibited = True
    def inhibit(_event=None):
        nonlocal inhibited
        inhibited = True
        highlight("idle")

    def close(_event=None):
        nonlocal closing
        if process.poll() is not None:
            root.destroy()
        elif not closing:
            closing = True
            stop_input.set()
            record("Window close requested")
            inhibit()
            state.set("Stopping…")
            process.stdin.close()  # EOF also stops a Pi waiting for a reply
            root.after(6000, root.destroy)

    def requested_key():
        nonlocal inhibited
        keys = [key for key in "wasd" if down(ord(key.upper()))]
        if (stop_input.is_set() or time.perf_counter() - heartbeat > .15
                or get_foreground() != hwnd or down(0x20) or len(keys) > 1):
            inhibited = True
        elif down(ord("R")):
            if not inhibited and not keys:
                return "reset"
            inhibited = True
        elif not keys:
            inhibited = False
        return keys[0] if keys and not inhibited else "idle"

    last_status = ""
    link = None
    def pump():
        nonlocal last_status, source, link, input_thread, heartbeat, hwnd
        try:
            heartbeat = time.perf_counter()
            hwnd = get_ancestor(root.winfo_id(), 2)
            if link and not closing:
                highlight(link.previous)
            while True:
                line = messages.get_nowait()
                if isinstance(line, Exception):
                    raise line
                if line is None:
                    stop_input.set()
                    inhibit()
                    if closing:
                        root.destroy()
                    else:
                        state.set("Disconnected. " + last_status)
                    return
                if line == "WORKER?" and source is not None and not closing:
                    state.set("Connected. Loading the controller from this PC…")
                    process.stdin.write(source + "\n")
                    process.stdin.flush()
                    source = None
                    record("Sent current keyboard worker over SSH")
                elif line.startswith("UDP? ") and not closing and link is None:
                    _, host, port = line.split()
                    link = KeyDatagrams(host, port)
                    process.stdin.write(link.secret.hex() + "\n")
                    process.stdin.flush()
                    input_thread = Thread(target=link.serve, args=(requested_key, stop_input, messages),
                                          daemon=True)
                    input_thread.start()
                    record("Negotiating authenticated LAN keyboard input")
                elif line.startswith("KEY? "):
                    if not closing:
                        token = line.split()[1]
                        key = requested_key()
                        highlight(key)
                        process.stdin.write(f"{token} {key}\n")
                        process.stdin.flush()
                elif line:
                    last_status = line
                    if link and ("timed out" in line or line.startswith(("Gait ", "Keyboard gap"))):
                        record(link.timing())
                    record(line)
                    state.set(line)
                    print(line, flush=True)
        except Empty:
            pass
        except (OSError, ValueError) as error:
            record(f"Keyboard connection closed. {error}")
            state.set(f"Keyboard connection closed. {error}")
            close()
            return
        root.after(5, pump)

    root.bind("<FocusOut>", inhibit)
    root.bind("<KeyPress-space>", inhibit)
    root.bind("<Escape>", close)
    root.protocol("WM_DELETE_WINDOW", close)
    try:
        root.after(0, pump)
        root.mainloop()
    finally:
        stop_input.set()
        if input_thread:
            input_thread.join(timeout=1)
        if link:
            link.sock.close()
        if not process.stdin.closed:
            process.stdin.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait()
        reader.join(timeout=1)
        while not messages.empty():
            line = messages.get_nowait()
            if isinstance(line, str) and line and not line.startswith("KEY? "):
                record(line)
                print(line, flush=True)
        record(f"Process exit code {process.returncode}")
        process.stdout.close()
    return process.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    host = parser.add_mutually_exclusive_group(required=True)
    host.add_argument("--pi", help="SSH destination, e.g. masonkmarsden@10.0.0.69")
    host.add_argument("--local-preview", action="store_true", help="Try the controls on this PC")
    parser.add_argument("--stroke-mm", type=int, choices=(8, 12, 16, 36, 38), default=16,
                        help="Forward and reverse stroke in mm (38 preview only, 36 high step, 16 at 4 s, 8 or 12 at 6 s)")
    parser.add_argument("--pi-dir", default="robot-dog-assembly", help="Repository path on Pi, relative to home or absolute")
    parser.add_argument("--ssh-only", action="store_true", help="Use only the original SSH keyboard link")
    install = parser.add_mutually_exclusive_group()
    install.add_argument("--upload", action="store_true", help="Install and check the Pi worker without motion")
    install.add_argument("--installed", action="store_true", help="Run the matching uploaded worker")
    parser.add_argument("--supported", action="store_true",
                        help="I verified all 12 mirror directions and limits; Luca is supported with the cutoff in reach")
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Launch the keyboard window on a Windows computer")
    if (args.upload or args.installed) and not args.pi:
        parser.error("Upload and installed modes require --pi")
    if args.upload and args.supported:
        parser.error("Upload is offline only")
    if args.supported and args.stroke_mm == 38:
        parser.error("38 mm is a simulation preview only")
    if args.local_preview and args.supported:
        parser.error("Supported mode requires --pi")
    if args.local_preview:
        command = [sys.executable, "-u", str(Path(__file__).with_name("keyboard_crawl_pi.py"))]
        command.extend(["--stroke-mm", str(args.stroke_mm), "--gait-hz", "100"])
    else:
        ssh = ["ssh", "-T", "-o", "ConnectTimeout=8", "--", args.pi]
        remote = f"cd {shlex.quote(args.pi_dir)} && exec python3 -u "
        if args.upload or args.installed:
            data = Path(__file__).with_name("keyboard_crawl_pi.py").read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if args.upload:
                result = subprocess.run(ssh + [remote + f"-c {shlex.quote(INSTALL)} {digest}"], input=data)
                sys.exit(result.returncode)
            remote += installed_worker(digest)
        else:
            remote += f"-c {shlex.quote(REMOTE_START)}"
        remote += f" --stroke-mm {args.stroke_mm} --gait-hz 100"
        if not args.ssh_only:
            remote += " --udp"
        if args.supported:
            remote += " --supported"
        command = ssh + [remote]
    sys.exit(run_window(command, args.supported, args.stroke_mm))


if __name__ == "__main__":
    main()
