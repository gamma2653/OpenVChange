---
"openvchange": patch
---

A preset file larger than 64 KB is now refused without being read whole: with Load Preset, in the list of your presets, and when one of your presets is chosen after its file has grown, which was read whole and applied before. At a sample rate of 8 kHz, which headsets use during calls, the treble control is left out: nothing lies above 4 kHz there, and moving it could have filled the output with noise.
