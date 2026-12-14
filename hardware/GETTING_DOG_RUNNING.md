# From calibration to the first safe robot test

This is the current practical sequence for the new frame and ESP32-S3 receiver. It intentionally separates **read-only validation** from powered motion.

## 1. Hardware baseline

- Servo bus: Waveshare Bus Servo Adapter (A), jumper at **A**, 12 V servo supply, common ground.
- Controller: ESP32-S3. Servo UART is GPIO17 TX / GPIO16 RX through the adapter; its USB console is 115200 baud. The verified Pi host path is `/dev/ttyACM0`; a directly connected Windows host will enumerate a different COM port.
- Never power the ESP32 or MPU board from the 12 V servo supply.
- Keep an accessible physical power cutoff. Do not work near pinching joints.

### Pi as the control host

For [guided IMU calibration and live tilt](imu/README.md), launch
`Luca IMU.cmd` on Windows with the chassis supported, feet clear, servo
power off and the cutoff accessible. Close the keyboard and ROS bridge first.
This diagnostic uses the existing receiver in disarmed mode.

The Pi can own the ESP32 USB connection for both telemetry and guarded motion,
but only **one** process may open `/dev/ttyACM0` at a time. Stop the ROS IMU
bridge before a servo test; it is intentionally telemetry-only and must never
be used as a command channel.

The compatible receiver is
[`esp32_gait_receiver/esp32_gait_receiver.ino`](esp32_gait_receiver/esp32_gait_receiver.ino).
For the ESP32-S3's Pi-visible USB serial console, build it with hardware CDC
and CDC-on-boot enabled:

```bash
arduino-cli compile --fqbn esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc hardware/esp32_gait_receiver
arduino-cli upload -p /dev/ttyACM0 --fqbn esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc hardware/esp32_gait_receiver
```

After flashing, verify `IMU_STATUS,...` followed by `READY,DISARMED` and use
`READ`/`READSTREAM` only until the requirements below are met. Flashing and
booting the receiver do not enable torque or command a servo.

Current physical IDs, in robot-centric model joint order (reconfirmed November 24, 2026):

| Leg | Hip roll | Hip pitch | Knee pitch |
| --- | ---: | ---: | ---: |
| Front left | 4 | 5 | 6 |
| Front right | 1 | 2 | 3 |
| Rear left | 7 | 8 | 9 |
| Rear right | 11 | 10 | 12 |

## 2. Collect zero poses, directions, and limits

The current approximate model-zero ticks are in [`calibrations/zero-points-current.json`](calibrations/zero-points-current.json). They are not factory centers and must not be replaced with a generic 2048 value.

For a new capture, use the receive-only tools:

```powershell
.venv\Scripts\python.exe hardware\esp32_zero_view.py
.venv\Scripts\python.exe hardware\esp32_joint_check_view.py
```

Follow [ESP32_ZERO_CHECK.md](ESP32_ZERO_CHECK.md) and [ESP32_DIRECTIONS_LIMITS.md](ESP32_DIRECTIONS_LIMITS.md). Preserve timestamped captures; do not overwrite prior observations.

The hand-direction observations are in [`calibrations/manual-physical-directions-20261028.json`](calibrations/manual-physical-directions-20261028.json). They still require the screen-mirror verification below. Conservative physical endpoints are also still required before powered replay.

## 3. Confirm simulation-to-encoder correspondence without commanding motors

Close every other COM7 consumer, then run:

```powershell
.venv\Scripts\python.exe hardware\esp32_live_mirror.py
```

Follow [READ_ONLY_LIVE_MIRROR.md](READ_ONLY_LIVE_MIRROR.md). Move one torque-off joint by hand at a time. The simulated live leg must move the same way as the physical leg. This application cannot command servos.

If a joint mirrors backward, stop and correct the direction record before any future command conversion. Do not compensate by swapping wires, changing a servo ID, or redefining an arbitrary zero.

## 4. Requirements before a supported powered test

1. The live mirror matches all 12 physical joints.
2. Each joint has conservative non-wrapping encoder endpoints with clearance from hard stops and frame interference.
3. The guarded ESP32 receiver provides explicit arm/start/stop, fresh feedback, target bounds, and a communication watchdog. Its disarmed-only `READSTREAM` command supplies register telemetry for the Pi calibration views; it never enables torque or sends a target.
4. The robot is secured with feet clear and a person can reach the physical cutoff.
5. Start with a tiny, one-joint or one-supported-leg reference motion. Do not send a full walking policy first.

### Keyboard control from Windows

The keyboard window runs on your computer. The Raspberry Pi receives the
held key over SSH and generates crawl cycles for the active P2S
model. W moves the swing foot forward, S backward, A sideways left, and D
sideways right. Directions are relative to Luca's nose. The reference uses
a 16 mm forward/back stroke over four seconds per cycle, 8 mm sideways
stroke over six seconds per cycle, 5 mm lift, and one swing
leg at a time. These are foot targets. Ground travel has not been measured.
Use `--stroke-mm 12` or `--stroke-mm 8` for a six-second forward/back cycle.
Hold W or S for repeated cycles.
Release and wait for a stop before reversing. If the link times out, check
torque release and resolve the connection problem in preview before retrying.
Preview checks all four plans against saved bounds without opening USB.
Keyboard challenges target 20 Hz. SSH starts the worker and carries status,
the session key and shutdown. The Windows client opens an outbound UDP
connection to a temporary port on the same Pi. Each challenge and reply
uses a session-specific HMAC. New samples can arrive while an earlier one
is missing. Only fresh, authenticated replies in increasing sequence order
count. A key change counter detects a release followed by the same key even
if the release packet was lost. If the LAN blocks UDP, test the original
transport with `--ssh-only` in preview. A failed connection never switches
transports automatically. The Pi samples the last fresh reply on
its own 100 Hz gait clock. The Windows client sends its local
`hardware/keyboard_crawl_pi.py` over SSH at startup. The Pi runs that
copy in memory for this session. Existing Pi files stay unchanged.

Windows samples keys and responds to UDP polls separately from the window
and log writer. Each unchanged reply can be repeated once with the original
sequence number. A duplicate cannot extend the deadline. After a direction
ends, two polls carry idle. Wait for Stopped before pressing another key.
If a press was too early, release all keys and try again. A window stall
over 150 ms inhibits movement. The PC input log records the largest poll
and sampling gaps since connection and the number of skipped poll numbers.

For a persistent upload, close the previous session and choose option 7 in
`Luca Keyboard.cmd`. Enter the Pi password in the terminal. The installer
checks the SHA-256 digest and validates all four 36 mm profile directions
against the Pi calibration records without opening USB. It saves a versioned
worker alongside the original. After success, options 5 and 6 use that
installed copy until the menu closes. Start with preview option 5.
After reopening the menu, option 7 rechecks the same version or installs
a changed worker. For direct use from PowerShell in the project root:

```powershell
.\.venv\Scripts\python.exe hardware/keyboard_crawl.py --pi masonkmarsden@luca.local --upload
.\.venv\Scripts\python.exe hardware/keyboard_crawl.py --pi masonkmarsden@luca.local --installed --stroke-mm 36
```

On Windows, double-click `Luca Keyboard.cmd` in the project root for the
menu targeting `masonkmarsden@luca.local`. Use 1 for local preview, 2 for
experimental 38 mm preview or 3 for normal remote preview. Enter SSH passwords in
the terminal. The highlighted key shows input only. Use 4 only after the
supported powered test checks below. Stopping requests torque release.
Options 5 and 6 select the higher W/S step for preview and supported testing
respectively. Both use `--stroke-mm 36`. The cycle takes 1.6 seconds, with
15 mm commanded lift, 5 mm added stance extension and a 0.10 rad hip-roll
shift. A/D remain unchanged. The 16 mm profile is still the default.
Commanded lift is relative to stance. Body motion can reduce actual clearance.
Close any previous session and verify torque release before switching.
Resolve repeated keyboard timeouts in preview before using option 6.
Use the same supported setup and feedback checks below. Never rely on
this controller to hold Luca up after a link timeout or key release.
Windows saves timestamped status messages in `runs/keyboard/`. If the link
drops during a powered test without confirmed torque release, use the physical
cutoff. Check the last log lines and retry in preview before powered use.

**Try the controls.** From the project root in PowerShell, you can test the
window and Pi worker together on your computer with USB disconnected.

```powershell
python hardware/keyboard_crawl.py --local-preview
```

For remote preview, use the Pi's current SSH address. These commands assume
the project checkout is in `~/robot-dog-assembly` on the Pi and includes
`hardware/prepare_supported_gait.py` and the two IK generators in
`simulation/p2s_crawl/`, plus the calibration records in `hardware/calibrations/`.

```powershell
$Pi = "masonkmarsden@luca.local"
python hardware/keyboard_crawl.py --pi $Pi
python hardware/keyboard_crawl.py --pi $Pi --stroke-mm 38
```

The second command previews the experimental 38 mm stroke, 9 mm lift and
8 mm additional stance extension over 1.6 seconds. W matches the free-base
benchmark reference. S mirrors the stroke and has no ground validation.
Both programs reject 38 mm in supported mode. Close one preview before
opening the next. Hold W for several seconds and release, then repeat with S.
Look in the terminal or Windows log for the gait rate and longest frame gap.
Preview measures scheduling only. It cannot measure ESP32 throughput.

Click the control window, release all direction keys, then hold one key.
Watch the Pi report the direction and swing leg. Release the key to stop
before choosing another direction. Space stops, and Esc exits. Switching
away from the window or pressing conflicting direction keys also stops the
command. Release all direction keys before resuming. Both preview commands
use model angles only and leave USB available to the telemetry bridge.

**Supported powered test.** Complete the supported-test prerequisites above,
including checking the current twelve joint directions and clearance limits
against this robot. The saved files include provisional records. Secure the
body with the feet clear and keep the physical cutoff within reach. Stop the
ROS IMU bridge and other serial tools. On the Pi, check that
`fuser /dev/ttyACM0` reports no users and that `python3 -c "import serial"`
succeeds. Install `python3-serial` if needed. Use the guarded ESP32 receiver
described above.

```powershell
python hardware/keyboard_crawl.py --pi $Pi --supported
```

Wait for **Torque off**. Hold a direction briefly to start. The receiver
checks measured positions before enabling torque. The Pi approaches that
direction's start pose in increments of up to four ticks every 250 ms, then
sends synchronized gait frames at a target of 100 Hz. Each frame requires
an acknowledgment before the next. A 50 ms frame timeout ends the session.
Late frames slow the gait without skipping poses. Check the measured rate,
longest frame gap and LIVE report coverage after stopping. The firmware
checks one servo every 50 ms, so a full sweep takes about 600 ms. Stop
testing if reports are missing across multiple sweeps or tracking is poor.
Each key release requests
torque off, so the stand must support Luca throughout. Check the terminal
for `Torque release verified.` after each stop. Use the physical cutoff
if release is unconfirmed or motion differs from the expected direction.

Each direction expires 250 ms after its challenge was sent. The Pi requires
a fresh key after arming before sending a movement frame. A missed deadline
during motion requests torque release and locks movement. Release all keys,
then hold R until reset is confirmed. A gap while already idle on UDP
requires a fresh idle sample. Four seconds without authenticated replies
ends that session. SSH-only mode waits up to two seconds while stopped
to discard an overdue reply.
Release R before pressing a direction again. A held direction cannot resume
motion. If disconnected, restart in preview. Keep both keyboard scripts
together on the PC. Receiver errors still end the session. The ESP32's
500 ms command watchdog also covers a stalled Pi. These values are software
timeouts. Physical stopping latency and free-standing balance have yet to
be measured for this controller.

## 5. Before ground walking

Ground walking additionally needs a mounted/calibrated IMU, correct robot-axis mapping, fall handling, conservative torque/velocity settings, and a gradual stand-to-step progression. The simulation policy has only been validated in simulation; it is not yet authorized for free ground deployment.

See [SIM2REAL_HANDOFF.md](SIM2REAL_HANDOFF.md) for the policy checkpoint, observation contract, command-rate requirements, and known limitations.
