# EIT scan kit

Electrical impedance tomography of a 100 mm gel tank, with eight electrodes, an oscilloscope and an
Arduino. This folder has everything for taking the data: the scan window, a setup check, the Arduino
sketch, and double-click scripts to install and start it all. No typing Python commands.

**Website:** [liamlts.github.io/eit-scan-kit](https://liamlts.github.io/eit-scan-kit/), with the
[practice page](https://liamlts.github.io/eit-scan-kit/web/) (runs in a browser, nothing to install) and this
manual as a [PDF](https://liamlts.github.io/eit-scan-kit/docs/HOW_TO_SCAN.pdf).

![The scan window: plain water in the centre well against a gel baseline](docs/scan_window.png)

## Quick start

1. **Practice** on the [practice page](https://liamlts.github.io/eit-scan-kit/web/), or in the scan window
   with "Practice: simulated tank".
2. **Install:** double-click `Setup (run once)`. On Windows, install Python 3 first (below).
3. **Check, then scan:** wire the tank, open `Start EIT scan`, press **Run all** on the Setup check tab, and
   follow the blue bar above the plots.

| In this folder | What it's for |
|---|---|
| `Setup (run once)` | installs what the window needs into this folder (`.venv`), then checks the computer |
| `Start EIT scan` | opens the scan window |
| `Start Arduino relay` | only when the Arduino is on a different computer from the scope (see below) |
| `Check setup.bat` | the setup check without the window (Windows) |
| `Update kit` | gets the latest version from GitHub; keeps your scans and your setup |
| `app/` | the programs (`eit_scan_gui.py` is the window) |
| `arduino/eit_mux/` | the Arduino sketch for the multiplexers |
| `data/` | your frames go here, one folder per session |
| `docs/` | this manual as a PDF, `TWO_LAPTOPS.md`, the pictures, and the website (`site/`) |

Each script comes as `.bat` (Windows) and `.command` (Mac).

## First time on a computer

**Windows (the lab desktops):**

1. Install Python 3 from [python.org](https://www.python.org/downloads/), for your user only, which needs no
   admin. In the installer tick "Add python.exe to PATH", untick "Use admin privileges" if it's there, and
   keep "tcl/tk and IDLE" ticked.
2. Nothing to install for the scope. The lab desktops have TekVISA, which comes with OpenChoice Desktop, and
   the scan window talks to the TBS 1052B through it. (On another Windows computer, install TekVISA from
   tek.com or NI-VISA from ni.com, both free. For the TDS 3052B over GPIB you need NI-VISA and NI-488.2.)
3. Double-click `Setup (run once).bat`. It needs the internet, and takes a few minutes. It ends with a
   check of the computer: every line should say PASS, except that WARN is fine for a scope or an Arduino
   that isn't plugged in yet. With the scope plugged in, the "VISA (scope driver)" line names TekVISA and
   lists the scope as `USB0::0x0699::...`.
4. Close OpenChoice Desktop whenever you scan. It can talk to the scope at the same time as the scan window
   and mix up the readings.

**Mac:** double-click `Setup (run once).command`. The first time, macOS may refuse to open it: right-click
it, choose Open, then Open again. A Mac can run everything with the TBS 1052B on USB, and needs no TekVISA
or NI-VISA: the setup installs the USB driver (pyusb and libusb-package) along with the rest. The TDS 3052B over GPIB
needs the Windows computer, because NI's GPIB driver doesn't run on current macOS.

Copy the whole `EIT_scan_kit` folder if you move it. Don't run it from a USB stick.

## Practice first (no hardware)

The [practice page](https://liamlts.github.io/eit-scan-kit/web/) runs the same practice in a web browser,
with nothing to install (or double-click `web/index.html` in this folder: it works offline too). It has
the simulated tank only. Frames stay in the page until you close it; "Download frames (CSV)" saves them.

In the scan window:

1. `Start EIT scan`. Pick "Practice: simulated tank", press Connect.
2. Label `baseline`, press Repeat (5 times). Watch the readings come in, and the spread between frames.
3. Press "Use this set as baseline".
4. Under Simulated tank pick "plain water in the centre well", label it `water`, press Repeat. The image
   builds up during each frame, and the frames are averaged.
5. Try "uniform gel (no object)" with the label `nothing`. Signal / noise stays near 1. That's what a
   picture of nothing looks like.

"Practice: test ring" runs exactly the code the real hardware uses, with a simulated scope and Arduino.

The blue bar above the plots always says what to do next.

## Before every session: the wiring

Most bad data so far came from the setup, not the code. Go through this list each time.

- **One computer, with a USB isolator, if you can.** Plugging the Arduino and the scope into the same
  computer joins the Arduino's ground to the scope's ground, and CH2 goes flat or noisy. A USB isolator
  (ADuM4160 type) between the Arduino and the computer breaks that loop. Without one, put the
  Arduino on a second computer and use the relay (below).
- **No charger on the Arduino's computer.** On battery, it isn't tied to mains ground.
- **OpenChoice Desktop closed** on the scope's computer.
- **Every scope ground clip on circuit ground**, and nowhere else.
- **CH1 on TP2** (the top of the 100 ohm resistor), **CH2 on TP4** (the amplifier output).
- **Generator:** sine, 10 kHz, 10 V pp, and its output set to High Z.
- **Short electrode leads**, kept away from the generator and scope cables. Nothing metal touches the gel
  except the eight electrodes.
- **Gel:** the electrodes and the centre well run the full depth of the gel, and the gel is about 25 mm deep
  (that's what the image model assumes). Deeper gel doesn't give more signal: at a fixed current, the
  voltage goes down as the gel gets deeper. Let fresh gel settle and come to room temperature first.

### Arduino on a second computer (the relay)

On the computer with the Arduino, double-click `Start Arduino relay`. A window opens, finds the Arduino and
shows an address like `10.0.0.5:5050` in large type. In the scan window pick "Arduino on relay" and type that
address. Both computers must be on the same network. Campus Wi-Fi often blocks this; a phone hotspot works.
The relay window also says when that computer's charger is plugged in (that brings back the noise on CH2),
and keeps the computer from sleeping while the relay runs. Details are in `docs/TWO_LAPTOPS.md`.

![The relay window, running](docs/relay_window.png)

## A real session

1. Pick "Real hardware", say where the Arduino is, press Connect. The badge at the top turns green.
2. Open the **Setup check** tab and press **Run all**. Fix every FAIL before taking data.

   ![Setup check](docs/setup_check.png)

3. Put the 100 ohm test ring on the electrode leads in place of the tank, and run check 7. If it says the
   real chain gain is different from what's typed in, let it change it.
4. Tank back on. Label `baseline`, Repeat 5 times. The frame-to-frame spread (under the plots) should be
   under 1 %. Then run check 8. If it fails, stop and fix that: images won't mean anything.
5. "Use this set as baseline".
6. Change the tank, label it (`water`, `peg_B`, ...), Repeat 5 times.
7. At the end, scan the unchanged tank again as `baseline_after`. The "Every frame" plot shows any drift.
8. "Save picture" saves the window's plots into the session folder.

If something is noisy, "Shots per reading" averages 2, 4 or 8 scope shots for each reading. It takes that
many times longer.

## What the checks mean

| Check | Good | If not |
|---|---|---|
| Computer and software | all PASS | run `Setup (run once)` again; on Windows the VISA line should name TekVISA (or NI-VISA) |
| Arduino and multiplexers | 8 settings answered | sketch loaded? Serial Monitor closed? relay running? |
| Scope settings | 1 ms/div | the check sets it; at 50 µs/div the frames come out as nan |
| Drive current (TP2) | 99 mV pp, 0.5 mA, 10 kHz | generator amplitude and High Z, the 10 kohm resistor, where CH1 is clipped |
| Amplifier output (TP4) | clean sine near 3 V pp | distortion means clipping or slewing (the 741 triangle): check supplies and gain |
| Reading noise | under 0.5 % | ground loop, loose clips, long leads; or more shots per reading |
| Test ring frame | 40 readings within 2 % | 2-10 %: measure the eight resistors (5 % parts can do this); worse: check the ring by hand, then the multiplexer wiring |
| Tank repeatability | under 1 % frame to frame | let the gel settle, keep the leads still, push the electrodes in |
| reciprocity (each frame) | under 2 % | drive A, measure B should equal the reverse; if not, the amplifier isn't measuring the difference |
| signal / noise (under the image) | above 5 | below 5 the image is mostly noise: more frames, or a bigger change |

The window also fixes two things by itself: a scope read that fails is tried again, and if a channel goes off
the screen it moves to the next V/div up and takes the reading again (both show in the Log tab).

## If something goes wrong

| What you see | Try |
|---|---|
| "No Tektronix scope found" | scope on and finished starting; USB in the square port on the back; OpenChoice Desktop closed. In the setup check, Windows: the VISA line names TekVISA (if it says no VISA works with this Python, follow the advice under it); Mac: "USB for the scope" is PASS. TDS over GPIB: type `GPIB0::1::INSTR` (with your address) as the VISA name |
| "The Arduino didn't answer" | close the Arduino IDE's Serial Monitor; check the port; unplug and replug it |
| "Can't reach the Arduino relay" | relay window open on the other computer? same network on both; try a phone hotspot |
| CH2 flat or spiky | ground loop: USB isolator, or the relay, and the charger out |
| Image is only noise | more frames in both sets, a bigger change, and check the reading noise |
| Setup: pip fails with a path that is too long | move the kit to `C:\EIT_scan_kit` and run Setup again |
| Copied the kit with its `.venv` from another computer | just run `Setup (run once)` again; it rebuilds `.venv` |
| The window closed by itself | details are in `data/error_log.txt`; send that file |

## Getting the latest version

Double-click `Update kit`. It downloads the newest kit from
[github.com/liamlts/eit-scan-kit](https://github.com/liamlts/eit-scan-kit) and puts it over this folder.
Your scans (`data/`) and the installed packages (`.venv`) stay as they are; if the package list changed,
it installs the new ones. No need to download a new zip or run Setup again.

If the computer can't reach GitHub, get the kit zip from your TA and run
`python app/update_kit.py --zip <the zip>` in this folder.

## Files

- Frames: `data/<session>/<label>_01.csv`, `_02.csv`, ... in the format `eit_image.py` reads, plus
  `<label>_NN_raw.npz` (all the waveforms) for real frames. Nothing is ever overwritten.
- `data/<session>/log.csv` has one line per frame, and `session_log.txt` has everything the window said,
  including the setup checks.
- Practice frames go in `data/practice/<session>/`, so they never mix with real ones.
- "Open session ..." brings a whole session folder back into the window, sorted by label.

## For whoever looks after this

- What counts as good is the `CHECKS` table at the top of `app/eit_scan.py`.
- `python app/eit_scan.py --selftest` tests the engine on the simulated tank and test ring.
- `python app/check_setup.py --hardware` (or `--practice`) runs the setup checks in a terminal.
- `app/eit_acquire.py` still works from the command line, as before.
- The website is `docs/site/`: the front page, `make_figures.py` (its Figure 1, from the kit's own
  code) and `build.sh`, which puts the front page, `web/` and the PDF together. GitHub runs it on every
  push to `main` (`.github/workflows/pages.yml`). `sh docs/make_pdf.sh` rebuilds `docs/HOW_TO_SCAN.pdf`
  from this README; run it after changing the README.
- `web/` is the browser practice page. Its maths (`web/eit_core.js`) is a copy of the image and checks
  code in `app/`, so change the two together. After changing the tank model, the mesh or `CHECKS`, run
  `python web/make_web_data.py` to rebuild `web/practice_data.js`.
- The kit lives in [github.com/liamlts/eit-scan-kit](https://github.com/liamlts/eit-scan-kit). What is on
  `main` is what `Update kit` installs, and what the website shows. The repository is
  public; without internet, hand out zips and use `--zip`. `kit_version.txt` (written by the updater) says which commit a
  copy has.
