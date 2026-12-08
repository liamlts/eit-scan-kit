#!/usr/bin/env python3
"""Take EIT frames: set the multiplexers through the Arduino, read TP2 (CH1) and TP4 (CH2) from a
Tektronix scope, and write one CSV row per reading in the format eit_image.py reads.

Scopes: TBS 1052B over USB: on Windows through TekVISA (installed with OpenChoice Desktop on the lab
desktops) or NI-VISA, on a Mac or Linux through pyvisa-py. TDS 3052B over GPIB (NI GPIB-USB-HS; needs
NI-488.2 and NI-VISA, so Windows or Linux). Runs on Windows, macOS and Linux.

Usage (on Windows type python instead of python3)
  python3 eit_acquire.py check --relay 10.0.0.5          # find the scope and the Arduino, print IDs and scope settings
  python3 eit_acquire.py set 1 2 3 4 --relay 10.0.0.5    # multiplexers on drive E1->E2, measure E3(+) E4(-)
  python3 eit_acquire.py read [1 2 3 4] [--n 5] ...      # one reading (or n) on what is connected now
  python3 eit_acquire.py frame S2_ring/ring.csv --ring --relay 10.0.0.5     # 40-reading frame, checked against 12.5 ohm
  python3 eit_acquire.py frame S2_tank/repeat.csv --n 5 --relay 10.0.0.5    # five frames: repeat_1.csv ... repeat_5.csv
  python3 eit_acquire.py frame S3_saltwater/run01_pegB_rep1/baseline.csv --note "T 21.4 C" --relay 10.0.0.5
  python3 eit_acquire.py setup [--ch2 1.0]                # put the scope on the settings below (only on purpose)
  --relay ADDRESS   the Arduino is on the other computer, running mux_relay.py (keeps the grounds apart)
  --port PORT       the Arduino is on this computer instead (needs pyserial on Windows)
  --resource RES    the scope's VISA name if it isn't found by itself, e.g. GPIB0::1::INSTR
  --fake            simulated scope and Arduino (a ring of eight 100 ohm resistors); --fake-model tbs|tds

Frame paths are inside ../data/ unless absolute. The first folder is the session: a line per frame goes in
<session>/log.csv. Next to each CSV, <name>_raw.npz keeps every waveform, so the lock-in can be redone later.
An existing CSV is never overwritten.

Scope settings the numbers assume (setup does this): CH1 = TP2 at 20 mV/div, CH2 = TP4 at one V/div for the
whole session (1 V/div if a peg can push TP4 above ~3.5 V pp) and position 0, 1 ms/div (about 100 cycles in
a record), sample mode, trigger on CH1. The settings are read at the start and end of every frame.
"""

import argparse
import csv
import glob
import os
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE.parent / "data"

# ---------------------------------------------------------------- design values (build guide, document 4)
F0_NOMINAL = 10e3  # Hz, generator frequency
R_SENSE = 100.0  # ohm, Rs: TP2 = drive current x 100 ohm
GAIN = 242.0  # TP4 / (MEAS+ - MEAS-) at 10 kHz: TL072 in-amp 25.4 x filter 0.87 x 11
RING_VI_OHM = 12.5  # V/I for every non-drive resistor of the 100 ohm test ring
N_EL = 8

# ---------------------------------------------------------------- timing and lock-in
SETTLE_DRIVE_S = 0.20  # wait after the drive pair changes (1 uF x 10 kohm = 10 ms; the plan asks for >= 50 ms)
SETTLE_MEAS_S = 0.05  # wait after only the measure pair changes
DROP_CYCLES = 10  # cycles dropped at the start of each record (plan, task 6)
TRIGGER_WAIT_S = 5.0
BAUD = 115200
RELAY_PORT = 5050  # mux_relay.py default
ARDUINO_RESET_S = (
    2.0  # opening the port resets an Uno or Nano; it needs this long to start
)
SERIAL_GLOBS = (
    "/dev/cu.usbmodem*",
    "/dev/cu.usbserial*",
    "/dev/cu.wchusbserial*",
    "/dev/ttyACM*",
    "/dev/ttyUSB*",
)
ARDUINO_VIDS = {
    0x2341,
    0x2A03,
    0x1A86,
    0x0403,
    0x10C4,
}  # Arduino, Arduino.org, CH340, FTDI, CP210x

# ---------------------------------------------------------------- scopes
TEK_IN_RESOURCE = (
    "0x0699",
    "::1689::",
)  # Tektronix USB ID in a VISA name, hex or decimal
TEK_USB_ID = 0x0699
CLIP_CODE = 127  # 1-byte codes at or beyond this hit the edge of the range
CODES_PER_DIV = 25
_COMMON = {
    "time per division (s)": "HORizontal:MAIn:SCAle?",
    "acquire mode": "ACQuire:MODe?",
    "CH1 volts per division": "CH1:SCAle?",
    "CH1 coupling": "CH1:COUPling?",
    "CH1 position (div)": "CH1:POSition?",
    "CH2 volts per division": "CH2:SCAle?",
    "CH2 coupling": "CH2:COUPling?",
    "CH2 position (div)": "CH2:POSition?",
}
PROFILES = {
    # TBS1000 family (course tek_scope.py): fixed 2,500-point record, TRIGger:MAIn
    "TBS": {
        "npts": 2500,
        "trig": "TRIGger:MAIn",
        "settings": {
            **_COMMON,
            "trigger mode": "TRIGger:MAIn:MODe?",
            "trigger source": "TRIGger:MAIn:EDGE:SOUrce?",
            "CH1 probe": "CH1:PRObe?",
            "CH2 probe": "CH2:PRObe?",
        },
    },
    # TDS3000 family (TDS3000 programmer manual): record length from the scope (10,000 or 500), TRIGger:A
    "TDS3": {
        "npts": None,
        "trig": "TRIGger:A",
        "settings": {
            **_COMMON,
            "record length": "HORizontal:RECOrdlength?",
            "trigger mode": "TRIGger:A:MODe?",
            "trigger source": "TRIGger:A:EDGE:SOUrce?",
        },
    },
}
PROFILE: dict = dict(PROFILES["TBS"])


VISA_NOTE = ""  # why no VISA driver loaded on Windows, for the messages
VISA_USED = ""  # the VISA that opened the scope, e.g. "TekVISA"


def resource_manager():
    """The computer's VISA driver if it has one, else pyvisa-py.

    Windows: TekVISA (installed with OpenChoice Desktop on the lab desktops) or NI-VISA, whichever
    the computer has. The scope's USB needs one of them there. Mac and Linux: pyvisa-py, which
    reaches a USB scope through pyusb and libusb with nothing else installed.
    """
    global VISA_NOTE
    import pyvisa

    try:
        return pyvisa.ResourceManager("@ivi")
    except Exception as e:  # no VISA library for this Python, or it wouldn't load
        if sys.platform == "win32":
            VISA_NOTE = no_visa_note(e)
        return pyvisa.ResourceManager("@py")


def no_visa_note(err):
    """What to do on Windows when neither TekVISA nor NI-VISA loads."""
    bits = 64 if sys.maxsize > 2**32 else 32
    system32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
    why = " ".join(line.strip() for line in str(err).splitlines() if line.strip())
    why = (why[:160] + " ...") if len(why) > 160 else why or type(err).__name__
    text = f"No VISA driver loads in this {bits}-bit Python ({why})."
    if bits == 64 and not os.path.exists(os.path.join(system32, "visa64.dll")):
        text += (
            r" There is no C:\Windows\System32\visa64.dll, so the TekVISA (or NI-VISA) on this computer"
            " has no 64-bit part, or none is installed. Install the current TekVISA (free from tek.com;"
            " needs admin), or run the scope from a Mac."
        )
    else:
        text += " Install TekVISA (with OpenChoice Desktop, free from tek.com) or NI-VISA (ni.com)."
    return text


def uses_pyvisa_py(rm):
    return type(rm.visalib).__module__.split(".")[0] == "pyvisa_py"


def visa_name(rm):
    """'TekVISA', 'NI-VISA' or another vendor's VISA, with its file; or 'pyvisa-py'."""
    if uses_pyvisa_py(rm):
        return "pyvisa-py"
    try:
        import pyvisa.constants as vc

        manf = str(rm.visalib.get_attribute(rm.session, vc.VI_ATTR_RSRC_MANF_NAME)[0])
    except Exception:
        manf = ""
    low = manf.lower()
    name = (
        "TekVISA"
        if "tektronix" in low
        else "NI-VISA"
        if "national" in low
        else manf or "VISA"
    )
    path = getattr(rm.visalib, "library_path", "")
    return f"{name} ({path})" if path else name


def find_scope(rm):
    """A Tektronix on USB first, then any Tektronix answering on GPIB."""
    res = list(rm.list_resources())
    usb = [r for r in res if any(v in r.lower() for v in TEK_IN_RESOURCE)]
    if usb:
        return usb[0]
    for r in (r for r in res if r.upper().startswith("GPIB")):
        try:
            s: Any = rm.open_resource(r)
            s.timeout = 3000
            idn = s.query("*IDN?").strip()
            s.close()
        except Exception:
            continue
        if idn.upper().startswith("TEKTRONIX"):
            return r
    sys.exit(
        f"No Tektronix scope found ({visa_name(rm)} sees: {res or 'nothing'}).\n"
        + (f"  {VISA_NOTE}\n" if VISA_NOTE else "")
        + "  USB (TBS 1052B): cable in the scope's rear square port, scope finished starting, OpenChoice Desktop "
        "closed. On Windows the scope needs TekVISA (comes with OpenChoice Desktop) or NI-VISA.\n"
        "  GPIB (TDS 3052B): NI-488.2 and NI-VISA installed? GPIB cable from the NI box to the scope? In NI MAX, "
        "'Scan for Instruments'. On the scope, Utility > System: I/O > GPIB: Talk/Listen, note the address, and "
        "pass --resource GPIB0::<address>::INSTR."
    )


def open_scope(fake=None, resource=None):
    global PROFILE, VISA_USED
    if fake is not None:
        scope: Any = fake
    else:
        rm = resource_manager()
        resource = resource or find_scope(rm)
        VISA_USED = visa_name(rm).split(" (")[0]
        if resource.upper().startswith("USB") and uses_pyvisa_py(rm):
            usb_reset()  # only through libusb; TekVISA and NI-VISA own the USB connection themselves
        scope = rm.open_resource(resource)
        scope.timeout = 10_000
    scope.write("HEADer OFF")
    idn = scope.query("*IDN?").strip()
    up = idn.upper().replace(" ", "")
    if "TDS3" in up:
        PROFILE = dict(PROFILES["TDS3"])
        PROFILE["npts"] = int(float(scope.query("HORizontal:RECOrdlength?")))
    elif "TBS" in up or "TDS" in up:
        PROFILE = dict(PROFILES["TBS"])
    else:
        sys.exit(
            f"The scope reports '{idn}'. This script only knows the TBS1000/TDS1000/TDS3000 commands."
        )
    return scope, idn


def usb_reset():
    """A transfer cut off half way leaves a USB scope timing out on every command; a USB reset clears it."""
    try:
        import usb.core
    except ImportError:
        return
    try:  # pyusb without a libusb backend (common on Windows) raises here; the reset is only a nicety
        dev: Any = usb.core.find(idVendor=TEK_USB_ID)
        if dev is not None:
            dev.reset()
            time.sleep(2.0)
    except Exception:
        return


def read_settings(scope):
    out = {}
    old = getattr(scope, "timeout", None)
    scope.timeout = 3000
    try:
        for name, q in PROFILE["settings"].items():
            try:
                out[name] = scope.query(q).strip()
            except Exception:
                out[name] = "?"
                try:
                    scope.write("*CLS")
                except Exception:
                    pass
    finally:
        scope.timeout = old
    return out


def prepare_transfer(scope):
    for c in (
        "DATa:ENCdg RIBinary",
        "DATa:WIDth 1",
        "DATa:STARt 1",
        f"DATa:STOP {PROFILE['npts']}",
    ):
        scope.write(c)


def channel_scale(scope, ch):
    scope.write(f"DATa:SOUrce {ch}")
    return {
        k: float(scope.query(f"WFMPre:{k}?"))
        for k in ("YMUlt", "YZEro", "YOFf", "XINcr", "XZEro")
    }


def single_shot(scope):
    scope.write("ACQuire:STOPAfter SEQuence")
    scope.write("ACQuire:STATE RUN")
    t0 = time.time()
    while scope.query("ACQuire:STATE?").strip() not in ("0", "OFF"):
        if time.time() - t0 > TRIGGER_WAIT_S:
            raise TimeoutError(
                "The scope did not trigger. Set the trigger mode to Auto, or the source to CH1."
            )
        time.sleep(0.01)


def read_channel(scope, ch, sc):
    scope.write(f"DATa:SOUrce {ch}")
    raw = scope.query_binary_values(
        "CURVe?", datatype="b", is_big_endian=True, container=np.array
    )
    volts = (raw - sc["YOFf"]) * sc["YMUlt"] + sc["YZEro"]
    # int16 first: abs(-128) stays -128 in int8, which hid clipping at the bottom of the screen
    return volts, int(np.abs(np.asarray(raw).astype(np.int16)).max())


def restore_run(scope):
    try:
        scope.write("ACQuire:STOPAfter RUNSTop")
        scope.write("ACQuire:STATE RUN")
    except Exception:
        print("Could not set the scope running again. Press RUN/STOP on the scope.")


# ---------------------------------------------------------------- lock-in (plan, Appendix A)
def complex_amplitude(v, fs, f0):
    """Complex amplitude (peak) of v at f0, over a whole number of cycles."""
    n_cycles = int(len(v) * f0 / fs)
    n = int(round(n_cycles * fs / f0))
    k = np.arange(n)
    return 2.0 * np.mean(v[:n] * np.exp(-2j * np.pi * f0 * k / fs))


def estimate_f0(v, fs, f_guess=F0_NOMINAL):
    """Frequency of the strongest line within 20 % of f_guess (zero-padded FFT, parabolic peak)."""
    n = len(v)
    nfft = 1 << int(np.ceil(np.log2(16 * n)))
    spec = np.abs(np.fft.rfft((v - v.mean()) * np.hanning(n), nfft))
    f = np.fft.rfftfreq(nfft, 1 / fs)
    win = np.where((f > 0.8 * f_guess) & (f < 1.2 * f_guess))[0]
    if len(win) < 3:
        return f_guess
    k = win[np.argmax(spec[win])]
    a, b, c = np.log(spec[k - 1 : k + 2] + 1e-30)
    shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
    return float(f[k] + shift * (f[1] - f[0]))


def take_reading(scope, scales):
    """One single-shot acquisition of both channels, demodulated. V is referred to the electrodes (divided by GAIN)."""
    single_shot(scope)
    w1, c1 = read_channel(scope, "CH1", scales["CH1"])
    w2, c2 = read_channel(scope, "CH2", scales["CH2"])
    fs = 1.0 / scales["CH1"]["XINcr"]
    f0 = estimate_f0(w1, fs)
    n0 = int(round(DROP_CYCLES * fs / f0))
    i_c = complex_amplitude(w1[n0:], fs, f0) / R_SENSE
    v_c = complex_amplitude(w2[n0:], fs, f0) / GAIN
    # Signed amplitude: + when TP4 is in phase with the drive current (meas_a above meas_b), - when opposite.
    # The filter adds a fixed ~-7 deg, far from 90 deg, so the sign of the real part is safe.
    sign = 1.0 if (v_c * np.conj(i_c)).real >= 0 else -1.0
    return {
        "v": sign * abs(v_c),
        "i": abs(i_c),
        "phase_deg": float(np.degrees(np.angle(v_c / i_c))),
        "f0": f0,
        "tp2_pp": 2 * abs(i_c) * R_SENSE,
        "tp4_pp": 2 * abs(v_c) * GAIN,
        "code1": c1,
        "code2": c2,
        "w1": w1.astype(np.float32),
        "w2": w2.astype(np.float32),
        "fs": fs,
    }


# ---------------------------------------------------------------- Arduino links (all: write, readline -> str, flush_input)
class PosixSerial:
    """Enough of a serial port for line commands, with termios only (Mac and Linux, no pyserial)."""

    def __init__(self, port, baud=BAUD, timeout=2.0):
        import select
        import termios
        import tty

        self._select, self._termios = select, termios
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        tty.setraw(self.fd)
        attrs = termios.tcgetattr(self.fd)
        attrs[2] |= termios.CLOCAL | termios.CREAD
        attrs[4] = attrs[5] = getattr(termios, f"B{baud}")
        termios.tcsetattr(self.fd, termios.TCSANOW, attrs)
        self.timeout = timeout
        self.buf = b""

    def write(self, data):
        os.write(self.fd, data)

    def readline(self):
        deadline = time.time() + self.timeout
        while b"\n" not in self.buf:
            left = deadline - time.time()
            if left <= 0:
                return ""
            if self._select.select([self.fd], [], [], left)[0]:
                try:
                    self.buf += os.read(self.fd, 256)
                except BlockingIOError:
                    pass
        line, _, self.buf = self.buf.partition(b"\n")
        return line.decode(errors="replace").strip()

    def flush_input(self):
        self._termios.tcflush(self.fd, self._termios.TCIFLUSH)
        self.buf = b""

    def close(self):
        os.close(self.fd)


class PySerialLine:
    def __init__(self, port):
        import serial

        self.s = serial.Serial(port, BAUD, timeout=2.0)

    def write(self, data):
        self.s.write(data)

    def readline(self):
        return self.s.readline().decode(errors="replace").strip()

    def flush_input(self):
        self.s.reset_input_buffer()

    def close(self):
        self.s.close()  # Windows COM ports are exclusive: free it for the next Connect


def local_serial(port):
    try:
        return PySerialLine(port)
    except ImportError:
        if os.name == "nt":
            sys.exit(
                "A local Arduino on Windows needs pyserial (python -m pip install pyserial), or use --relay."
            )
        return PosixSerial(port)


def find_port():
    try:
        from serial.tools import list_ports

        ports = [p.device for p in list_ports.comports() if p.vid in ARDUINO_VIDS]
    except ImportError:
        ports = sorted(p for g in SERIAL_GLOBS for p in glob.glob(g))
    if not ports:
        sys.exit(
            "No Arduino found on USB. Check the cable, or give the port with --port."
        )
    if len(ports) > 1:
        sys.exit(f"More than one serial port: {ports}. Pick the Arduino with --port.")
    return ports[0]


class TcpLine:
    """Line commands to mux_relay.py on the Arduino's own computer."""

    def __init__(self, address, timeout=5.0):
        host, _, port = address.partition(":")
        try:
            self.sock = socket.create_connection(
                (host, int(port or RELAY_PORT)), timeout=timeout
            )
        except OSError as e:
            sys.exit(
                f"Can't reach the Arduino relay at {address} ({e}). Is the relay window open on the Arduino's computer, are both "
                "computers on the same network, and did that computer allow incoming connections?"
            )
        self.buf = b""

    def write(self, data):
        self.sock.sendall(data)

    def readline(self):
        while b"\n" not in self.buf:
            try:
                data = self.sock.recv(256)
            except (TimeoutError, socket.timeout):
                return ""
            if not data:
                return ""
            self.buf += data
        line, _, self.buf = self.buf.partition(b"\n")
        return line.decode(errors="replace").strip()

    def flush_input(self):
        self.buf = b""

    def close(self):
        self.sock.close()


class Mux:
    def __init__(self, port=None, fake=False, relay=None, line=None):
        if line is not None:
            self.port, self.ser = "simulated", line
        elif relay:
            self.port = f"relay {relay}"
            self.ser: Any = TcpLine(
                relay
            )  # the relay opened the port and waited for the reset already
        else:
            self.port = port
            self.ser = local_serial(port)
            if not fake:
                time.sleep(ARDUINO_RESET_S)
        self.ser.flush_input()
        self.ser.write(b"?\n")
        self.ident = self._expect("eit_mux")
        self.state = None

    def _expect(self, start):
        for _ in range(10):
            line = self.ser.readline()
            if not line:
                break
            if line.startswith(start) or line.startswith("err"):
                return line
        sys.exit(
            f"The Arduino ({self.port}) didn't answer with '{start}'. Is eit_mux.ino loaded on it, "
            "and is the Serial Monitor closed?"
        )

    def set(self, a, b, c, d):
        cmd = f"{a} {b} {c} {d}"
        self.ser.write((cmd + "\n").encode())
        reply = self._expect("ok")
        if reply != f"ok {cmd}":
            sys.exit(f"Arduino replied '{reply}' to '{cmd}'.")
        old, self.state = self.state, (a, b, c, d)
        return old


# ---------------------------------------------------------------- patterns
def pattern(step=1):
    """All (drive_a, drive_b, meas_a, meas_b), 1-based, grouped by drive pair (same order as eit_image.py)."""
    out = []
    for d in range(N_EL):
        for m in range(N_EL):
            drive, meas = (d, (d + step) % N_EL), (m, (m + step) % N_EL)
            if not set(drive) & set(meas):
                out.append(tuple(x + 1 for x in drive + meas))
    return out


def check_electrodes(els):
    if len(els) != 4 or any(not 1 <= e <= N_EL for e in els):
        sys.exit("Give four electrode numbers 1-8: drive_a drive_b meas_a meas_b")
    if els[0] == els[1] or els[2] == els[3]:
        sys.exit("A drive or measure pair needs two different electrodes.")


# ---------------------------------------------------------------- frames
def resolve(path_str):
    p = Path(path_str)
    if p.is_absolute():
        return p, p.parent / "log.csv"
    p = DATA_DIR / p
    session = (
        DATA_DIR / Path(path_str).parts[0]
        if len(Path(path_str).parts) > 1
        else DATA_DIR
    )
    return p, session / "log.csv"


def reciprocity(rows):
    by = {r[:4]: r[4] for r in rows}
    errs = [
        abs(v - by[k[2:] + k[:2]]) / abs(v)
        for k, v in by.items()
        if k[2:] + k[:2] in by and v != 0
    ]
    return float(np.median(errs)) if errs else float("nan")


def take_frame(scope, mux, out, log_path, args):
    if out.exists():
        sys.exit(
            f"{out} exists already. Pick a new name; frames are never overwritten."
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    readings = pattern(3 if args.pattern == "skip2" else 1)
    settings0 = read_settings(scope)
    prepare_transfer(scope)
    single_shot(scope)
    scales = {ch: channel_scale(scope, ch) for ch in ("CH1", "CH2")}
    rows, res, t0 = [], [], time.time()
    print(
        f"{out.relative_to(DATA_DIR) if out.is_relative_to(DATA_DIR) else out}: {len(readings)} readings"
    )
    try:
        for k, els in enumerate(readings, 1):
            old = mux.set(*els)
            time.sleep(
                SETTLE_DRIVE_S if old is None or old[:2] != els[:2] else SETTLE_MEAS_S
            )
            r = take_reading(scope, scales)
            rows.append((*els, r["v"], r["i"]))
            res.append(r)
            flag = "  CLIPPED" if max(r["code1"], r["code2"]) >= CLIP_CODE else ""
            print(
                f"  {k:2d}  drive {els[0]}-{els[1]}  meas {els[2]}-{els[3]}  V/I {r['v'] / r['i']:8.3f} ohm"
                f"  phase {r['phase_deg']:6.1f}  TP2 {1e3 * r['tp2_pp']:5.1f} mV pp  TP4 {r['tp4_pp']:5.2f} V pp{flag}",
                flush=True,
            )
    finally:
        restore_run(scope)
    dt = time.time() - t0
    with open(out, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["drive_a", "drive_b", "meas_a", "meas_b", "v", "i"])
        for row in rows:
            w.writerow([*row[:4], f"{row[4]:.6e}", f"{row[5]:.6e}"])
    np.savez_compressed(
        out.with_name(out.stem + "_raw.npz"),
        readings=np.array([r[:4] for r in rows]),
        w1=np.array([r["w1"] for r in res]),
        w2=np.array([r["w2"] for r in res]),
        fs=res[0]["fs"],
        f0=np.array([r["f0"] for r in res]),
        gain=GAIN,
        r_sense=R_SENSE,
        settings=np.array([f"{k}: {v}" for k, v in settings0.items()]),
    )
    settings1 = read_settings(scope)
    summarize(out, rows, res, dt, settings0, settings1, log_path, args)


def summarize(out, rows, res, dt, s0, s1, log_path, args):
    z = np.array([r[4] / r[5] for r in rows])
    cur = np.array([r[5] for r in rows])
    nclip = sum(max(r["code1"], r["code2"]) >= CLIP_CODE for r in res)
    fill2 = max(r["code2"] for r in res) / (4 * CODES_PER_DIV)
    rec = reciprocity(rows)
    print(f"saved {out}  ({dt:.0f} s for the frame)")
    print(
        f"  drive current {1e3 * cur.mean():.3f} mA peak (spread {100 * cur.std() / cur.mean():.2f} %),"
        f"  f0 {np.mean([r['f0'] for r in res]):.1f} Hz"
    )
    print(
        f"  |V/I| {np.abs(z).min():.3f} to {np.abs(z).max():.3f} ohm, reciprocity error median {100 * rec:.2f} %"
    )
    if args.ring and args.pattern == "adjacent":
        dev = np.abs(z) / RING_VI_OHM - 1
        k = int(np.argmax(np.abs(dev)))
        print(
            f"  ring: mean |V/I| {np.abs(z).mean():.3f} ohm (expect {RING_VI_OHM}), spread "
            f"{100 * np.abs(z).std() / np.abs(z).mean():.2f} % (aim < 1 %), worst {100 * dev[k]:+.1f} % at drive "
            f"{rows[k][:2]} meas {rows[k][2:4]}"
        )
        print(
            f"  the mean gives the real chain gain: {GAIN * np.abs(z).mean() / RING_VI_OHM:.1f} (design {GAIN:g})"
        )
    if nclip:
        print(
            f"  WARNING: {nclip} readings hit the edge of the scope range. Use a larger V/div and take the frame again."
        )
    if fill2 < 0.25:
        print(
            f"  note: TP4 fills only {100 * fill2:.0f} % of the screen at most. A smaller CH2 V/div would cut quantization noise."
        )
    changed = [k for k in s0 if s0[k] != s1[k]]
    if changed:
        print(
            f"  WARNING: scope settings changed during the frame: {', '.join(changed)}"
        )
    new = not log_path.exists()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(
                [
                    "time",
                    "file",
                    "pattern",
                    "readings",
                    "seconds",
                    "drive_mA",
                    "median_abs_VI_ohm",
                    "reciprocity_pct",
                    "clipped",
                    "ch2_V_per_div",
                    "note",
                ]
            )
        w.writerow(
            [
                datetime.now().isoformat(timespec="seconds"),
                os.path.relpath(out, log_path.parent),
                args.pattern,
                len(rows),
                f"{dt:.0f}",
                f"{1e3 * cur.mean():.4f}",
                f"{np.median(np.abs(z)):.4f}",
                f"{100 * rec:.3f}",
                nclip,
                s0.get("CH2 volts per division", "?"),
                args.note,
            ]
        )


# ---------------------------------------------------------------- commands
def connect(args, need_mux=True):
    holder: dict = {}
    fake_ard: Any = None
    if args.fake:
        if not args.relay:
            fake_ard = FakeArduino()

        def state_fn():
            # With a real relay the simulated scope follows what the relay was last told
            if fake_ard is not None:
                return fake_ard.state
            m = holder.get("mux")
            return m.state if m is not None and m.state else (1, 2, 3, 4)

        scope, idn = open_scope(FakeScope(state_fn, args.fake_model))
    else:
        scope, idn = open_scope(resource=args.resource)
    mux: Any = None
    if need_mux and args.relay:
        mux = Mux(relay=args.relay)
    elif need_mux and fake_ard is not None:
        mux = (
            Mux(fake_ard.port, fake=True) if fake_ard.port else Mux(line=fake_ard.line)
        )
    elif need_mux:
        mux = Mux(args.port or find_port())
    holder["mux"] = mux
    return scope, idn, mux


def cmd_check(args):
    scope, idn, mux = connect(args)
    print("scope:", idn, f"({PROFILE['npts']} points per record)")
    for k, v in read_settings(scope).items():
        print(f"  {k}: {v}")
    print(f"arduino ({mux.port}): {mux.ident}")


def cmd_set(args):
    check_electrodes(args.electrodes)
    _, _, mux = connect(args)
    mux.set(*args.electrodes)
    e = args.electrodes
    print(f"multiplexers: drive E{e[0]} -> E{e[1]}, measure E{e[2]} (+) E{e[3]} (-)")


def cmd_read(args):
    if args.electrodes:
        check_electrodes(args.electrodes)
    scope, _, mux = connect(args, need_mux=bool(args.electrodes))
    if mux:
        mux.set(*args.electrodes)
        time.sleep(SETTLE_DRIVE_S)
    prepare_transfer(scope)
    single_shot(scope)
    scales = {ch: channel_scale(scope, ch) for ch in ("CH1", "CH2")}
    zs = []
    try:
        for _ in range(args.n):
            r = take_reading(scope, scales)
            zs.append(r["v"] / r["i"])
            flag = "  CLIPPED" if max(r["code1"], r["code2"]) >= CLIP_CODE else ""
            print(
                f"TP2 {1e3 * r['tp2_pp']:6.2f} mV pp (I = {1e3 * r['i']:.4f} mA peak)   TP4 {r['tp4_pp']:6.3f} V pp"
                f"   V at electrodes {1e3 * r['v']:+8.4f} mV peak   V/I {zs[-1]:8.3f} ohm   phase {r['phase_deg']:6.1f} deg"
                f"   f0 {r['f0']:.1f} Hz{flag}"
            )
    finally:
        restore_run(scope)
    if args.n > 1:
        zs = np.array(zs)
        print(
            f"spread of V/I over {args.n}: {100 * zs.std(ddof=1) / abs(zs.mean()):.3f} %"
        )


def cmd_frame(args):
    scope, idn, mux = connect(args)
    out, log_path = resolve(args.out)
    print("scope:", idn, "| arduino:", mux.ident)
    if args.n == 1:
        take_frame(scope, mux, out, log_path, args)
    else:
        for k in range(1, args.n + 1):
            take_frame(
                scope, mux, out.with_name(f"{out.stem}_{k}{out.suffix}"), log_path, args
            )


def cmd_setup(args):
    scope, idn = open_scope(
        FakeScope(None, args.fake_model) if args.fake else None, resource=args.resource
    )
    trig = PROFILE["trig"]
    cmds = [
        "SELect:CH1 ON",
        "SELect:CH2 ON",
        "CH1:COUPling DC",
        "CH2:COUPling DC",
        "CH1:SCAle 0.02",
        f"CH2:SCAle {args.ch2}",
        "CH1:POSition 0",
        "CH2:POSition 0",
        "HORizontal:MAIn:SCAle 1E-3",
        "ACQuire:MODe SAMple",
        f"{trig}:EDGE:SOUrce CH1",
        f"{trig}:EDGE:SLOpe RISe",
        f"{trig}:LEVel 0",
        f"{trig}:MODe AUTO",
    ]
    if PROFILE["trig"] == "TRIGger:A":
        cmds.append("HORizontal:RECOrdlength 10000")
    for c in cmds:
        scope.write(c)
    if PROFILE["npts"] is not None and PROFILE["trig"] == "TRIGger:A":
        PROFILE["npts"] = int(float(scope.query("HORizontal:RECOrdlength?")))
    print("scope:", idn)
    for k, v in read_settings(scope).items():
        print(f"  {k}: {v}")
    print("Probe settings were left alone: check they match the probes (1X or 10X).")


# ---------------------------------------------------------------- stand-ins for --fake
def _mux_reply(s, state):
    """eit_mux.ino's protocol. Returns (reply, new state); reply is None for an empty line, which it ignores."""
    if not s:
        return None, state
    if s == "?":
        return "eit_mux 1 " + " ".join(map(str, state)), state
    v = [int(x) for x in s.split()]
    if len(v) == 2:
        v = [v[0], v[0] % 8 + 1, v[1], v[1] % 8 + 1]
    return "ok " + " ".join(map(str, v)), v


class FakeArduino:
    """eit_mux.ino's protocol on a pseudo-terminal where there is one (so the real serial code runs),
    otherwise (Windows) on an in-process line."""

    def __init__(self):
        self.state = [1, 2, 3, 4]
        self.port, self.line = None, None
        if hasattr(os, "openpty"):
            import tty

            self.master, slave = os.openpty()
            tty.setraw(slave)
            self.port, self._slave = os.ttyname(slave), slave
            threading.Thread(target=self._run, daemon=True).start()
        else:
            self.line = _FakeLine(self)

    def _run(self):
        buf = b""
        while True:
            buf += os.read(self.master, 256)
            while b"\n" in buf:
                line, _, buf = buf.partition(b"\n")
                reply, self.state = _mux_reply(line.decode().strip(), self.state)
                if reply is not None:
                    os.write(self.master, (reply + "\n").encode())


class _FakeLine:
    def __init__(self, ard):
        self.ard, self.out = ard, []

    def write(self, data):
        for s in data.decode().splitlines():
            reply, self.ard.state = _mux_reply(s.strip(), self.ard.state)
            if reply is not None:
                self.out.append(reply)

    def readline(self):
        return self.out.pop(0) if self.out else ""

    def flush_input(self):
        self.out = []


class FakeScope:
    """TBS 1052B or TDS 3052B stand-in on a ring of eight 100 ohm resistors: CH1 = TP2, CH2 = TP4 =
    GAIN x (V+ - V-), 1-byte codes at 25 per division, 0.4 code rms noise."""

    RING = np.array(
        [100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0, 100.0]
    )  # put 110.0 in one to test

    def __init__(self, state_fn, model="tds"):
        self.state_fn = state_fn or (lambda: (1, 2, 3, 4))
        self.model = model
        self.npts = 10000 if model == "tds" else 2500
        self.rng = np.random.default_rng()
        self.src, self.state, self.vdiv = "CH1", "1", {"CH1": 0.02, "CH2": 1.0}
        self.tdiv, self.timeout = 1e-3, 10_000
        self.codes = {}

    def _volts(self):
        a, b, c, d = np.array(self.state_fn()) - 1
        g = 1.0 / self.RING
        lap = np.zeros((N_EL, N_EL))
        for k in range(N_EL):
            j = (k + 1) % N_EL
            lap[k, k] += g[k]
            lap[j, j] += g[k]
            lap[k, j] -= g[k]
            lap[j, k] -= g[k]
        i0 = 0.5e-3
        inj = np.zeros(N_EL)
        inj[a], inj[b] = i0, -i0
        phi = np.linalg.pinv(lap) @ inj
        return i0 * R_SENSE, GAIN * (phi[c] - phi[d])

    def write(self, cmd):
        c = cmd.split()
        key = c[0].upper()
        if key == "DATA:SOURCE":
            self.src = c[1].upper()
        elif key == "ACQUIRE:STATE" and c[1].upper() in ("RUN", "ON", "1"):
            self._acquire()
            self.state = "0"
        elif key.endswith(":SCALE") and key.startswith("CH"):
            self.vdiv[key[:3]] = float(c[1])

    def _acquire(self):
        a1, a2 = self._volts()
        fs = self.npts / (10 * self.tdiv)
        t = np.arange(self.npts) / fs + self.rng.uniform(0, 1e-4)
        for ch, amp, p in (("CH1", a1, 0.0), ("CH2", a2, np.radians(-7.0))):
            v = amp * np.sin(2 * np.pi * F0_NOMINAL * t + p)
            codes = np.round(
                v / (self.vdiv[ch] / CODES_PER_DIV) + self.rng.normal(0, 0.4, self.npts)
            )
            self.codes[ch] = np.clip(codes, -127, 127).astype(int)

    def query(self, cmd):
        c = cmd.upper()
        if c == "*IDN?":
            return f"TEKTRONIX,{'TDS 3052B' if self.model == 'tds' else 'TBS 1052B-EDU'},C000000,(simulated)"
        if c == "ACQUIRE:STATE?":
            return self.state
        if c == "HORIZONTAL:RECORDLENGTH?":
            return str(self.npts)
        if c.startswith("WFMPRE:"):
            return {
                "YMULT?": self.vdiv[self.src] / CODES_PER_DIV,
                "YZERO?": 0.0,
                "YOFF?": 0.0,
                "XINCR?": 10 * self.tdiv / self.npts,
                "XZERO?": 0.0,
            }[c[7:]]
        if c.endswith(":SCALE?") and c.startswith("CH"):
            return f"{self.vdiv[c[:3]]:.2E}"
        return {"HORIZONTAL:MAIN:SCALE?": f"{self.tdiv:.1E}"}.get(c, "simulated")

    def query_binary_values(self, *_a, **_k):
        return self.codes[self.src]


# ---------------------------------------------------------------- command line
def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = {n: sub.add_parser(n) for n in ("check", "set", "read", "frame", "setup")}
    for s in sp.values():
        s.add_argument(
            "--fake",
            action="store_true",
            help="simulated scope and Arduino (ring of 100 ohm)",
        )
        s.add_argument(
            "--fake-model",
            choices=["tds", "tbs"],
            default="tds",
            help="which scope --fake imitates",
        )
        s.add_argument(
            "--resource",
            help="scope VISA name, e.g. GPIB0::1::INSTR (default: found by itself)",
        )
        s.add_argument(
            "--port",
            help="Arduino serial port on this computer (default: the only one found)",
        )
        s.add_argument(
            "--relay", help="ADDRESS[:PORT] of mux_relay.py on the Arduino's computer"
        )
    sp["set"].add_argument("electrodes", nargs=4, type=int)
    sp["read"].add_argument("electrodes", nargs="*", type=int)
    sp["read"].add_argument(
        "--n", type=int, default=1, help="readings in a row (spread is printed)"
    )
    f = sp["frame"]
    f.add_argument(
        "out", help="CSV path, inside ../data/ unless absolute, e.g. S2_ring/ring.csv"
    )
    f.add_argument(
        "--n", type=int, default=1, help="frames back to back (name_1.csv ...)"
    )
    f.add_argument("--pattern", choices=["adjacent", "skip2"], default="adjacent")
    f.add_argument(
        "--ring", action="store_true", help="compare every reading with 12.5 ohm"
    )
    f.add_argument(
        "--note",
        default="",
        help="free text for log.csv (temperature, EC, anything odd)",
    )
    sp["setup"].add_argument(
        "--ch2", type=float, default=1.0, help="CH2 volts per division (default 1.0)"
    )
    args = p.parse_args()
    {
        "check": cmd_check,
        "set": cmd_set,
        "read": cmd_read,
        "frame": cmd_frame,
        "setup": cmd_setup,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
