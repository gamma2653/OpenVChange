---
"openvchange": patch
---

Saving a preset to a file now adds `.json` when the name lacks it, so **Load Preset** finds the file again, and asks before replacing a file of that name. A scene or preset whose name has an accent is no longer replaced without asking on macOS. A chosen device that is unplugged is no longer forgotten when **Show all devices** is switched, and **Add Route** copies it too. The meters of a route that stopped while others play on no longer stay lit. Names that look like markup are shown as written in the routes overview. A settings file far too large to be one is set aside instead of being read, and on Linux a relative `XDG_CONFIG_HOME` is ignored.
