---
"openvchange": minor
---

OpenVChange now runs one copy at a time. Starting it again while it runs says that it is already running and closes the second copy without reading or changing anything, so two copies can no longer save their settings over each other. A lock left behind by a crash or a power cut is taken over at the next start. `openvchange --smoke` starts the app without a display, checks that it starts and closes cleanly, and exits with 1 if it does not.
