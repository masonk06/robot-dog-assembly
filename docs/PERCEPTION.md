# Camera and depth sensor plan

The first goal is to see what lies ahead of Luca and measure how much ground
is visible near the front feet. Record sensor data for offline review. Keep
the ESP32-S3, servo commands and the 60-input PPO policy independent of this work.

## Hardware decisions

| Component | Proposed installation | Decision still needed |
| --- | --- | --- |
| RGB | Raspberry Pi Camera Module 3 (IMX708) on the [reversible P2S adapter](../cad/camera_chassis_adapter/README.md), ribbon to the Pi 5 | Verify the actual board and cable fit, focus and downward viewing angle. |
| Forward range | Trial a multizone time-of-flight sensor beside the camera, aimed along the approach path | Measure minimum usable range and coverage across the chassis width. |
| Ground range | Trial a second, downward-facing unit ahead of the front legs | Check whether the ground stays visible as the chassis pitches and the legs move through their CAD envelopes. |

Only the RGB mount design is documented today. Depth models, quantity and
mount angles are provisional. Compare the pair with a single stereo depth
camera if the range zones miss narrow obstacles or leave too much unseen
ground. Compare usable coverage, latency, Pi load, mass, power and cost with
the same targets before committing to a bracket.

For I²C candidates, check address selection across power cycles and provision
separate enable lines or a multiplexer if needed. Use the Pi for acquisition.
Leave the ESP32 IMU bus unchanged. Check cable strain relief, simultaneous
sensor interference and the Pi supply budget. Weigh the finished assembly and
record mounting offsets for the P2S mass model.

## Proposed ROS 2 interface

| Topic | Message | Meaning |
| --- | --- | --- |
| `/camera/image_raw` | `sensor_msgs/Image` | RGB image in `camera_optical_frame` |
| `/camera/camera_info` | `sensor_msgs/CameraInfo` | Intrinsics at the captured resolution |
| `/depth/front/points`, `/depth/ground/points` | `sensor_msgs/PointCloud2` | Calibrated XYZ in metres in each sensor frame, with invalid zones marked NaN |

Measure each sensor pose relative to `base_link` and publish static transforms.
Preserve acquisition timestamps, zone validity and raw readings. Document
clock offsets and host arrival times when capture timestamps are unavailable.
Log alongside [raw IMU data](../ros2/luca_imu_bridge/README.md) without
assuming a calibrated orientation. Treat missing, stale or out-of-range data
as unknown. A missing return alone cannot distinguish a drop from a bad reading.

## Bench milestones

Use a fixed jig or secure Luca with feet clear, servo power off and the
physical cutoff accessible. Follow the [hardware guide](../hardware/GETTING_DOG_RUNNING.md).

1. Capture a calibration board and a floor grid. Save intrinsics, focus
   setting, reprojection error and the nearest visible floor point.
2. Place measured targets at 0.15, 0.30, 0.60 and 1.00 m where applicable.
   Include a low block, a step edge, dark material and bright ambient light.
   Record at least 100 samples per condition, first individually and then
   together. Report median and 95th percentile absolute error, invalid rate
   and blind zones. Record unsupported distances explicitly.
3. Overlay depth points on RGB frames at several fixed pitches. Compare
   against measured edges. Run all streams for ten minutes and report
   frame loss, timestamp skew, end-to-end delay, Pi load and supply warnings.
4. Replay a timestamped recording with one stream interrupted. Verify that
   stale regions become unknown. Publish a small anonymized sample, calibration
   and results table before choosing hardware. Keep raw recordings local.

These are proposed tests. Any later use for motion requires a separate
design review and simulation validation.
