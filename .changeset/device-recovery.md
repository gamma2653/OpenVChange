---
"openvchange": minor
---

A device that stops responding while audio runs is now waited for: as soon as it is back, audio starts again on the same devices, for up to a minute, and Stop gives up waiting. Devices plugged in or removed while audio is stopped are found without pressing Refresh, and the status line names them. Each route counts its dropouts under its meters.
