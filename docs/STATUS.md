# Luca project status

## What works now

- MuJoCo P2S preview geometry is available for the current 230 mm chassis.
- PPO checkpoints and their observation normalization data are preserved.
- Supported servo replay tracks commanded positions closely; unsupported ground
  walking is not validated.
- The ESP32-S3 receives MPU6500-compatible IMU data at I2C address `0x68`.
- The Raspberry Pi ROS 2 Jazzy bridge publishes raw IMU telemetry on
  `/imu/data_raw` without servo commands.

## December 2026 development snapshot

The [Windows keyboard and Pi worker](../hardware/GETTING_DOG_RUNNING.md#keyboard-control-from-windows)
now support preview and guarded, supported trials. The [Pi tilt tool](../hardware/imu/README.md)
estimates a sensor-to-body transform separately from the raw ROS bridge.
The [ground benchmark](../simulation/p2s_crawl/README.md#free-standing-mujoco-distance-benchmark)
compares simulated crawl profiles. See the [change log](../CHANGELOG.md)
for verification and remaining limitations.

## Current development boundary

The onboard battery, Pi, power distribution and final enclosure are not all
installed in their final configuration. Do not tune a final walking policy to
the temporary centre of mass. Current ground tests are diagnostic and
supported only.

## Next priorities

1. Verify the raw IMU acceleration scale and establish body axes/zero pose.
2. Finish joint direction, travel-limit and neutral-pose records for the new
   chassis.
3. Measure actuator latency/speed/load during supported motions.
4. Train and evaluate a slow quasi-static crawl across randomized mass,
   friction and actuator parameters.
5. Validate the final CAD mass distribution once the onboard hardware is
   installed.
6. Bench-test the [camera and depth sensor plan](PERCEPTION.md), starting
   with timestamped RGB capture and measured near-field coverage.

## Evidence

The representative supported-replay comparison and media are in
[docs/sim-to-real](sim-to-real/README.md). The results are not a claim that
Luca has completed independent ground walking.
