---
"openvchange": patch
---

A single route between devices of two audio systems, such as a WASAPI microphone and an MME output, now starts instead of being refused. When audio with several routes cannot start, the status line names the device at fault. A device that is both the input and the output of a route is named once when it stops responding. A route whose volume was changed while it was muted no longer begins at the old volume when it is unmuted. The Loopback inputs of audio interfaces are no longer marked as virtual cables.
