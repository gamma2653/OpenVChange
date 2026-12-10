---
"openvchange": patch
---

A settings file that cannot be used is now kept as settings.json.bad instead of being replaced by the defaults when the window closes; a settings file that cannot be read or renamed is no longer saved over at close, settings files nested too deeply or holding numbers too long no longer stop the app from starting, UTF-16 settings files load, and a shortcut change that also loses the old shortcut now says so.
