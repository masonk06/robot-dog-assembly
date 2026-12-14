param(
    [string]$Pi = "masonkmarsden@10.0.0.69",
    [string]$RemoteRoot = "~/robot-dog-assembly"
)

$ErrorActionPreference = "Stop"
$files = @(
    "hardware/run_legacy_ik_supported.py",
    "hardware/supported_gait_sender.py"
)

& scp @files "${Pi}:${RemoteRoot}/hardware/"
if ($LASTEXITCODE -ne 0) { throw "Upload failed" }

& scp "hardware/esp32_gait_receiver/esp32_gait_receiver.ino" "${Pi}:${RemoteRoot}/hardware/esp32_gait_receiver/"
if ($LASTEXITCODE -ne 0) { throw "Firmware upload failed" }

Write-Host "Upload complete. On the Pi, run:"
Write-Host "cd ~/robot-dog-assembly"
Write-Host "python3 hardware/run_legacy_ik_supported.py"
Write-Host "python3 hardware/run_legacy_ik_supported.py --execute"
Write-Host "arduino-cli compile --fqbn esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc hardware/esp32_gait_receiver"
Write-Host "arduino-cli upload -p /dev/ttyACM0 --fqbn esp32:esp32:esp32s3:USBMode=hwcdc,CDCOnBoot=cdc hardware/esp32_gait_receiver"
