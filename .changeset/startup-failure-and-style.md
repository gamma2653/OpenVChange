---
"openvchange": patch
---

If OpenVChange cannot open its window, it now says why in a message box, naming the log file that holds the details, instead of closing without a word. A style asked for on the command line (`-style windows`) or in `QT_STYLE_OVERRIDE` is now used instead of being replaced by Fusion, and `--help` says that options it does not know are passed on to Qt.
