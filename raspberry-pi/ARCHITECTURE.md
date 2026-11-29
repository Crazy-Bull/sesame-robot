# Raspberry Pi architecture

The Pi runs one Python application for web controls, movement, camera video,
and controller input. A separate local `pigpiod` process generates the servo
pulses. Both the website and Xbox controller send commands through the same
`Robot` object, so they share calibration, arming, interruption, and stop rules.

```mermaid
flowchart TD
    Browser[Browser on phone or computer] -->|HTTP commands| Web[Flask API and Waitress server]
    Xbox[Xbox paired with the Pi] --> Evdev[Linux evdev backend]
    Evdev --> Controls[Gamepad control logic]
    Web --> Robot[Robot motion worker and watchdog]
    Controls --> Robot
    Motions[Shared motion catalog] --> Robot
    Motions --> Controls
    Robot --> Calibration[Per servo calibration]
    Calibration --> Driver[Pigpio servo adapter]
    Driver -->|Local connection on port 8888| Daemon[pigpiod]
    Daemon -->|Eight GPIO signal wires| Servos[MG90S servos]
    Camera[Pi Camera through CSI] --> Picamera[Picamera2 backend]
    Picamera --> Latest[Latest JPEG frame]
    Latest -->|MJPEG through the web server| Browser
    Robot --> Faces[Browser face preview]
    Faces --> Web
```

The external servo supply powers the motors, with common ground to the Pi.
GPIO carries control signals. The camera uses CSI, and controller pairing is
managed by the operating system's Bluetooth service.

## Module responsibilities

| File | Responsibility |
| --- | --- |
| [`__main__.py`](sesame_pi/__main__.py) | Parses CLI arguments, assembles services, starts them, and closes resources. Supports serving, single-servo calibration, and controller discovery. |
| [`motions.py`](sesame_pi/motions.py) | Loads the exported motion catalog once. Derives continuous commands and finite poses from its data, shared by execution, controller validation, and the browser API. |
| [`robot.py`](sesame_pi/robot.py) | Owns robot state and motion execution. Serializes servo writes, interrupts old motions, handles source ownership, and runs the continuous-motion watchdog. |
| [`config.py`](sesame_pi/config.py) | Validates GPIO assignments and servo calibration. Converts a requested angle into a limited pulse width. |
| [`drivers.py`](sesame_pi/drivers.py) | Sends pulses to local pigpiod or records them in simulation. |
| [`web.py`](sesame_pi/web.py) | Exposes robot commands, status, settings, face previews, camera snapshots, and live video as HTTP endpoints. |
| [`templates/index.html`](sesame_pi/templates/index.html) | Contains the page, CSS, and browser JavaScript. Sends hold/release heartbeats, polls status, builds pose buttons from the API, and displays video. No separate frontend build is required. |
| [`gamepad.py`](sesame_pi/gamepad.py) | Separates Linux device access from controller decisions. Maps normalized input to robot commands and handles discovery, reconnection, deadman controls, and configurable buttons. |
| [`camera.py`](sesame_pi/camera.py) | Separates Picamera2 capture from frame buffering and web streaming. Also provides a labelled test pattern in simulation. |
| [`faces.py`](sesame_pi/faces.py) | Animates the original face artwork for the browser preview. It does not drive a physical OLED. |

## What happens when you request movement

1. The browser sends a command over HTTP, or the gamepad reader converts its
   latest input snapshot into a command.
2. `Robot.command()` checks the command, arming state, and current control owner.
   A new motion invalidates the previous motion's control token.
3. One motion worker plays the selected motion's intro events. Continuous
   commands then repeat their loop events; finite poses finish once.
4. For each servo event, `ServoConfig.target()` applies reversal, trim, and
   mechanical angle limits, then converts the result into a pulse width using
   the measured minimum, neutral, and maximum pulses.
5. The servo adapter sends that pulse width to pigpiod, which generates the
   repeating signal on the assigned GPIO. The same worker can interrupt waits
   when another command or Stop arrives.

The application reports commanded targets. MG90S servos do not send measured
joint positions back to this code, and it has no balance or physics controller.

## Concurrency and stopping

The application has a motion worker and a separate watchdog thread. Optional
gamepad input runs in another thread. Camera capture and encoding are handled
by its backend; simulated capture uses its own worker. Waitress serves HTTP
with eight threads.

The robot's condition lock serializes state changes with servo writes. Its
generation tokens ensure an old browser release or disconnected controller
cannot cancel a newer owner's motion. The website can take over gamepad
motion; the gamepad waits while a website motion is active.

Continuous motion needs heartbeats, with a default timeout of 0.8 seconds.
The browser renews while a direction is held, and the gamepad renews its own
movement while valid input is being read. Bluetooth loss detection also
depends on when the OS reports the disconnect.

Hardware starts disarmed, and all eight servo calibration flags are required
to arm. Stop holds the last targets. Disarm, emergency release, and normal
application shutdown disable servo pulses. An abrupt process kill can leave
the independent daemon producing pulses, so the physical servo power switch
remains necessary.

## Camera video takes a separate path

Picamera2 encodes JPEG frames into a shared latest-frame buffer. Browser
streams read the newest frame rather than accumulating a queue of old video.
Snapshots read that same buffer. At most two streaming viewers are accepted,
leaving HTTP workers available for controls. A failed camera is reported
without disabling robot control.

The stream is local MJPEG; this implementation does not record footage or
upload it to a cloud service. The HTTP application has no login and is intended
for a trusted local network.

## Configuration and replaceable hardware

`config.json` stores the particular robot's pins, servo measurements, angle
limits, trims, and timing defaults. `gamepad.json` optionally overrides button
and axis mappings. Both local files are ignored by Git so pulling code updates
does not replace calibration.

For another controller supported by Linux input, change the mapping first.
For a different input transport, replace `EvdevBackend` while retaining
`GamepadControl` and its normalized `InputState` contract. For another camera,
replace the camera backend that starts JPEG output and closes the device.
Servo implementations use `write`, `release`, and `close`; the motion worker
does not depend directly on the pigpio library.

Simulation uses the same robot logic with an in-memory servo adapter and,
when requested, a clearly labelled camera test pattern. Hardware libraries
are imported when their hardware operations are requested.

## Original firmware and development tools

The Pi runs committed JSON under `sesame_pi/assets`, rather than Arduino
firmware. `tools/export_assets.py` is a development tool: it captures the
original C++ movement sequences with a host compiler and extracts face artwork
and animation rates. It reads `firmware/movement-sequences.h`,
`firmware/face-bitmaps.h`, and `firmware/sesame-firmware-main.ino`.

Those source files remain useful for reproducing and checking the assets.
The ESP32 captive portal and OLED driver do not run on the Pi. `sources.json`
records source hashes for the exporter and is excluded from the installed
Python package. Mechanical files and original build guides also remain in the
repository as reference material.

`tests/` checks calibration, motion cancellation, ownership, faults, camera
buffering, and controller behavior with simulated or substituted hardware.
These checks do not replace measurements on the actual Pi and assembled robot.

`deploy/` contains the optional systemd services. They supervise pigpiod and
the application as two processes; neither service automatically arms the robot.
