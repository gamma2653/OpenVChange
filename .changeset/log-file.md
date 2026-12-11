---
"openvchange": minor
---

OpenVChange now keeps a log, `openvchange.log` beside `settings.json`, capped at about 3 MB. It records each start with its version and the devices found, when audio starts and stops, a device that stops responding and each attempt to reconnect, every status message, and the details of any error, including ones nothing else caught. **Open Log Folder**, under **Advanced Settings**, opens its folder. An error nothing handled is now named in the status line, with where to read more.
