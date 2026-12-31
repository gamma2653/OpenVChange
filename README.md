# OpenVChange

A real-time voice changer and audio router for Windows. It takes audio from an input device, such as a microphone, runs it through a chain of effects, and sends the result to an output device. Pointed at a virtual audio cable, the output becomes the microphone of any other application. Several inputs can be routed to several outputs at once, each route with effects of its own.

## Download

Ready-made builds for Windows are on the [Releases](https://github.com/gamma2653/OpenVChange/releases) page. Download `OpenVChange-<version>.exe` and run it; there is nothing to install. It is not code-signed, so Windows SmartScreen warns the first time. Choose **More info**, then **Run anyway**.

## Features

### Effects

The signal passes through the effects in this order. Each can be switched off or left at its neutral setting.

| Effect | What it does | Range |
|--------|--------------|-------|
| Noise reduction | Turns down steady background noise, such as a fan or hiss, also while someone speaks. It learns the noise by itself, best during pauses; a tone held for longer than about 1.5 s counts as noise too | Reduction 0 to 40 dB, buffer length 10, 20, 40 or 80 ms |
| Expander / gate | Turns the signal down while it is quieter than the threshold, to hide background noise between words | Threshold 0 to 20 %, ratio 1.5:1 to 10:1, attack 1 to 50 ms, release 20 to 500 ms |
| High-pass filter | Removes rumble | 20 to 500 Hz. At 20 Hz it leaves the sound as it is |
| Low-pass filter | Removes hiss and harshness | 1 to 20 kHz |
| Bass | Raises or lowers everything below 250 Hz | -128 to +128 dB |
| Treble | Raises or lowers everything above 4 kHz | -128 to +128 dB. At a sample rate of 8 kHz, which headsets use during calls, nothing lies above 4 kHz and it leaves the sound as it is |
| De-esser | Turns down harsh "s" and "sh" sounds, and nothing else | Threshold -40 to 0 dB, reduction up to 12 dB |
| Compressor | Evens out loud and quiet passages | Threshold -40 to 0 dB, ratio 1:1 to 20:1, attack 1 to 100 ms, release 10 ms to 1 s, makeup up to 24 dB |
| Pitch | Raises or lowers the voice | -12 to +12 semitones |
| Formant | Moves the resonances of the voice without changing its pitch: down sounds like a larger person, up like a smaller one. Can also keep them in place while the pitch is shifted, which avoids the sound of a tape played at the wrong speed | -12 to +12 semitones |
| Delay | Holds the signal back, for example to match a video | 0 to 10 s |
| Gain | Overall volume | -100 to +100 dB |

A soft clipper at the end keeps the output from exceeding full scale however the effects are set.

### Presets

- Eight built-in presets: Neutral, Clean voice, Radio announcer, Telephone, Deep voice, Giant, Higher voice, and Chipmunk
- Presets of your own. **Save Preset**, then **Save to My Presets**, keeps the settings of the route shown under a name. Your presets are listed below the built-in ones, after a line, and are chosen in the same way. Saving under a name you already use asks before replacing that preset
- **...** next to the list renames or removes the preset of yours that is shown. Removing it deletes its file; the routes keep their settings
- A preset of yours holds the effects of a route, as a built-in preset does: **Enable Effects**, the buffer size, and the pitch voices are not saved in it, and choosing it leaves them as they are. A preset file copied into the folder that does have them still sets them, as **Load Preset** does
- Your presets are files in the `Presets` folder beside the settings (see [Where settings are kept](#where-settings-are-kept)), one `.json` file each, named after the preset. A preset file copied there is in the list the next time the list is opened. A file there that cannot be used, or that has the name of another preset there (whatever the case of its letters, and however an accent in it is stored), is left out, and the status line says which one and why
- A name can be up to 60 characters long. It cannot contain `< > : " / \ | ? *`, end with a full stop, be a name Windows keeps for a device (such as `CON`, `NUL` or `COM1`), be the name of a built-in preset, or be **Custom**, which the list shows when no preset is in use. These rules hold on macOS and Linux too, so that a preset file made there can be copied to Windows
- **Save Preset**, then **Save to File**, and **Load Preset** save and load a preset file anywhere else, for example to share it. The file dialogs open in the folder used last, also after a restart. A name typed without `.json` gets it, since **Load Preset** lists only such files; if a file of that name is there, the app asks before replacing it. A preset file is plain JSON, about a kilobyte. A file larger than 64 KB is not a preset: it is refused without being read whole, whether it is loaded or in the `Presets` folder
- The preset list shows which preset is in use, built-in or your own, and **Custom** once a setting has been changed. **Enable Effects**, the buffer size, and the pitch voices do not count as a change

### Routing

- A **route** is an input device, a full set of effects, and an output device. Each route has a tab of its own, with its own **Main**, **Dynamics**, and **Advanced Settings** tabs inside: nothing is shared between routes but Start and Stop, and **Show all devices** and **Refresh**, which are on the **Main** tab of every route but apply to all of them. **Add Route** makes another, starting as a copy of the route shown
- One input to several outputs: two routes with the same input and different outputs, each with its own effects. A microphone can go to the headphones untouched and to a virtual cable with a changed voice
- Several inputs to one output: two routes with the same output. They are mixed, and the mix is kept below full scale
- Devices with more than one channel can be used a channel at a time, on the way in and on the way out. That is how the many inputs and outputs of a routing matrix such as [VB-Audio Matrix](https://vb-audio.com/Matrix/) are reached. **All** takes every channel of an input, mixed, and plays on every channel of an output
- The preset list and the preset buttons act on the route whose tab is shown
- Double-click the tab of a route to give it a name, such as *Discord* or *Headphones*. The tab and the messages about that route use it. Leave the name empty to go back to the number. Names can be changed at any time, also while audio is running
- Routes cannot be added, removed, or rewired while audio is running
- There can be up to 64 routes, the most that a scene or the saved settings hold. **Add Route** is greyed out once there are that many
- **Volume**, beside **Mute**, sets how loud a route plays, from 0 to 100 %. It acts after the effects, and also while **Enable Effects** is off, and leaves the other routes as they are. It can be changed at any time, also while audio is running; a change is faded in over one buffer, so it does not click. It is remembered between launches and saved in scenes. Like Mute, it is not part of a preset: choosing a preset or **Reset to Defaults** leaves it alone, and **Add Route** starts the new route at 100 %. The **Gain** of the effects is still the way to make a route louder
- **Mute**, under the meters of a route, silences that route alone. Nothing of it is played, while its input meter still shows what comes in and the other routes play on. Its effects keep running, so unmuting picks up at once. The tab of a muted route says *(muted)*. Mute can be switched at any time, also while audio is running, and is remembered between launches. It is not part of a preset
- **Restart Route**, beside it, starts one route again while audio runs, without stopping the others: its devices are opened again, its effects start clean, its dropouts count from zero, and a buffer size or number of pitch voices that a preset or **Reset to Defaults** gave it while audio ran takes effect (the two controls themselves are locked while audio runs). One stream carries every route on a device, so another route on the same input or output pauses for a moment too, and the status line names it. If a device cannot be opened again (another program holds it, or it is gone), the routes on it wait for it while the others play on, as for a device that stops responding (see [Devices](#devices)). **Restart Route** also starts a route that stopped after an error or that waits for a device
- **Routes > Overview...** shows every route at a glance, grouped by input. Each input, such as a microphone or the end of a virtual cable an application plays into, is listed with the routes that take it, the output each one goes to (and the channel, where one is picked), and the state of each route: *running*, *stopped*, or *waiting for a device*, and whether it is *muted*, turned down (*volume 40 %*) or has its *effects off*. Virtual cables carry the plug icon there too. A device that is not plugged in now is marked *(not listed)*. The overview keeps up while it is open, also while audio runs. Double-click a route to show its tab

### Scenes

A **scene** is a whole setup kept under a name: every route, with its name, its devices and channels, whether it is muted, its volume, and its effect and voice settings (everything a preset holds, plus **Enable Effects** and the pitch voices). Use one per occasion, such as *Stream* or *Late call*, and switch between them in one step.

- **Scenes > Save Scene...** saves the routes as they are. Saving under a name already in use asks before replacing that scene
- **Scenes > Load Scene** lists your scenes; choosing one replaces every route with those of the scene, adding or removing tabs as needed. A scene is only loaded when you choose it, never when the app starts
- **Scenes > Rename Scene** and **Scenes > Delete Scene** rename a scene or delete its file. Deleting a scene leaves the routes as they are
- Devices are found again by their name (and audio system, such as WASAPI), as after a restart. If one is not plugged in, the scene still loads, the status line names the device and the route, and which device is selected in its place, and the device is selected again once it is back. A device without the channel the scene uses is selected with **All**, and the status line says so
- Loading a scene while audio runs asks first. Audio then stops, the scene is loaded, and audio starts again on its routes, unless one of its devices is missing or it names no device for a route: then it stays stopped until you press **Start**
- The buffer size is not part of a scene, since it suits the computer rather than the setup: loading a scene leaves it as it is. Neither are the keyboard shortcuts
- **Show all devices** is saved with a scene and set again when it is loaded, since its devices were chosen with it
- A setting missing from a scene file (one written by hand, or saved before that setting existed) is set to its default when the scene is loaded, so a scene always loads the same way
- A scene that cannot be used (damaged, or saved by a newer version of OpenVChange) is not loaded, nothing changes, and the status line says why, naming the route and the setting at fault
- Scenes are files in the `Scenes` folder beside the settings (see [Where settings are kept](#where-settings-are-kept)), one `.json` file each, named after the scene. A scene name follows the same rules as a preset name, without the built-in names

### Devices

- Any input and output device on the system can be used
- Only WASAPI devices are listed by default, since that is the low-latency interface on Windows. **Show all devices** lists the others too. Where there is no WASAPI (macOS, Linux), every device is listed
- Virtual cables are marked in the device lists with a small plug icon. Hovering over one says which cable it is and what that end of it is for, and the log names the cables among the devices found. See [Virtual cables](#virtual-cables) for the cables that are recognised
- **Refresh** finds devices that were plugged in after the app was started. If a device a route used is gone, the status line says so and names the device selected in its place. Once the device is back, it is selected again, unless you picked another device in the meantime or started audio on the one in its place. Switching **Show all devices** meanwhile does not count as picking one, and **Add Route** gives the new route the device you chose too
- If the audio system cannot be asked for devices (for example while Windows restarts its audio service), the lists are left empty and the status line says why. **Start** gives the same reason. The next **Refresh**, device change, or reconnect attempt tries again, and selects the devices that were chosen once they are listed. This holds when the app opens too: the window still opens, and the devices used last time are selected once the audio system answers
- A device a route used last time that is not plugged in when the app starts is reported in the status line (which device of which route was not found) and kept in the same way: it is selected again once it is back, and closing the app remembers it rather than the device shown in its place, unless you picked another device or started audio on that one
- The sample rate is chosen to suit every device in use, including a device set to a rate such as 88.2 or 192 kHz in Windows. If the devices have no rate in common, the status line says which rate each is set to. A device that cannot be opened at all, for example because another program holds it, is named with the reason
- If a device is unplugged or stops while audio runs, only the routes that use it stop; the other routes play on. The status line names the device, and the tabs of those routes say *(waiting)*. The app tries the device again every 2 seconds, and at once when Windows reports a device change, and starts those routes again as soon as it can be opened, for up to a minute. It never starts a route on another device in place of the lost one. While other routes play, the app can only open the device again where it was: one that comes back as a different device (on another USB port, say) is found after **Stop** and **Refresh**. If it does not come back in time, the tabs say *(stopped)*, and **Restart Route** tries again
- If no route is left playing, audio stops and the status line names the device. The app then looks for every device every 2 seconds and starts again on the same devices as soon as they are all back, for up to a minute. Until then the routes stay locked; **Stop** gives up waiting and says which device is not back
- If the effects of a route fail, that route stops, its tab says *(stopped)* and the status line says why. The other routes play on, and **Restart Route** starts it again. If it was the last route playing, audio stops
- Devices plugged in or removed while audio is stopped are found without pressing **Refresh**, and the status line names them (Windows only). A change while audio runs is taken in at **Stop**, or when audio stops after an error

### Interface

- Level meters for input and output, on a decibel scale, with a marker for the highest recent peak and a light that shows clipping
- **Dropouts**, under the meters, counts how many times the audio of the route skipped since audio last started (**Start**, or a reconnect after a lost device): a device asked for audio that was not ready, or audio came faster than it was taken. If it keeps counting, raise the buffer size under **Advanced Settings**
- **Enable Effects** switches the whole chain of a route off and passes its input through untouched. Switching it back on starts the effects afresh: nothing said before is played again through the delay or the pitch shifter
- A keyboard shortcut can do the same from any application, for use in the middle of a game or a call. Set it under **Advanced Settings**, and turn it off there with **Remove**; each route can have one. Windows only
- A shortcut with Shift and a digit, such as Ctrl+Shift+1, is recorded as that digit, whatever symbol the keyboard types with Shift
- The routes, with their names, devices, settings, shortcuts, volume, and whether they are muted, are remembered between launches
- A remembered shortcut that cannot be used when the app starts (another application has it) is named in the status line and kept: it is tried again at the next start, until you set another one or press **Remove**
- Problems are shown in the status line: a device that could not be opened or that stopped while running, a preset that could not be read, a shortcut that is already taken. Hover over it to read a message that does not fit
- **Open Log Folder**, at the foot of **Advanced Settings**, opens the folder of the log, where everything the status line said is kept with more detail. See [The log](#the-log)

## Virtual cables

A virtual cable is a driver that adds a pair of devices: whatever is played into one end comes out of the other. OpenVChange uses them in two ways:

- **Into another application.** A route plays into a cable, and the application (Discord, OBS, a game) takes the other end as its microphone. This is how a changed voice reaches a call.
- **Out of another application.** An application plays into a cable instead of a real device, and a route takes the other end as its input and sends it on to the device of your choice, with effects, volume and mute of its own. With a cable per application, each application can go to its own device, or several can be mixed into one.

### Cables that are recognised

These are marked in the device lists. A cable that is not in this list, or that you renamed, works all the same: it is just not marked.

| System | Cables |
|--------|--------|
| Windows | [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) (also Cable A+B and C+D), Hi-Fi Cable, [Voicemeeter](https://vb-audio.com/Voicemeeter/) (every edition), [VB-Audio Matrix](https://vb-audio.com/Matrix/) and Matrix Coconut, and other VB-Audio virtual devices; Virtual Audio Cable; Voicemod |
| macOS | BlackHole, VB-Cable for Mac, Loopback (under its default name, Loopback Audio), Soundflower, Background Music |
| Linux | The ALSA loopback card (`snd-aloop`), and PulseAudio or PipeWire null sinks where they are listed |

Cables are recognised by the names their drivers give their devices, since no driver says that a device is virtual.

### When no cable is found

- If devices are listed but none of them is a virtual cable, the **Main** tab of every route says so under the device lists, and says how to get one on your system: VB-Audio Virtual Cable on Windows (restart after installing it), BlackHole on macOS, the ALSA loopback card on Linux. The same note is at the foot of **Routes > Overview**. If a cable is listed only under an audio system that is hidden (MME, say), the note tells you to tick **Show all devices** instead
- If the cable a route was set to is not listed now (at launch, after **Refresh**, from a scene, or while audio waits for it), that route's tab and the overview name it and say how to bring it back: install it again (and restart, on Windows), or choose another device. On Linux the loopback card is gone after a restart unless the system loads it at boot: `sudo modprobe snd-aloop` loads it again. The status line still says which device was not found, as for any device

### Windows: a changed voice into another application

To route processed audio into other applications (Discord, OBS, games, etc.), install **[VB-Audio Virtual Cable](https://vb-audio.com/Cable/)**. This creates a virtual audio device that acts as a bridge:

1. Download and install [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) (free)
2. Restart your computer after installation
3. In OpenVChange:
   - Set the input of **Route 1** to your physical microphone
   - Set its output to **CABLE Input (VB-Audio Virtual Cable)**
4. In your target application (Discord, OBS, etc.):
   - Set the input/microphone to **CABLE Output (VB-Audio Virtual Cable)**

This routes your microphone through OpenVChange's processing pipeline and into whatever application you choose.

To hear yourself as well, press **Add Route** and, on the **Route 2** tab, set the output to your headphones. It starts with the same effects as Route 1; switch **Enable Effects** off for it to hear your own voice unchanged while the application gets the changed one.

### Windows: an application through OpenVChange to a device of your choice

1. Install a cable for each application to route on its own: VB-Audio Virtual Cable gives one, Cable A+B and C+D two more each, and Voicemeeter or VB-Audio Matrix give several
2. Send the application to the cable. On Windows 11, open **Settings > System > Sound > Volume mixer** while the application plays sound, and set its **Output device** to the cable's input end (for example **CABLE Input**). On Windows 10 the same is under **Settings > System > Sound > App volume and device preferences**. Many applications also have an output setting of their own
3. In OpenVChange, set the input of a route to the cable's other end (**CABLE Output (VB-Audio Virtual Cable)**) and its output to the device that should play the application: headphones, speakers, or another cable. Switch **Enable Effects** off to pass it through unchanged, and use **Volume** and **Mute** to mix it with the other routes
4. Press **Start**

The many inputs and outputs of VB-Audio Matrix are channels of a few devices: pick a channel on each side of the route, as described under [Routing](#routing).

### macOS and Linux

OpenVChange is mostly tested on Windows; these steps have not been checked on a Mac or on Linux.

- **macOS.** Install [BlackHole](https://existential.audio/blackhole/) or VB-Cable for Mac. macOS has no output setting per application: choose the cable in the application's own audio settings, or make it the output of the whole system under **System Settings > Sound > Output**. Then set the input of a route to the cable and its output to your speakers or headphones. macOS asks whether OpenVChange (or the terminal it runs from) may use the microphone the first time it opens an input, and a cable counts as one
- **Linux.** `sudo modprobe snd-aloop` adds an ALSA card named Loopback, listed as `Loopback: PCM (hw:N,0)` and `Loopback: PCM (hw:N,1)`: what is played on one comes out of the other. Send the application to it (with PulseAudio or PipeWire, `pavucontrol` moves an application's stream to the Loopback card), and route the other end to a device of your choice. PortAudio reaches devices through ALSA, so a PulseAudio or PipeWire null sink is only listed by name where the system exposes it to ALSA

## Requirements

- Python 3.10 to 3.14 (the locked PySide6 supports no later version)
- Windows, where the app is used and the ready-made builds are made. The keyboard shortcut that works from other applications, and finding devices plugged in without **Refresh**, are Windows only
- macOS and Linux: the tests and the start-up check pass there on every pull request (see [Development](#development)), but the app has not yet been used on them with real audio devices. There are no ready-made builds for them; run it from source

## Installation

```bash
# Clone the repository
git clone https://github.com/gamma2653/openvchange.git
cd openvchange

# Install with Poetry
poetry install
```

On macOS and Linux, PyAudio is built from source while it is installed, against PortAudio, which has to be there first:

```bash
brew install portaudio                 # macOS, with Homebrew
sudo apt-get install portaudio19-dev   # Debian and Ubuntu
```

If the build on a Mac cannot find `portaudio.h`, say where Homebrew put it: `CFLAGS="-I$(brew --prefix portaudio)/include" LDFLAGS="-L$(brew --prefix portaudio)/lib" poetry install`.

## Usage

```bash
poetry run openvchange
```

Or after installation:

```bash
openvchange
```

OpenVChange uses Qt's Fusion look. Options it does not know are Qt's own and are passed on to Qt, so `openvchange -style windows` (or the `QT_STYLE_OVERRIDE` environment variable) picks another look Qt has. A style Qt does not have keeps Fusion. `openvchange --help` lists OpenVChange's own options.

### Controls

1. **Set up the routes.** On the tab of a route, choose its input and its output. Press **Refresh** if a device is missing. **Add Route** adds another tab; the cross on a tab removes its route.
2. **Choose a preset,** or set the effects by hand. With several routes, open the tab of the one to change first. The **Main** tab has the tone and pitch controls, the **Dynamics** tab has the noise reduction, expander, compressor, and de-esser.
3. **Start.** Watch the meters. If the red light on the input meter comes on, turn the microphone down. If the one on the output meter comes on, turn the gain down.
4. **Stop** ends processing. **Reset to Defaults** returns every setting of the route shown to neutral.

Settings can be changed while audio is running, with two exceptions. The buffer size and the number of pitch voices, both under **Advanced Settings**, are locked while audio runs and take effect at the next start. A preset that holds them (**Load Preset**, or a preset file of yours that has them) or **Reset to Defaults** can still change them while audio runs; they then take effect at the next start, or at once for that route with **Restart Route**. Both belong to a route; a device that two routes use with different buffer sizes is opened with the larger one.

### Delay through the app

Every buffer of audio takes its own length to collect, which is 21 ms at the default size of 1024 samples. Smaller buffers lower the delay and raise the risk of dropouts. On top of that, the pitch shifter adds between 40 and 110 ms while the pitch is shifted, formant control adds about 20 ms while it is in use, and noise reduction adds its buffer length.

The **Buffer Length** of the noise reduction is how much audio it looks at together, and has nothing to do with the buffer size under **Advanced Settings**. A longer one removes more of the noise that lies between the tones of a voice, but adds more delay and can blur sudden sounds. It can be changed while audio runs; the noise is then learned again, which takes a moment.

A single route runs both of its devices as one stream. More routes run each device on its own, and since no two devices keep exactly the same time, the audio waits in a queue between them. That adds one to two buffers of delay, or about 20 ms if the buffers are shorter than 10 ms. For the shortest delay with several outputs, lower the buffer size.

### Where settings are kept

In `settings.json`, in the `OpenVChange` folder under your application data folder. On Windows that is `%APPDATA%\OpenVChange`, on macOS `~/Library/Application Support/OpenVChange`, and on Linux `$XDG_CONFIG_HOME/OpenVChange`, which is `~/.config/OpenVChange` unless that variable is set to a full path. Deleting the file returns the app to its defaults. If the file cannot be used (for example after a mistake while editing it by hand), the status line says what is wrong and in which route (such as `the "shortcut" of route 2 is not text`), and the app starts with its defaults and renames the file `settings.json.bad` (replacing an earlier one), so it is not lost when the window closes. To use it again, close the app first, then mend it and rename it back: closing the window saves the settings in use as `settings.json`. If the file cannot be read (another program holds it) or cannot be renamed, the app leaves it as it is and does not save its settings when the window closes, so the file is not written over.

The settings are saved when the window closes, and also when Windows signs out or shuts down while the app is open.

Your presets are in the `Presets` folder beside it, `%APPDATA%\OpenVChange\Presets` on Windows, one `.json` file each. Your scenes are in the `Scenes` folder, `%APPDATA%\OpenVChange\Scenes`, one `.json` file each with a `version` number. Deleting `settings.json` leaves both alone.

### The log

OpenVChange writes what happens while it runs to `openvchange.log`, beside `settings.json` (`%APPDATA%\OpenVChange\openvchange.log` on Windows). The log holds:

- each start, with the version, the system, and every device found;
- when audio starts and stops, at which sample rate and on which devices;
- a device that stops responding, and each attempt to reconnect;
- devices plugged in or removed;
- every message of the status line;
- the details of any error, including an error nothing else caught. When such an error happens in the window itself, it is also named in the status line, with where the log is.

If the window cannot be opened at all, OpenVChange says so in a message box (`OpenVChange could not start: ...`), names the log file that holds the details, and closes. Started from a console, it also prints the message there; without a display (Qt's `offscreen` or `minimal` platform) it only prints it.

It holds no audio. When something goes wrong, this is the file to read, or to attach to a bug report. Read it before you share it: it names your devices, routes, and preset files.

**Open Log Folder**, at the foot of **Advanced Settings**, opens the folder, and the status line names the file. Hover over the button to see the path.

The log is kept small. Once it reaches about 1 MB, it is renamed `openvchange.log.1`, and an earlier `.1` becomes `.2`. At most three files, about 3 MB, are kept.

If the folder cannot be written, the app runs without a log: the button is greyed out, and its tooltip says why. If another program has the file open, so that it cannot be renamed, the app keeps writing to it and tries again later, so until then the file can grow past 1 MB.

Run from source with `poetry run openvchange`, the app writes the same log, and errors nothing caught are also printed in the console. Other warnings and errors go only to the log.

### One copy at a time

OpenVChange runs once per user. Started again while it runs, it says that it is already running, with the number of its process, and the second copy closes without touching your settings, presets or devices (it only notes in the log that it did not start): two copies would each save their settings when closed, and the one closed last would undo what was changed in the other. If the window cannot be found, look for it on the taskbar (in the Dock on macOS), or end OpenVChange in Task Manager (Activity Monitor on macOS, the system monitor on Linux). Started from a console, the second copy also prints the message there; without a display (Qt's `offscreen` or `minimal` platform) it only prints it, since a message box there could never be closed.

While it runs, it holds `openvchange.lock` beside `settings.json`, and removes it when it closes. One left behind by a crash or a power cut is not in the way: the next start finds that no running copy holds it, and takes it over, also when the process number it names now belongs to another program. If the settings folder cannot be written, the app starts anyway, without this guard.

## Building a Standalone Executable

PyInstaller is included as a dev dependency. To produce a self-contained Windows build that does not require Python:

```bash
poetry install --with dev
poetry run pyinstaller openvchange.spec
```

The executable is not code-signed, so Windows SmartScreen warns the first time it is run. Signing needs a certificate, which this project does not have.

The result is a single self-contained `dist/OpenVChange-<version>.exe`, where the version comes from `pyproject.toml`. The spec file trims unused Qt modules, so the build is roughly 34 MB. Because it is a one-file build, the exe unpacks itself to a temp directory on launch, so the first window takes a few seconds to appear.

To check the build:

```bash
poetry run python scripts/check_exe.py
```

It checks that `dist/OpenVChange-<version>.exe` is there, that Windows shows the name and version it was built for under **Properties > Details**, and that it starts. It starts the exe with a new, empty settings folder, so your own settings and presets are neither read nor changed, and with a temp folder of its own for the exe to unpack into, which it removes afterwards. It waits up to a minute for the main window (`--timeout` changes that), checks that it is still running a few seconds later, and then ends it. It looks for the window on the desktop, so run it in a normal Windows session. OpenVChange may be open meanwhile. Give another path to check an executable elsewhere.

The CI builds and checks the executable too (`./scripts/ci.ps1 package` for that alone).

## Development

```bash
poetry install --with dev
poetry run ruff check .   # lint
poetry run pytest         # test
poetry run openvchange --smoke   # start the app without a display, check it, and close it
poetry run python scripts/benchmark.py   # time the effects against the real-time budget
```

The tests run without a display and never open a real audio device, so they are safe to run anywhere.

`--smoke` starts the app as a user would, but without a display (Qt's offscreen platform, unless `QT_QPA_PLATFORM` names another) and without waiting for input. It works in a temporary folder of its own, so your settings, presets and log are neither read nor changed, and it can run while the app is open. It checks that a second copy would be refused, builds and shows the window, lets it run for half a second, closes it, and builds it again from the settings it saved. It opens no audio stream. It exits with 0 when all went well; otherwise it prints what failed and exits with 1.

Before a change is merged, `./scripts/ci.ps1` runs lint, the tests and the smoke check on the developer's own computer, on Windows and on Linux (in Docker), each on Python 3.10 (the oldest the project supports) and 3.12 (the one releases are built with). A few tests check what exists only on Windows (the messages Windows sends for a shortcut or a device change, the version details of the exe, and how `scripts/check_exe.py` starts the exe, gives it folders of its own and ends it) and are skipped elsewhere. Passing on Linux means the code runs and the window opens there without a display; it does not mean audio has been tried on it. Nothing is tested on macOS. It also checks that the version is the same in every file that holds it.

Before you open a pull request or report a bug, read [CONTRIBUTING.md](CONTRIBUTING.md).

## Releasing

The version and the changelog are made from changesets: small files in `.changeset/` that describe a change and say whether it is patch, minor, or major. Write one by hand, as [`.changeset/README.md`](.changeset/README.md) shows, and commit it along with your change. After that, releases are automatic:

1. Pushing to `main` with pending changesets opens or updates a **Version OpenVChange** pull request. It bumps the version everywhere it appears and writes `CHANGELOG.md`.
2. Merging that pull request, once the commit on `main` is signed as having passed CI (if it is not, run `./scripts/ci.ps1` on `main` and push), builds the Windows executable, checks that it starts (`scripts/check_exe.py`), and publishes a GitHub release tagged `v<version>`, with the executable attached and the changelog entry as release notes.

Versions below 1.0.0 are published as pre-releases. The workflow is `.github/workflows/release.yml`; what it shares with other projects is in [gamma2653/workflows](https://github.com/gamma2653/workflows).

## Technical Details

| Parameter | Value |
|-----------|-------|
| Sample rate | The first of 48, 44.1, 96, 32, 22.05, and 16 kHz that every device in use supports, otherwise the rate a device is set to, if every device supports it |
| Buffer size | 128 to 4096 samples, 1024 by default |
| Audio format | 16-bit PCM |
| Channels | Each route is mono. It can take one channel of a device or all of them mixed, and play on one channel or on all |
| Filters | Second-order, from the Audio EQ Cookbook by Robert Bristow-Johnson. High-pass and low-pass are Butterworth |
| Pitch shift | Delay line read by 1 to 8 crossfaded voices, 4 by default. Each starts where its waveform lines up with the one before |
| Formant shift | Spectral envelope from the cepstrum, moved frame by frame. Frames of 1024 samples at 48 kHz |
| Noise reduction | Wiener filter on overlapping frames as long as the buffer length. The noise at each frequency is estimated from its quietest moment in the last 1.5 s |
| Processing time | About 2 ms per route and 1024-sample buffer with every effect on, which is 8 % of the time available |

### Signal Flow

Input → Noise Reduction → Expander → High-Pass → Low-Pass → Bass → Treble → De-esser → Compressor → Pitch → Formant → Delay → Gain → Soft Clip → Output

## Dependencies

- **PySide6** — Qt GUI framework
- **PyAudio** — Audio I/O streaming
- **NumPy** — Signal processing

## License

See LICENSE file for details.
