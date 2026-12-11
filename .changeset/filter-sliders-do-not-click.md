---
"openvchange": patch
---

Moving the bass, treble, high-pass or low-pass slider while audio runs no longer clicks. The output is now rounded to 16 bits instead of cut off, so a route with **Enable Effects** off passes its input on bit for bit, also when several routes run.
