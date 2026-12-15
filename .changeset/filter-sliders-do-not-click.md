---
"openvchange": patch
---

Moving the bass, treble, high-pass or low-pass slider while audio runs no longer clicks as long as the filter stays in use. Moving it to or from the position that switches the filter off (0 dB, or 20 Hz for the high-pass) can still make a small step in the sound. The output is now rounded to 16 bits instead of cut off, so a route with **Enable Effects** off passes its input on bit for bit, also when several routes run.
