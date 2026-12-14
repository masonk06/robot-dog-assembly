# P2S HPC IK + PPO walk

This is the active simulation starting point for training the current P2S
chassis. It does not reuse an old gait as a hardware command. It continues
from the conservative checkpoint with a 3-second IK walking reference and PPO
residual actions: 12 mm/s command speed, 25 mm stride, and the existing
60-observation policy interface.

The curriculum holds total modeled mass constant while evaluating five
temporary-prototype scenarios. Its nominal COM is 8 mm forward (negative body
X), with bounded variants from 15 mm forward to 4 mm rearward and friction
between 0.70 and 0.90. This encodes a slight expected front bias without
overfitting to Luca's current incomplete battery/Pi/PDB layout, while
preserving the 60-observation policy contract.

## On an allocated H100 session

Clone or pull the repository, activate the existing CUDA environment, and run:

```bash
cd ~/robot-dog-assembly
chmod +x simulation/p2s_crawl/hpc_run_quasistatic.sh
bash simulation/p2s_crawl/hpc_run_quasistatic.sh
```

For a 12-hour OSU GPU allocation, defaults are six 6,600-second training
stages (11 hours of training) plus room for the CUDA import gate, checkpoints,
and five 60-second evaluations per stage. It uses 128 parallel worlds and W&B
online logging. Override only before launch, for example:

```bash
P2S_CRAWL_SLOTS=2 P2S_CRAWL_SLOT_SECONDS=900 WANDB_MODE=offline \
  bash simulation/p2s_crawl/hpc_run_quasistatic.sh
```

The script writes caches and run data under `/raid/$USER/robot-dog-rl` by
default on dgxh-1. This is node-local RAID storage, so it is appropriate for
the active 12-hour job but not persistent across nodes or node maintenance.
Set `DOG_WORK` to a different writable location if needed. Copy selected
checkpoints and curated outputs to backed-up storage before the allocation
ends.

## Before a long run

Run the short two-stage command first. It validates that the P2S model imports
into CUDA physics and that the GPU environment is correctly configured. The
final mass model and actuator delay/torque measurements should be added before
any unsupported hardware transfer. A simulation result is not approval for a
free-standing physical gait.

## Four-beat IK crawl reference

For a training-free kinematic review, generate the conservative four-beat
crawl reference and inspect it with the P2S IK viewer:

```powershell
.venv\Scripts\python.exe simulation\p2s_crawl\generate_ik_crawl.py --output runs\ik-crawl\p2s-four-beat.csv
.venv\Scripts\python.exe simulation\p2s_crawl\view_ik_diagnostic.py runs\ik-crawl\p2s-four-beat.csv
```

The reference uses one swing leg at a time, an 8 mm foot stroke, 5 mm lift,
and 2 degree support-side body sway. It is an offline kinematic reference,
not a physical walking command or a balance validation.

## Free-standing MuJoCo distance benchmark

Run from the project root with NumPy and MuJoCo installed.

```powershell
.venv\Scripts\python.exe simulation\p2s_crawl\benchmark_ground.py
```

The free-base P2S model settles for one second, then walks for 60 seconds
without resets. The first half-second ramps up the targets. The benchmark
measures forward displacement along the original nose direction (world -X)
over every 20-second window sampled at the control rate. It writes metrics to
`runs/ground-benchmark/<timestamp>/results.json` and fails if any of the six
100 Hz cases misses 300 mm. The comparison cases are excluded from that gate.

This experimental four-beat crawl uses a 1.6 s cycle, 38 mm foot stroke,
9 mm swing lift and 8 mm extra stance extension. The six cases include
the original XML and variants of base inertial position, mass and friction.
Command delay, 3 rad/s setpoint slew and tick rounding are approximations.
The simulation has no network dropouts, IMU feedback or fall recovery.

The 20 Hz comparison samples this same experimental gait at the keyboard
rate without enforcing the receiver's 20-tick step limit. It exceeds that
limit and misses the distance target. The other comparison removes stance
extension on a lower-friction surface. Neither comparison drives hardware.
Keep this benchmark separate from supported keyboard control.

Run the same benchmark with `--high-step` to evaluate the forward reference
for the 36 mm keyboard profile. This uses 15 mm of triangular lift, an extra
5 mm of stance extension and a 0.10 rad sinusoidal roll shift leading by
0.08 cycles. Each window reports peak clearance above the plane for the
FL, FR, RL and RR contact spheres in mm, excluding the first second of startup.
The simulation ramps in from neutral. The supported hardware controller
approaches its start pose from measured ticks. Neither actual boot clearance
nor the effect of connection loss on balance is measured by this benchmark.
