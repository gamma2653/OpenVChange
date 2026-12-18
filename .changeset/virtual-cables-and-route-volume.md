---
"openvchange": minor
---

Virtual cables are now recognised on Windows, macOS and Linux (among them VB-Audio's Virtual Cable, Hi-Fi Cable, Voicemeeter and Matrix, Virtual Audio Cable, Voicemod, BlackHole, Soundflower, Loopback, and ALSA loopback). They are marked with a plug icon in the device lists, hovering over one says what that end of the cable is for, and the log names them. Each route has a **Volume**, beside **Mute**, that turns it down without touching its effects or its preset; it is faded so it does not click, works while audio runs, and is remembered between launches and saved in scenes. The README has a new section on sending applications through OpenVChange with virtual cables. Routes are now isolated from each other: a device that stops responding, or an error in the effects of a route, stops only the routes concerned while the others play on, and the app starts them again once the device can be opened (or with **Restart Route**).
