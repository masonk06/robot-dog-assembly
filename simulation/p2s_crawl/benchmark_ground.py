"""Offline free-base P2S crawl benchmark. No USB, SSH or powered replay."""
import argparse
import json
import math
from datetime import datetime
from pathlib import Path

import mujoco as mj
import numpy as np

from generate_ik_crawl import leg_phase, smoothstep
from generate_ik_diagnostic import JOINTS, NEUTRAL_FOOT, inverse_kinematics

ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "simulation/mujoco/p2s/robot_dog_p2s.xml"
TICK = 2 * math.pi / 4096


def cycle(seconds, stroke_mm, lift_mm, extension_mm, hz, high_step=False):
    """One swing at a time. Stance feet move back at constant speed."""
    count = round(hz * seconds)
    if count % 4 or not math.isclose(count / hz, seconds):
        raise ValueError("Each leg needs a whole number of samples")
    rows = []
    for i in range(count):
        roll = -.10 * math.cos(2 * math.pi * (i / count + .08)) if high_step else 0.
        row = []
        for joint in JOINTS[::3]:
            p = leg_phase(joint.removesuffix("_hip_roll"), i / count)
            x, z = NEUTRAL_FOOT
            z -= extension_mm / 1000
            if p < .25:
                u = 4 * p
                x += stroke_mm / 1000 * (.5 - smoothstep(u))
                lift = min(2 * u, 2 - 2 * u) if high_step else math.sin(math.pi * u) ** 2
                z += lift_mm / 1000 * lift
            else:
                x += stroke_mm / 1000 * ((p - .25) / .75 - .5)
            row.extend((roll, *inverse_kinematics(x, z)))
        rows.append(row)
    return np.array(rows)


def trial(params, com_mm=0, friction=None, mass_scale=1., hz=100, delay_ms=20, windows=3, high_step=False):
    rows = cycle(*params, hz, high_step)
    model = mj.MjModel.from_xml_path(str(MODEL))
    assert tuple(model.actuator(i).name for i in range(model.nu)) == JOINTS
    assert model.jnt_type[0] == mj.mjtJoint.mjJNT_FREE and not model.neq
    base = model.body("base")
    base.ipos[0] = com_mm / 1000
    base.mass[:] *= mass_scale
    base.inertia[:] *= mass_scale
    if friction is not None:
        model.geom_friction[:, 0] = friction
    d = mj.MjData(model)
    mj.mj_setConst(model, d)
    steps = round(1 / hz / model.opt.timestep)
    assert math.isclose(steps * hz * model.opt.timestep, 1)
    # Let gravity settle the neutral robot. Never reset it between windows.
    d.qpos[2] = .134
    mj.mj_step(model, d, nstep=round(1 / model.opt.timestep))
    results = []
    forward = [-float(d.qpos[0]) * 1000]
    previous = np.zeros(model.nu)
    feet = [model.geom(j.removesuffix("_hip_roll") + "_foot_contact_proxy").id
            for j in JOINTS[::3]]
    radii = model.geom_size[feet, 0]
    for w in range(windows):
        start = d.qpos[:2].copy()
        tilt = 0
        height = 1
        delta = 0
        peak = np.zeros(4)
        for i in range(20 * hz):
            k = w * 20 * hz + i - round(delay_ms * hz / 1000)
            ramp = smoothstep((k + 1) / (.5 * hz))
            desired = rows[k % len(rows)] * ramp
            # Approximate setpoint slew and encoder quantization, not measured servo dynamics.
            goal = previous + np.clip(desired - previous, -3 / hz, 3 / hz)
            d.ctrl[:] = np.rint(goal / TICK) * TICK
            delta = max(delta, int(round(np.max(abs(d.ctrl - previous)) / TICK)))
            previous[:] = d.ctrl
            mj.mj_step(model, d, nstep=steps)
            if k >= hz:
                peak = np.maximum(peak, d.geom_xpos[feet, 2] - radii)
            forward.append(-float(d.qpos[0]) * 1000)
            angle = math.degrees(math.acos(np.clip(d.xmat[base.id, 8], -1, 1)))
            tilt = max(tilt, angle)
            height = min(height, d.qpos[2])
            if not np.isfinite(d.qpos).all() or height < .08 or tilt > 30:
                raise RuntimeError(f"Unstable at {d.time:.3f} s")
        dx, dy = 1000 * (d.qpos[:2] - start)
        results.append(dict(forward_mm=round(float(-dx), 2), lateral_mm=round(float(dy), 2),
                            max_tilt_deg=round(tilt, 2), min_base_mm=round(float(height * 1000), 2),
                            peak_clearance_mm=np.round(peak * 1000, 2).tolist(),
                            max_step_ticks=delta, reached=bool(-dx >= 300)))
    trace = np.asarray(forward)
    rolling = trace[20 * hz:] - trace[:-20 * hz]
    return dict(params=params, base_com_x_mm=com_mm, friction=friction, base_mass_scale=mass_scale,
                min_rolling_mm=round(float(rolling.min()), 2),
                max_rolling_mm=round(float(rolling.max()), 2),
                all_rolling_reached=bool(rolling.min() >= 300),
                hz=hz, delay_ms=delay_ms, windows=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--high-step", action="store_true", help="Evaluate the 36 mm keyboard profile")
    args = parser.parse_args()
    folder = ROOT / "runs/ground-benchmark" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True)
    print(folder, flush=True)
    params = (1.6, 36, 15, 5) if args.high_step else (1.6, 38, 9, 8)
    cases = [(0, None, 1., 100, 20), (-8, .8, 1., 100, 20), (-15, .7, 1., 100, 20),
             (4, .9, 1., 100, 20), (-8, .9, 1.1, 100, 40), (4, .7, .9, 100, 30)]
    data = dict(high_step=args.high_step, mujoco=mj.__version__, units=["cycle_s", "stroke_mm", "lift_mm", "extension_mm"],
                validation=[trial(params, *case, high_step=args.high_step) for case in cases],
                comparisons=[trial(params, hz=20, delay_ms=50, high_step=args.high_step),
                             trial((*params[:3], 0), -15, .7, windows=1, high_step=args.high_step)])
    (folder / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    for group in ("validation", "comparisons"):
        for run in data[group]:
            print(group, run["base_com_x_mm"], run["friction"], run["hz"],
                  [w["forward_mm"] for w in run["windows"]],
                  max(w["max_step_ticks"] for w in run["windows"]), run["min_rolling_mm"])
    if not all(run["all_rolling_reached"] for run in data["validation"]):
        raise SystemExit("Missed the 300 mm rolling target")


if __name__ == "__main__":
    main()
