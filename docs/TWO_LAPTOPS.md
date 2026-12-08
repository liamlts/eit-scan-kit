# Taking frames with two laptops

> With the scan kit you don't need the commands below. On the Arduino's computer double-click
> `Start Arduino relay` (it does step 3 for you); on the scope's computer open the scan window, pick
> "Arduino on relay" and type the address it printed. The programs are in the kit's `app/` folder, so
> run the commands below from there if you need them.

The TDS 3052B talks over GPIB through the NI GPIB-USB-HS. NI's driver doesn't run on current macOS, so the
scope goes on the Windows laptop. The Arduino goes on the Mac. The two talk over Wi-Fi: no cable between them,
so no ground loop through a computer (that loop was the CH2 spikes).

## Mac (Arduino)

1. Unplug the Mac's charger. It is on the Arduino side, so it must not be tied to mains ground.
2. Close the Arduino IDE's Serial Monitor.
3. In Terminal, in this folder:

       caffeinate -i /usr/bin/python3 mux_relay.py --port /dev/cu.usbmodem144301

   Use `/usr/bin/python3` (Apple's Python): the Mac firewall lets it accept connections. Under Homebrew's
   `python3` the firewall cuts every connection from the Windows laptop (WinError 10053 there).

   (`caffeinate` keeps the Mac awake. The port name changes if the Arduino goes in another USB socket:
   `ls /dev/cu.usbmodem*`; ignore `usbmodemSN234567892`, which isn't the Arduino.)
4. If macOS asks whether Python may accept incoming connections, click Allow.
5. Note the address it prints, e.g. `--relay 192.168.1.20:5050`.

## Windows laptop (scope), once

1. Install Python 3 from python.org (tick "Add python.exe to PATH"), then in a terminal:

       python -m pip install numpy pyvisa

2. Install NI-VISA and NI-488.2 from ni.com (free, through NI Package Manager). Restart.
3. GPIB-USB-HS into a USB port, GPIB cable to the back of the scope.
4. On the scope: Utility → System: I/O → GPIB → set Talk/Listen and note the address (e.g. 1).
5. NI MAX → Devices and Interfaces → GPIB0 → Scan for Instruments. The TDS should show up.
6. Copy the whole `acquire` folder to the laptop. Frames go in a `data` folder next to it.

## Every session, on Windows

    python eit_acquire.py check --relay 192.168.1.20:5050
    python eit_acquire.py frame S2_ring/ring.csv --ring --relay 192.168.1.20:5050

Use the address the Mac printed. If the scope isn't found by itself, add `--resource GPIB0::1::INSTR` (with your
address). Run `setup` only if you want the script to set the scope (CH2 position 0 is the one setting that
must change from before: at −2 div the bottom of TP4 was clipped).

## If something fails

- "Can't reach mux_relay.py": both laptops must be on the same Wi-Fi. Campus Wi-Fi often blocks laptops from
  talking to each other; then put both on a phone hotspot.
- CH2 spiky again: check the Mac's charger is out. If it still is, try the Windows laptop on battery too.
- The TDS commands were tested only against a simulated scope. If `check` or `frame` stops with a scope
  error, copy the whole message.
