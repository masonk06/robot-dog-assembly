"""Prepare and optionally replay the earlier-chassis four-beat IK gait on Luca.

The swing timing and foot path match simulation/mujoco/view_dog_walk.py.  The
pitch angles are solved again for the active P2S geometry and converted with
the current zero, direction, and limit records.  This program does not open a
serial port unless --execute is supplied.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import datetime
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "simulation" / "p2s_crawl"))
from generate_ik_diagnostic import JOINTS, NEUTRAL_FOOT, inverse_kinematics, smoothstep
from prepare_supported_gait import prepare


LEGS = ("rear_left", "front_left", "rear_right", "front_right")
SWING_START = {"rear_left": 0.00, "front_left": 0.12, "rear_right": 0.50, "front_right": 0.62}
SWING_FRACTION = 0.20


def leg_phase(leg: str, phase: float) -> float:
    return (phase - SWING_START[leg]) % 1.0


def foot_target(phase: float, stride_m: float, lift_m: float) -> tuple[float, float]:
    """Earlier gait's forward swing and slower rearward stance sweep."""
    x0, z0 = NEUTRAL_FOOT
    if phase < SWING_FRACTION:
        progress = phase / SWING_FRACTION
        return x0 - stride_m * smoothstep(progress), z0 + lift_m * math.sin(math.pi * progress)
    progress = smoothstep((phase - SWING_FRACTION) / (1.0 - SWING_FRACTION))
    return x0 - stride_m + stride_m * progress, z0


def hip_roll_target(leg: str, phase: float, sway_rad: float) -> float:
    local = leg_phase(leg, phase)
    if local >= SWING_FRACTION:
        return 0.0
    side = -1.0 if leg.endswith("left") else 1.0
    return side * sway_rad * math.sin(math.pi * local / SWING_FRACTION)


def model_rows(seconds: float, cycle_seconds: float, sample_hz: float,
               stride_m: float, lift_m: float, sway_rad: float) -> list[dict[str, float]]:
    rows = []
    for index in range(round(seconds * sample_hz) + 1):
        time_s = index / sample_hz
        phase = (time_s % cycle_seconds) / cycle_seconds
        row = {"time_seconds": time_s, **{joint: 0.0 for joint in JOINTS}}
        for leg in LEGS:
            hip, knee = inverse_kinematics(*foot_target(leg_phase(leg, phase), stride_m, lift_m))
            row[f"{leg}_hip_roll"] = hip_roll_target(leg, phase, sway_rad)
            row[f"{leg}_hip_pitch"] = hip
            row[f"{leg}_knee_pitch"] = knee
        rows.append(row)
    return rows


def write_csv(path: Path, rows: list[dict[str, float]], fieldnames: list[str]) -> None:
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--execute", action="store_true", help="Enable the guarded supported replay")
    parser.add_argument("--time-scale", type=float, default=1.0, help="Physical duration multiplier")
    parser.add_argument("--cycle-seconds", type=float, default=10.0, help="Duration of one gait cycle")
    parser.add_argument("--cycles", type=int, default=1, help="Number of consecutive gait cycles")
    parser.add_argument("--duration", type=float, help="Optional physical replay duration cap in seconds")
    parser.add_argument("--stride-mm", type=float, default=15.0)
    parser.add_argument("--lift-mm", type=float, default=10.0)
    parser.add_argument("--sway-deg", type=float, default=math.degrees(0.04))
    parser.add_argument("--sample-hz", type=float, default=200.0)
    args = parser.parse_args()
    if args.time_scale < 1 or (args.duration is not None and args.duration <= 0):
        parser.error("time-scale must be at least 1 and duration must be positive")
    if not 1 <= args.cycles <= 6:
        parser.error("cycles must be 1..6")
    if not 5 <= args.cycle_seconds <= 20:
        parser.error("cycle-seconds must be 5..20")
    if not 5 <= args.stride_mm <= 40 or not 3 <= args.lift_mm <= 20 or not 0 <= args.sway_deg <= 4:
        parser.error("legacy gait limits: stride 5..40 mm, lift 3..20 mm, sway 0..4 deg")
    if not 25 <= args.sample_hz <= 200:
        parser.error("sample-hz must be 25..200")

    output_dir = ROOT / "runs" / "supported-legacy-ik" / datetime.now().strftime("%Y%m%d-%H%M%S")
    output_dir.mkdir(parents=True)
    model_path = output_dir / "legacy-model-angles.csv"
    tick_path = output_dir / "legacy-p2s-ticks.csv"
    limits_path = ROOT / "hardware" / "calibrations" / "current-frame-limits-20261029.json"
    zeros = json.loads((ROOT / "hardware" / "calibrations" / "zero-points-current.json").read_text())
    directions = json.loads((ROOT / "hardware" / "calibrations" / "manual-physical-directions-20261028.json").read_text())
    limits = json.loads(limits_path.read_text())["joints"]
    rows = model_rows(args.cycle_seconds * args.cycles, args.cycle_seconds, args.sample_hz, args.stride_mm / 1000.0,
                      args.lift_mm / 1000.0, math.radians(args.sway_deg))
    write_csv(model_path, rows, ["time_seconds", *JOINTS])
    ticks = prepare(model_path, zeros, directions, limits, margin=15)
    write_csv(tick_path, ticks, ["time_seconds", *map(str, range(1, 13))])
    print(f"Prepared legacy gait plan: {tick_path}")
    print(f"Foot path: {args.stride_mm:g} mm stroke, {args.lift_mm:g} mm lift, {args.cycles} cycle(s) of {args.cycle_seconds:g} s at {args.sample_hz:g} Hz.")
    if not args.execute:
        print("Dry run complete. Add --execute only with Luca supported and the cutoff accessible.")
        return
    command = [sys.executable, str(ROOT / "hardware" / "supported_gait_sender.py"), str(tick_path),
               "--port", args.port, "--time-scale", str(args.time_scale), "--approach-start", "--execute"]
    command.append("--stream-frames")
    if args.duration is not None:
        command.extend(["--duration", str(args.duration)])
    subprocess.run(command, check=True)


if __name__ == "__main__":
    main()
