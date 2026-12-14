# Six-second P2S crawl for Raspberry Pi

Generate the reference on the Pi from the repository root (Python 3, standard
library only):

```bash
python3 hardware/generate_pi_crawl.py
python3 hardware/generate_pi_crawl.py --cycles 5
```

For the operator-requested larger, faster supported trial:

```bash
python3 hardware/generate_pi_crawl.py --cycle-seconds 4 --stroke-mm 12 --lift-mm 6
```

This produces 577 rows including the closing endpoint: one four-second cycle
at 144 Hz, 12 mm stroke and 6 mm lift. Defaults remain six seconds, 8 mm stroke,
and 5 mm lift. Allowed cycle durations are 4..20 seconds with an integer
number of sample intervals; stroke is 1..30 mm and lift is 1..15 mm.
On November 27 the operator confirmed all twelve mirror/limit checks and
reported the first supported trial was slow and stuttery. The saved calibration
files have not been rewritten. This larger candidate passed local kinematic
and saved tick-bound checks, not a physical test or dynamic balance test.

The next larger IK candidate requested on November 27 uses a 16 mm stroke
and 8 mm lift, retaining the four-second cycle and 144 Hz sampling:

```bash
python3 hardware/generate_pi_crawl.py --cycle-seconds 4 --stroke-mm 16 --lift-mm 8
```

The original timing and foot-path defaults remain unchanged.
This is a new reference for review and supported testing, not a confirmed
hardware result or an unsupported walking gait.

The subsequent operator-requested candidate uses a 30 mm total fore-aft foot
stroke (not 30 mm on each side) and 15 mm lift:

```bash
python3 hardware/generate_pi_crawl.py --cycle-seconds 4 --stroke-mm 30 --lift-mm 15
```

It requires approximately 0.365 radians maximum joint displacement, so the
offline generator's model-angle cap is now 0.40 radians instead of 0.30.
The candidate passes the active model joint limits and saved encoder bounds
with a 15-tick margin; its largest adjacent target change is six ticks at
144 Hz, below the receiver's existing 20-tick bound. Firmware limits, torque,
current, and temperature settings are unchanged. This does not validate
coupled physical clearance, actuator tracking, or balance. Use one supported
cycle with the physical cutoff accessible and check receiver feedback and
verified torque release; keep the ROS bridge stopped during serial replay.

The sender's start-pose approach deliberately advances only four ticks every
250 ms and can look stepped. Stuttering during the subsequent gait is still
undiagnosed; capture terminal errors and distinguish the approach from the
cycle before increasing speed further. The current fast-frame sender does
not read telemetry during streaming; receiver feedback checks remain active,
but host error reporting can be delayed until cleanup. Do not interpret an
absence of immediate terminal errors as proof of smooth tracking.

With the defaults, each cycle lasts exactly 6 seconds: 864 intervals at 144 Hz (6.944444 ms).
A one-cycle CSV contains 865 rows, including the closing pose at t=6 seconds.
For continuous looping, omit the duplicated closing row and schedule samples
on an absolute clock at `(cycle_index * 864 + sample_index) / 144` seconds.
The output directory is timestamped; existing outputs are never overwritten.

The reference uses the active P2S pitch-chain IK, an 8 mm foot stroke and
5 mm lift. Swing order is rear left, front right, rear right, front left;
each leg swings for 1.5 seconds while the other three follow stance paths.
Hip roll stays at zero. This is a kinematic crawl candidate; it does not
implement verified body weight transfer or closed-loop balance.

`crawl-model-angles.csv` contains model radians, not servo ticks. The script
does not open USB serial, enable torque, or change firmware. The saved
direction record still marks mirror verification pending and the bounds are
operator-reported/unverified, so this package intentionally does not convert
angles to hardware targets. Complete the all-12-joint mirror and conservative
travel checks in [GETTING_DOG_RUNNING.md](GETTING_DOG_RUNNING.md) first.
Any later powered test requires explicit authorization, a supported robot,
accessible physical cutoff, conservative limits, and fresh hardware feedback.
The ROS IMU bridge remains telemetry-only.

144 Hz describes the exported target schedule. Linux scheduling, USB and the
ESP32 servo bus have not been measured at that rate. A successful kinematic
preview is not evidence of balance or approval for unsupported walking.

Preview a generated CSV on a machine with MuJoCo and the full model assets:

```bash
python3 simulation/p2s_crawl/view_ik_diagnostic.py /path/to/crawl-model-angles.csv
```

The upload ZIP includes the generator, its two Python source dependencies,
this guide, and a pre-generated one-cycle reference. Extract into a separate
directory on the Pi, then run the same generator command from that directory.
It needs no firmware flash and starts no motion automatically.
