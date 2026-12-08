#!/usr/bin/env python3
"""Pass multiplexer commands from the scope laptop to the Arduino over the network.

Why: with the Arduino and the scope on one computer (or a computer on its charger), a noise current
runs through the circuit's ground and swamps CH2. So the Arduino gets its own laptop, on battery,
and this script lets the scope laptop still switch the multiplexers.

Run it on the laptop the Arduino is plugged into (charger unplugged):
  python3 mux_relay.py                       # finds the Arduino, listens on port 5050
  python3 mux_relay.py --port COM5           # Windows, or if it finds more than one serial port
  python3 mux_relay.py --allow 192.168.4.7   # only accept the scope laptop's address
It prints this laptop's address. On the scope laptop:  python3 eit_acquire.py check --relay <address>
Close the Arduino IDE's Serial Monitor first: only one program can have the port open.
Needs Python 3. On Windows it also needs pyserial (python -m pip install pyserial); a Mac or Linux doesn't.
If the computer asks whether Python may accept incoming connections, allow it.
Only multiplexer commands are passed on ("?", or 2 or 4 numbers from 1 to 8). Ctrl-C stops it.
"""

import argparse
import glob
import os
import re
import socket
import sys
import time

BAUD = 115200
TCP_PORT = 5050
RESET_S = 2.0  # opening the port resets an Uno or Nano; it needs this long to start
VALID = re.compile(r"^(\?|[1-8] [1-8]|[1-8] [1-8] [1-8] [1-8])$")
ARDUINO_VIDS = {
    0x2341,
    0x2A03,
    0x1A86,
    0x0403,
    0x10C4,
}  # Arduino, Arduino.org, CH340, FTDI, CP210x
POSIX_GLOBS = (
    "/dev/cu.usbmodem*",
    "/dev/cu.usbserial*",
    "/dev/cu.wchusbserial*",
    "/dev/ttyACM*",
    "/dev/ttyUSB*",
)


class PosixSerial:
    """The few pyserial calls used here, with termios only (Mac and Linux)."""

    def __init__(self, port, timeout=2.0):
        import select
        import termios
        import tty

        self._select, self._termios = select, termios
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        tty.setraw(self.fd)
        attrs = termios.tcgetattr(self.fd)
        attrs[2] |= termios.CLOCAL | termios.CREAD
        attrs[4] = attrs[5] = getattr(termios, f"B{BAUD}")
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
                return b""
            if self._select.select([self.fd], [], [], left)[0]:
                try:
                    self.buf += os.read(self.fd, 256)
                except BlockingIOError:
                    pass
        line, _, self.buf = self.buf.partition(b"\n")
        return line + b"\n"

    def reset_input_buffer(self):
        self._termios.tcflush(self.fd, self._termios.TCIFLUSH)
        self.buf = b""

    def close(self):
        os.close(self.fd)


class ArduinoLost(Exception):
    """The serial port stopped working (USB unplugged, or the Arduino reset and came back)."""


class RelayError(Exception):
    """A problem the person at the Arduino's computer can fix (shown as a message, not a traceback)."""


def arduino_ports():
    """Serial ports that look like an Arduino (by USB ID with pyserial, else by name)."""
    try:
        from serial.tools import list_ports

        return [p.device for p in list_ports.comports() if p.vid in ARDUINO_VIDS]
    except ImportError:
        return sorted(p for g in POSIX_GLOBS for p in glob.glob(g))


def find_port():
    ports = arduino_ports()
    if not ports:
        raise RelayError(
            "No Arduino found on USB. Check the cable, or give the port with --port."
        )
    if len(ports) > 1:
        raise RelayError(
            f"More than one serial port: {ports}. Pick the Arduino with --port."
        )
    return ports[0]


def open_serial(port):
    try:
        import serial

        return serial.Serial(port, BAUD, timeout=2.0)
    except ImportError:
        if os.name == "nt":
            raise RelayError(
                "On Windows this needs pyserial: run 'Setup (run once)', or python -m pip install pyserial"
            ) from None
        return PosixSerial(port)


def read_line(ser):
    return ser.readline().decode(errors="replace").strip()


def open_arduino(port, reset_s=RESET_S):
    """Open the port, wait for the reset, and check eit_mux.ino answers. Returns (serial, its answer)."""
    ser = open_serial(port)
    time.sleep(reset_s)
    ser.reset_input_buffer()
    # The newline first ends any stray bytes the board picked up while starting (the sketch ignores
    # empty lines); those come back as one "err ..." line, which is skipped.
    ser.write(b"\n?\n")
    ident = ""
    for _ in range(4):
        ident = read_line(ser)
        if not ident or ident.startswith("eit_mux"):
            break
    if not ident.startswith("eit_mux"):
        ser.close()
        raise RelayError(
            f"The Arduino on {port} answered '{ident}', not 'eit_mux ...'. Is eit_mux.ino loaded on it, "
            "and is the Arduino IDE's Serial Monitor closed?"
        )
    return ser, ident


def first_open(port):
    """open_arduino at the start: a port that won't open becomes a message (reconnect retries instead)."""
    try:
        return open_arduino(port)
    except RelayError:
        raise
    except Exception as e:
        raise RelayError(
            f"Can't open {port} ({e}). Close the Arduino IDE (its Serial Monitor holds the port) and any "
            "other relay; if that's not it, unplug the Arduino, plug it back in and try again."
        ) from None


def my_addresses():
    """This laptop's network addresses (nothing is sent: a UDP 'connect' only picks the outgoing interface)."""
    main, addrs = [], set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))
        # the one the network traffic goes out on: listed first
        main = [s.getsockname()[0]]
        s.close()
    except OSError:
        pass
    try:
        addrs.update(
            a
            for a in socket.gethostbyname_ex(socket.gethostname())[2]
            if not a.startswith("127.")
        )
    except OSError:
        pass
    return main + sorted(addrs - set(main))


def listen(host, port):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # not on Windows: there it would let a second relay take the same port
    if sys.platform != "win32":
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(1)
    return srv


def handle(conn, ser, quiet=False, on_cmd=None, stop=None):
    """Pass commands from one connection to the Arduino until it closes. Returns the number passed.
    on_cmd(cmd, reply, n) is called for each one instead of printing; with a timeout set on conn,
    stop (a threading.Event) ends it."""
    buf = b""
    n = 0
    while True:
        try:
            data = conn.recv(256)
        except socket.timeout:
            if stop is not None and stop.is_set():
                return n
            continue
        if not data:
            return n
        buf += data
        while b"\n" in buf:
            line, _, buf = buf.partition(b"\n")
            cmd = line.decode(errors="replace").strip()
            if not VALID.match(cmd):
                reply = "err relay: not a multiplexer command"
            else:
                try:
                    ser.reset_input_buffer()
                    ser.write((cmd + "\n").encode())
                    reply = read_line(ser) or "err relay: no answer from the Arduino"
                except Exception as e:
                    # pyserial, termios or OS error: the USB link went away
                    conn.sendall(
                        b"err relay: lost the Arduino (USB cable?), reconnecting\n"
                    )
                    raise ArduinoLost(e) from e
                n += 1
            if on_cmd is not None:
                on_cmd(cmd, reply, n)
            elif not quiet or reply.startswith("err"):
                print(f"  {cmd:9s} -> {reply}", flush=True)
            conn.sendall((reply + "\n").encode())


def reconnect(ser, port):
    """Close the dead port and open it again once the Arduino is back (same port name)."""
    try:
        ser.close()
    except Exception:
        pass
    print(
        f"Lost the Arduino on {port}. Waiting for it to come back on the same port "
        "(if it went in another USB socket, stop this and start it with the new --port).",
        flush=True,
    )
    while True:
        time.sleep(1.0)
        try:
            ser, ident = open_arduino(port)
        except RelayError:  # a wrong answer from it still stops the relay
            raise
        except Exception:  # port not there yet
            continue
        print(f"Arduino back on {port}: {ident}", flush=True)
        return ser


def serve(srv, ser, port, allow=(), quiet=False):
    while True:
        conn, (ip, _) = srv.accept()
        if allow and ip not in allow:
            print(f"refused a connection from {ip} (not in --allow)")
            conn.close()
            continue
        print(f"scope laptop connected from {ip}", flush=True)
        lost = False
        try:
            n = handle(conn, ser, quiet)
        except ArduinoLost:
            n, lost = None, True
        except OSError as e:
            n = None
            print(f"connection lost: {e}")
        finally:
            conn.close()
        print(f"scope laptop disconnected ({n} commands)", flush=True)
        if lost:
            ser = reconnect(ser, port)


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--port", help="Arduino serial port (default: the only one found)")
    ap.add_argument(
        "--listen",
        type=int,
        default=TCP_PORT,
        help=f"network port (default {TCP_PORT})",
    )
    ap.add_argument(
        "--allow", nargs="*", default=[], help="only accept these IP addresses"
    )
    ap.add_argument(
        "--quiet", action="store_true", help="print only errors, not every command"
    )
    a = ap.parse_args()
    try:
        port = a.port or find_port()
        ser, ident = first_open(port)
    except RelayError as e:
        sys.exit(str(e))
    srv = listen("0.0.0.0", a.listen)
    print(f"Arduino on {port}: {ident}")
    addrs = my_addresses()
    print(
        "Listening. On the scope laptop use:  --relay "
        + (
            " or --relay ".join(f"{x}:{a.listen}" for x in addrs)
            or f"<this laptop's IP>:{a.listen}"
        )
    )
    print(
        "Keep this laptop on battery (charger unplugged). Ctrl-C to stop.", flush=True
    )
    try:
        serve(srv, ser, port, set(a.allow), a.quiet)
    except KeyboardInterrupt:
        print("stopped")
    except RelayError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
