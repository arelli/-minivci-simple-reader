# MiniVCI Simple Reader

A free, **read-only** car diagnostics app for Windows. Plug an OBD-II cable into your car and see live engine
data, record drives (with sound from the laptop microphone), play them back, and read fault codes,
readiness monitors and the car's own self-test results.

It never clears codes, writes settings or runs actuator tests: only diagnostic *read* requests are sent.

![Live data](docs/screenshot.png)

## Download and install

1. Go to **[Releases](https://github.com/arelli/minivci-simple-reader/releases/latest)** and download
   `MiniVCI-Simple-Reader-Setup-<version>.exe`.
2. Run it. No administrator rights are needed. Windows may warn that the installer is from an unknown
   publisher (it isn't code-signed): click **More info → Run anyway**.
3. Start **MiniVCI Simple Reader** from the Start menu.

Prefer not to install? Download the portable `.zip`, unzip it anywhere and run `MiniVCI Simple Reader.exe`.

## First steps

1. Plug the cable into the laptop, then into the car's OBD socket (under the dashboard, driver's side).
2. Turn the ignition **on** (the engine can stay off, or start it for idle data).
3. Pick your cable in **Adapter** and press **Connect to car**. *Auto-detect* tries every protocol; the one that
   works is remembered so the next connection is quicker.
4. **Live data → ▶ Start.** Click a reading to graph it (Ctrl+click for up to 6).

## Supported cables

| Cable | How it connects |
|---|---|
| **Mini-VCI** (XHorse and clones, the usual Toyota Techstream cable) | Works out of the box through the bundled open-source driver. It shows up as *Mini-VCI (open driver) on COMx*. If no COM port appears, install the FTDI "VCP" driver from [ftdichip.com](https://ftdichip.com/drivers/vcp-drivers/). |
| **Other J2534 pass-thru cables** (Tactrix OpenPort, Drew Mongoose, VXDIAG, ...) | Install the vendor's driver; the app finds it in the Windows registry. If it isn't listed, use **More → Use a driver DLL…** to point at the vendor's DLL. |
| **ELM327 USB / Bluetooth** | Pair or plug it in. It appears as *ELM327: COMx*. |
| **ELM327 Wi-Fi** | Join the adapter's Wi-Fi network, then pick *ELM327 Wi-Fi: 192.168.0.10:35000* (or set another address under **More → ELM327 Wi-Fi adapter…**). |

## Supported cars

Any petrol or diesel car with an OBD-II / EOBD socket: in practice most cars from 2001 (petrol, EU), 2004
(diesel, EU) and 1996 (US). Supported protocols:

* CAN 11-bit and 29-bit at 500 and 250 kbit/s (most cars from ~2008)
* KWP2000 and ISO 9141-2 on the K-line (many European and Asian cars before ~2010)
* J1850 VPW and PWM (older GM and Ford)

Which readings appear depends on the car: the app asks the engine ECU what it supports and shows only those.

## Features

* **Live data.** About 80 standard readings (rpm, speed, load, coolant, fuel trims, MAP/MAF, O2 sensors,
  timing, catalyst temperatures, fuel rail pressure, ...), plus large gauges and graphs.
  * **Speed:** fast-changing values are read most often. Untick **Poll** on readings you don't need, or use
    **Focus**, to make the rest update faster.
  * **Arrange it your way:** drag rows to reorder them, double-click a name to rename it, and add your own notes.
  * **ⓘ** explains every reading, with typical healthy values.
* **Recording.** Recordings have no time limit and are saved to *Documents\MiniVCI Simple Reader\recordings*.
  **Record sound** also saves the microphone audio and a *Mic level* reading, so you can match noises
  (knocks, squeals) to the data.
* **Playback.** Play/pause at 0.25× to 60× speed, loop, a start/stop range, a timeline, and stacked graphs you
  can zoom and click to jump. Sound plays in sync at 1× speed. You can also export a range to CSV.
* **Fault codes.** Stored and pending codes, the freeze frame and the check-engine light status. On K-line
  cars with a J2534 cable, **Scan other modules** finds other control units (airbag, ABS, body...) and reads
  their codes.
* **Health check:**
  * readiness monitors (the emissions self-tests)
  * O2 sensor test results
  * on-board test results (mode 06) with pass/fail
  * manufacturer extra data where the ECU offers it (for example Toyota K-line ECUs)
* **Vehicle info:** VIN (if the car reports it), calibration IDs, software checksums and monitor counters.

Your settings (names, notes, row order) are kept in `%APPDATA%\MiniVCI Simple Reader`.

## Tips

* **K-line cars are slow by design** (10.4 kbit/s): expect about 10 readings per second in total.
  Untick readings you don't need, or use Focus, to speed up the ones you care about.
* **Readings named "Toyota 21 xx"** are manufacturer-specific values; their meaning is inferred, not documented.
* **Battery voltage** is only shown when the cable can really measure it.

## Run from source

Requires Python 3.10+ on Windows. Use 32-bit Python if your J2534 driver is 32-bit, which most are.

```
py -3-32 -m pip install -r requirements.txt
py -3-32 src\obdread_gui.py
```

There is also a command-line tool: `py src\obdread.py list | live | dtc | probe` (see `--help`).

Tests (any OS, using simulated cables and cars): `python -m unittest discover tests`

## Building the installer

GitHub Actions builds everything on each push. Pushing a tag such as `v1.0.1` publishes a release with the
installer and portable zip. To build locally, run `packaging\build_windows.bat`; it needs 32-bit Python, plus
[Inno Setup 6](https://jrsoftware.org/isinfo.php) for the installer.

## Credits and licence

* MIT licence, see [LICENSE](LICENSE).
* The Mini-VCI J2534 driver in [`drivers/mvci`](drivers/mvci) is based on
  [falcon35180/MVCI-J2534](https://github.com/falcon35180/MVCI-J2534) (MIT), with fixes listed in its README.

**Disclaimer:** use at your own risk, and don't operate the app while driving. Have a passenger use it, or
record and review later.
