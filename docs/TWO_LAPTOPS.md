# The Arduino on a second computer

Plugging the Arduino and the scope into the same computer joins the Arduino's ground to the scope's ground
through it, and CH2 goes flat or noisy. A USB isolator (ADuM4160 type) between the Arduino and the computer
fixes that, and then one computer is enough. Without one, put the Arduino on a second computer, on battery.
That computer runs the **relay window**, which passes the multiplexer settings to the scan window over the
network. Nothing else runs there.

![The relay window, running](relay_window.png)

## Once, on the Arduino's computer (about 15 minutes, needs internet)

1. **Get the kit.** Download it from [liamlts.github.io/eit-scan-kit](https://liamlts.github.io/eit-scan-kit/)
   (or copy the zip your TA gives you) into a folder OneDrive or iCloud doesn't sync, for example
   `C:\Users\<you>\EIT_scan_kit`. Unzip it (on Windows: right-click, **Extract All**) and use the unzipped
   folder from then on. The scripts don't work from inside the zip window.
2. **Windows: install Python 3** from [python.org/downloads](https://www.python.org/downloads/). In the
   installer tick **"Add python.exe to PATH"**, keep **"tcl/tk and IDLE"** ticked, and untick "Use admin
   privileges" if you see it. On a Mac there's nothing to install.
3. **Plug in the Arduino.** The sketch is already on it, so don't upload anything.
4. **Run the setup:** double-click `Setup (run once)` and wait for "Setup finished". Every line should say
   PASS, except "VISA (scope driver)", which says WARN here. That's expected: the scope isn't on this
   computer.

## Every session

On the Arduino's computer:

1. **Unplug the charger** and stay on battery for the whole session. With the charger in, CH2 gets noisy.
2. **Close the Arduino IDE** if it's open. Its Serial Monitor holds the port.
3. **Join the same network as the scope's computer.** Campus Wi-Fi often blocks computers from talking to
   each other; a phone hotspot works.
4. Double-click **`Start Arduino relay`**. The first time, Windows Firewall asks about Python: tick
   **Private** and **Public** networks, then **Allow**. A Mac asks whether Python may accept incoming
   connections: **Allow**.
5. The window finds the Arduino by itself. When the badge says **RUNNING**, the big address (like
   `10.0.0.5:5050`) is what the scan window needs; **Copy** copies it. The Power line should be green (on
   battery). Leave the window open until the scan is done: closing it stops the relay. While it runs, the
   computer doesn't go to sleep.

On the scope's computer: open `Start EIT scan`, pick **Real hardware** and **"Arduino on relay"**, type the
address and press **Connect**.

## If something goes wrong

| What you see | What to do |
|:--|:--|
| Setup says "Python 3.9 or newer was not found" | Reinstall Python with "Add python.exe to PATH" ticked, then run Setup again. |
| "No Arduino on USB" | Try another cable (some only charge) and another USB port, then press **Find**. On Windows, if Device Manager shows no COM port for it, install the Arduino IDE, which adds the driver for clone boards. |
| "2 serial ports" (or more) | Pick the Arduino in the list next to Find (unplug it and press Find to see which one goes away), then press **Start relay**. |
| "Network port 5050 is already in use" | Another relay is already open on this computer. Close it, then press **Start relay**. |
| The Power line is red | Unplug the charger. |
| "answered '…', not 'eit_mux …'" | The board has a different sketch on it. Don't change it yourself; tell the TA. |
| The scan window can't reach the relay | Both computers on the same network? If campus Wi-Fi blocks it, put both on a phone hotspot and start the relay again: the address changes. |
| You clicked away the firewall prompt | Windows: Windows Security, Firewall & network protection, "Allow an app through firewall": tick Private and Public for python.exe. Mac: System Settings, Network, Firewall, Options: allow Python. |
| CH2 noisy or spiky | Check both chargers are out (this computer and the scope's). |
| The Arduino got unplugged mid-scan | Plug it back into the same USB port: the relay finds it again by itself. In a different port it gets a new name: press Stop, Find, Start relay. |

## Without the window

If the window can't open (a Python without tkinter), `Start Arduino relay` falls back to a text relay by
itself. To start that by hand, from the kit folder:

    python app/mux_relay.py --port COM5                                        (Windows)
    caffeinate -i /usr/bin/python3 app/mux_relay.py --port /dev/cu.usbmodem1101   (Mac)

It prints the address to type into the scan window. On a Mac use `/usr/bin/python3` (Apple's Python): the
Mac firewall lets it accept connections, and `caffeinate` keeps the Mac awake. `ls /dev/cu.usbmodem*` lists
the Arduino's port.
