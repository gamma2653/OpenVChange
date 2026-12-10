---
"openvchange": patch
---

A device that is unplugged or stops while audio runs is now noticed: audio stops and the status line names the device, instead of showing Running with nothing coming through. Devices set in Windows to a rate such as 88.2 or 192 kHz can now be used, and devices with no rate in common are refused with the rate of each. The delay now reaches the full 10 seconds at every sample rate; above 48 kHz it was cut short.
