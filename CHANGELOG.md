# Luca development history

## 2026-12-14 · Development snapshot

- Added Windows keyboard preview, a Pi worker and tests for delayed input,
  dropped packets, direction changes and unconfirmed torque release.
- Added Pi tilt calibration and [IMU diagnostics](hardware/imu/README.md).
  ROS orientation remains unavailable.
- Added `FRAMEFAST` for streaming without per-frame success replies.
  Armed feedback now checks one servo every 50 ms instead of 10 ms.
  A nominal sweep takes 600 ms across 12 servos. Fault detection may take
  longer and needs supported hardware verification.
- Added the [MuJoCo ground benchmark](simulation/p2s_crawl/README.md#free-standing-mujoco-distance-benchmark)
  and a [camera and depth evaluation plan](docs/PERCEPTION.md).

Local verification covered 23 offline tests and an ESP32-S3 compile.
No flashing, live motion, camera capture or simulation benchmark was
performed for this snapshot. See the [hardware guide](hardware/GETTING_DOG_RUNNING.md)
for the physical test requirements.

## Earlier milestones

- [2026-11-27](https://github.com/masonk06/robot-dog-assembly/commit/a1f8997) · Preserved the 30 mm stroke and 15 mm lift IK reference.
- [2026-11-24](https://github.com/masonk06/robot-dog-assembly/commit/680e021) · Added contribution and issue templates.
- [2026-11-19](https://github.com/masonk06/robot-dog-assembly/commit/23fbf93) · Added the P2S quasi-static training workflow.
