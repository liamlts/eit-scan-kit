#!/usr/bin/env python3
"""Arduino relay window, for the computer the Arduino is plugged into when the scope is on another one.

Start it with 'Start Arduino relay' in the kit folder (double-click). It finds the Arduino, checks that
eit_mux.ino answers, and shows the address to type into the scan window under 'Arduino on relay'. Leave
it open while scanning. It also says whether the charger is plugged in (that brings the noise back on
CH2) and keeps the computer from sleeping while the relay runs.

  python relay_gui.py [--port COM5] [--listen 5050]

The relay itself is mux_relay.py (same protocol, same checks); this is a window around it.
"""

import argparse
import errno
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import mux_relay as mr
from ui_style import (
    BAD,
    BG,
    CARD,
    FB,
    FG,
    FH,
    FS,
    GOOD,
    GREY,
    HEADER,
    MONO,
    MUTED,
    SIZE,
    WARN,
    style_app,
)

HERE = Path(__file__).resolve().parent
LOG_FILE = HERE.parent / "data" / "relay_log.txt"
POLL_MS = 100
POWER_EVERY_MS = 5000
LOG_LINES = 400
DOT = "●"


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


# ---------------------------------------------------------------- computer
def power_source():
    """'battery', 'mains' or None if this computer can't tell."""
    try:
        if sys.platform == "win32":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [
                    ("ACLineStatus", ctypes.c_ubyte),
                    ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong),
                ]

            s = Status()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):  # pyright: ignore[reportAttributeAccessIssue]
                return None
            return {0: "battery", 1: "mains"}.get(s.ACLineStatus)
        if sys.platform == "darwin":
            out = subprocess.run(
                ["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3
            ).stdout
            if "'AC Power'" in out:
                return "mains"
            if "'Battery Power'" in out:
                return "battery"
            return None
        for p in Path("/sys/class/power_supply").glob("*"):
            if (p / "type").read_text().strip() == "Mains":
                return (
                    "mains" if (p / "online").read_text().strip() == "1" else "battery"
                )
    except Exception:
        return None
    return None


class KeepAwake:
    """No sleep while the relay runs: a sleeping laptop drops the scan computer mid-frame."""

    def __init__(self):
        self.proc = None

    def start(self):
        try:
            if sys.platform == "win32":
                import ctypes

                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)  # pyright: ignore[reportAttributeAccessIssue]
            elif sys.platform == "darwin" and self.proc is None:
                self.proc = subprocess.Popen(
                    ["caffeinate", "-i", "-w", str(os.getpid())]
                )
        except Exception:
            pass

    def stop(self):
        try:
            if sys.platform == "win32":
                import ctypes

                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)  # pyright: ignore[reportAttributeAccessIssue]
            elif self.proc is not None:
                self.proc.terminate()
                self.proc = None
        except Exception:
            pass


# ---------------------------------------------------------------- relay thread
class Relay:
    """mux_relay's serve loop in a thread that can be stopped, reporting to a queue."""

    def __init__(self, q):
        self.q = q
        self.stop = threading.Event()
        self.thread = None
        self.ser = None

    def running(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self, port, tcp_port):
        self.stop.clear()
        self.thread = threading.Thread(
            target=self._run, args=(port, tcp_port), daemon=True
        )
        self.thread.start()

    def _run(self, port, tcp_port):
        srv = None
        try:
            # the network port first: if another relay has it, say so before the Arduino's 2 s restart
            try:
                srv = mr.listen("0.0.0.0", tcp_port)
            except OSError as e:
                if e.errno in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", -1)):
                    raise mr.RelayError(
                        f"Network port {tcp_port} is already in use: is another relay running on this "
                        "computer (a second window, or an old black relay window)? Close it and press Start."
                    ) from None
                raise
            srv.settimeout(0.5)
            self.q.put(("arduino_busy", port))
            self.ser, ident = mr.first_open(port)
            self.q.put(("arduino_ok", port, ident))
            self.q.put(("listening", mr.my_addresses(), tcp_port))
            while not self.stop.is_set():
                try:
                    conn, (ip, _) = srv.accept()
                except socket.timeout:
                    continue
                conn.settimeout(0.5)
                self.q.put(("client", ip))
                lost, n = False, None
                try:
                    n = mr.handle(
                        conn,
                        self.ser,
                        on_cmd=lambda c, r, k: self.q.put(("cmd", c, r, k)),
                        stop=self.stop,
                    )
                except mr.ArduinoLost:
                    lost = True
                except OSError as e:
                    self.q.put(("log", f"connection lost: {e}"))
                finally:
                    conn.close()
                self.q.put(("client_gone", ip, n))
                if lost:
                    self._reconnect(port)
        except mr.RelayError as e:
            self.q.put(("error", str(e)))
        except Exception as e:
            self.q.put(("error", f"{type(e).__name__}: {e}", traceback.format_exc()))
        finally:
            for obj in (self.ser, srv):
                try:
                    if obj is not None:
                        obj.close()
                except Exception:
                    pass
            self.ser = None
            self.q.put(("stopped",))

    def _reconnect(self, port):
        """Wait for the Arduino to come back on the same port (mux_relay.reconnect, but stoppable)."""
        self.q.put(("arduino_lost", port))
        try:
            if self.ser is not None:
                self.ser.close()
        except Exception:
            pass
        while not self.stop.is_set():
            time.sleep(1.0)
            try:
                self.ser, ident = mr.open_arduino(port)
            except mr.RelayError:
                raise
            except Exception:  # not back yet
                continue
            self.q.put(("arduino_ok", port, ident))
            return


# ---------------------------------------------------------------- window
class RelayApp:
    def __init__(self, root, port=None, tcp_port=mr.TCP_PORT):
        self.root, self.tcp_port = root, tcp_port
        self.q = queue.Queue()
        self.relay = Relay(self.q)
        self.awake = KeepAwake()
        self.client = None  # IP of the scan computer while connected
        self.n_cmd = 0
        self.last_cmd_t = None
        self.last_text = ""
        self.addr = ""
        root.title("EIT Arduino relay")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build()
        self.find_ports(select=port)
        self.check_power()
        root.after(POLL_MS, self.poll)
        root.after(1000, self.tick)
        ports = list(self.port_box["values"])
        if port or len(ports) == 1:  # the usual case: one Arduino, so just start
            root.after(300, self.start)

    # ------------------------------------------------------------ layout
    def _build(self):
        r = self.root
        head = tk.Frame(r, bg=HEADER)
        head.pack(fill="x")
        tk.Label(head, text="Arduino relay", bg=HEADER, fg="white", font=FH).pack(
            side="left", padx=(16, 10), pady=12
        )
        tk.Label(
            head,
            text="on the computer the Arduino is plugged into",
            bg=HEADER,
            fg="#c9d3e6",
            font=FS,
        ).pack(side="left", pady=12)
        self.badge = tk.Label(
            head, text="STOPPED", bg=GREY, fg="white", font=FB, padx=12, pady=3
        )
        self.badge.pack(side="right", padx=16)

        body = ttk.Frame(r, padding=(14, 12, 14, 6))
        body.pack(fill="both", expand=True)
        body.columnconfigure(
            0, weight=1, minsize=600
        )  # fixed width: no jumping as texts change
        body.rowconfigure(3, weight=1)  # the details log takes the extra height

        # the address: the one thing the student has to read off this window
        addr = tk.Frame(
            body, bg=CARD, highlightbackground="#d5dbe3", highlightthickness=1
        )
        addr.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        tk.Label(
            addr,
            text="In the scan window, pick 'Arduino on relay' and type:",
            bg=CARD,
            fg=MUTED,
            font=FS,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(10, 0))
        self.addr_lbl = tk.Label(
            addr, text="...", bg=CARD, fg=FG, font=(MONO, SIZE + 14, "bold")
        )
        self.addr_lbl.grid(row=1, column=0, sticky="w", padx=14, pady=(2, 2))
        self.copy_btn = ttk.Button(
            addr, text="Copy", command=self.copy_addr, state="disabled"
        )
        self.copy_btn.grid(row=1, column=1, sticky="e", padx=14)
        addr.columnconfigure(0, weight=1)
        self.addr_more = tk.Label(
            addr, text="", bg=CARD, fg=MUTED, font=FS, justify="left", wraplength=540
        )
        self._wrap_to(addr, [self.addr_more], 30)
        self.addr_more.grid(
            row=2, column=0, columnspan=2, sticky="w", padx=14, pady=(0, 10)
        )

        # status rows
        rows = tk.Frame(
            body, bg=CARD, highlightbackground="#d5dbe3", highlightthickness=1
        )
        rows.grid(row=1, column=0, sticky="ew")
        rows.columnconfigure(1, weight=1)
        self.rows = {}
        for i, (key, title) in enumerate(
            (("arduino", "Arduino"), ("power", "Power"), ("scan", "Scan computer"))
        ):
            dot = tk.Label(rows, text=DOT, bg=CARD, fg=GREY, font=(FB[0], SIZE + 4))
            dot.grid(
                row=2 * i, column=0, rowspan=2, sticky="n", padx=(12, 6), pady=(8, 0)
            )
            tk.Label(rows, text=title, bg=CARD, fg=FG, font=FB).grid(
                row=2 * i, column=1, sticky="w", pady=(10, 0)
            )
            txt = tk.Label(
                rows,
                text="",
                bg=CARD,
                fg=MUTED,
                font=FS,
                justify="left",
                anchor="w",
                wraplength=500,
            )
            txt.grid(
                row=2 * i + 1,
                column=1,
                columnspan=2,
                sticky="w",
                padx=(0, 12),
                pady=(0, 10),
            )
            self.rows[key] = (dot, txt)
        self._wrap_to(rows, [t for _, t in self.rows.values()], 60)
        pick = tk.Frame(rows, bg=CARD)
        pick.grid(row=0, column=2, sticky="e", padx=12, pady=(8, 0))
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(
            pick, textvariable=self.port_var, width=16, state="readonly"
        )
        self.port_box.pack(side="left", padx=(0, 6))
        ttk.Button(pick, text="Find", command=self.find_ports).pack(side="left")

        # buttons
        bar = ttk.Frame(body)
        bar.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        self.start_btn = ttk.Button(
            bar, text="Start relay", style="Accent.TButton", command=self.start
        )
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(
            bar, text="Stop", style="Stop.TButton", command=self.stop, state="disabled"
        )
        self.stop_btn.pack(side="left", padx=8)
        self.log_btn = ttk.Button(bar, text="Show details", command=self.toggle_log)
        self.log_btn.pack(side="right")

        self.log_box = ScrolledText(
            body,
            height=9,
            width=70,
            font=(MONO, SIZE - 2),
            bg="white",
            fg=FG,
            relief="flat",
            bd=0,
            padx=6,
            pady=4,
            highlightthickness=1,
            highlightbackground="#d5dbe3",
            highlightcolor="#d5dbe3",
        )
        self.log_box.configure(state="disabled")
        self.status = tk.StringVar(value="")
        tk.Label(
            r, textvariable=self.status, bg=BG, fg=MUTED, font=FS, anchor="w"
        ).pack(fill="x", side="bottom", padx=14, pady=(0, 8))
        self._row("scan", GREY, "Waiting for the relay to start.")

    @staticmethod
    def _wrap_to(frame, labels, pad):
        """Wrap the labels' text at the frame's width, so nothing runs off the edge."""

        def fit(ev):
            for lbl in labels:
                lbl.configure(wraplength=max(200, ev.width - pad))

        frame.bind("<Configure>", fit, add="+")

    def _row(self, key, color, text):
        dot, txt = self.rows[key]
        dot.configure(fg=color)
        txt.configure(text=text)

    def _badge(self, text, color):
        self.badge.configure(text=text, bg=color)

    def log(self, text):
        line = f"{datetime.now():%H:%M:%S}  {text}"
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line + "\n")
        n = int(self.log_box.index("end-1c").split(".")[0])
        if n > LOG_LINES:
            self.log_box.delete("1.0", f"{n - LOG_LINES}.0")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")
        try:
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write(f"{datetime.now():%Y-%m-%d} {line}\n")
        except OSError:
            pass

    def toggle_log(self):
        if self.log_box.winfo_ismapped():
            self.log_box.grid_forget()
            self.log_btn.configure(text="Show details")
        else:
            self.log_box.grid(row=3, column=0, sticky="nsew", pady=(10, 0))
            self.log_btn.configure(text="Hide details")

    # ------------------------------------------------------------ actions
    def find_ports(self, select=None):
        ports = mr.arduino_ports()
        if select and select not in ports:
            ports.insert(0, select)
        self.port_box.configure(values=ports)
        if select:
            self.port_var.set(select)
        elif ports and self.port_var.get() not in ports:
            self.port_var.set(ports[0])
        if self.relay.running():
            return
        if not ports:
            self._row("arduino", BAD, "No Arduino on USB. Plug it in, then press Find.")
        elif len(ports) > 1:
            self._row(
                "arduino",
                WARN,
                f"{len(ports)} serial ports. Pick the Arduino (unplug it and press Find to see which "
                "one goes), then press Start relay.",
            )
        else:
            self._row("arduino", GREY, f"Found on {ports[0]}. Press Start relay.")

    def start(self):
        if self.relay.running():
            return
        port = self.port_var.get()
        if not port:
            self.find_ports()
            return
        self.relay.start(port, self.tcp_port)
        self.awake.start()
        self._badge("STARTING", WARN)
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.port_box.configure(state="disabled")

    def stop(self):
        if self.relay.running():
            self.relay.stop.set()
            self.status.set("Stopping ...")

    def copy_addr(self):
        if self.addr:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.addr)
            self.status.set(f"Copied {self.addr}")

    def check_power(self):
        src = power_source()
        if src == "battery":
            self._row(
                "power", GOOD, "On battery. Good: keep the charger out while scanning."
            )
        elif src == "mains":
            self._row(
                "power",
                BAD,
                "On the charger (or a desktop on the wall). Unplug the charger: it joins this computer "
                "to mains ground, and that puts noise on CH2.",
            )
        else:
            self._row(
                "power",
                GREY,
                "Can't tell. Make sure the charger is unplugged while scanning.",
            )
        self.root.after(POWER_EVERY_MS, self.check_power)

    def tick(self):
        """Keep 'last command ... ago' current."""
        if self.client and self.last_cmd_t is not None:
            self._scan_row()
        self.root.after(1000, self.tick)

    def _scan_row(self, last=""):
        if last:
            self.last_text = last
        ago = time.time() - self.last_cmd_t if self.last_cmd_t else None
        when = (
            "" if ago is None else (f", {ago:.0f} s ago" if ago >= 2 else ", just now")
        )
        self._row(
            "scan",
            GOOD,
            f"Connected from {self.client}. {plural(self.n_cmd, 'electrode setting')} passed on"
            + (f"; last {self.last_text}{when}" if self.n_cmd else "")
            + ".",
        )

    def on_close(self):
        if self.client and not messagebox.askyesno(
            "Arduino relay",
            "The scan computer is still connected. Closing stops the relay, and a scan running now "
            "loses the Arduino.\n\nClose anyway?",
        ):
            return
        self.relay.stop.set()
        if self.relay.thread is not None:
            self.relay.thread.join(timeout=3)
        self.awake.stop()
        self.root.destroy()

    # ------------------------------------------------------------ events from the relay thread
    def poll(self):
        try:
            for _ in range(200):
                try:
                    ev = self.q.get_nowait()
                except queue.Empty:
                    break
                self.handle(ev)
        finally:
            self.root.after(POLL_MS, self.poll)

    def handle(self, ev):
        kind = ev[0]
        if kind == "arduino_busy":
            self._row(
                "arduino", WARN, f"Opening {ev[1]} (the Arduino restarts, 2 s) ..."
            )
        elif kind == "arduino_ok":
            _, port, ident = ev
            self._row("arduino", GOOD, f"Answering on {port}: {ident}")
            self.log(f"Arduino on {port}: {ident}")
            if self.addr:  # back after a dropout
                self._badge("RUNNING", GOOD)
                if not self.client:
                    self._row(
                        "scan",
                        WARN,
                        "Waiting for the scan computer to connect again ...",
                    )
        elif kind == "arduino_lost":
            self._row(
                "arduino",
                BAD,
                f"Lost the Arduino on {ev[1]} (USB cable?). Waiting for it to come back on the same "
                "port. In another USB socket it gets a new port: Stop, Find, Start.",
            )
            self._badge("ARDUINO LOST", BAD)
            self.log(f"lost the Arduino on {ev[1]}")
        elif kind == "listening":
            _, addrs, tcp_port = ev
            full = [f"{a}:{tcp_port}" for a in addrs]
            self.addr = full[0] if full else ""
            if self.addr:
                self.addr_lbl.configure(text=self.addr, fg=FG)
                self.copy_btn.configure(state="normal")
                more = ("or " + ",  ".join(full[1:]) + "\n") if len(full) > 1 else ""
                self.addr_more.configure(
                    text=more
                    + "Both computers on the same network (campus Wi-Fi often blocks this; a phone "
                    "hotspot works). If the computer asks whether Python may use the network, allow it."
                )
            else:
                self.addr_lbl.configure(text="no network", fg=BAD)
                self.addr_more.configure(
                    text="Join the same Wi-Fi (or hotspot) as the scan computer."
                )
            self._badge("RUNNING", GOOD)
            self._row("scan", WARN, "Waiting for the scan computer to connect ...")
            self.log("listening on " + (", ".join(full) or f"port {tcp_port}"))
        elif kind == "client":
            self.client, self.n_cmd, self.last_cmd_t = ev[1], 0, None
            self._scan_row()
            self.log(f"scan computer connected from {ev[1]}")
        elif kind == "cmd":
            _, cmd, reply, n = ev
            self.n_cmd, self.last_cmd_t = n, time.time()
            if reply.startswith("err"):
                self.log(f"{cmd} -> {reply}")
            self._scan_row(f"{cmd} -> {reply}")
        elif kind == "client_gone":
            _, ip, n = ev
            self.client = None
            self._row(
                "scan",
                WARN if self.relay.running() and not self.relay.stop.is_set() else GREY,
                f"{ip} disconnected after {plural(n, 'setting')}. Waiting for it to connect again ..."
                if n is not None
                else f"{ip} was cut off when the Arduino dropped out. It can connect again once the "
                "Arduino is back.",
            )
            self.log(
                f"scan computer {ip} disconnected"
                + (f" ({plural(n, 'command')})" if n is not None else "")
            )
        elif kind == "log":
            self.log(ev[1])
        elif kind == "error":
            self.log("PROBLEM: " + ev[1])
            if len(ev) > 2:
                self.log(ev[2])
            self._row("arduino", BAD, ev[1])
            messagebox.showerror("Arduino relay", ev[1])
        elif kind == "stopped":
            self.client, self.addr = None, ""
            self.addr_lbl.configure(text="...", fg=FG)
            self.addr_more.configure(text="")
            self.copy_btn.configure(state="disabled")
            self.start_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled")
            self.port_box.configure(state="readonly")
            self._badge("STOPPED", GREY)
            self._row("scan", GREY, "The relay is stopped. Press Start relay.")
            self.awake.stop()
            self.status.set("")
            self.log("relay stopped")
            if self.rows["arduino"][0].cget("fg") == GOOD:
                self._row(
                    "arduino", GREY, f"{self.port_var.get()}: not open (relay stopped)."
                )


def main():
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument(
        "--port", help="the Arduino's serial port (default: the only one found)"
    )
    ap.add_argument(
        "--listen",
        type=int,
        default=mr.TCP_PORT,
        help=f"network port (default {mr.TCP_PORT})",
    )
    a = ap.parse_args()
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # pyright: ignore[reportAttributeAccessIssue]
        except Exception:
            pass
    root = tk.Tk()
    style_app(root)
    # no fixed size: the window fits its contents, and grows when the details are shown
    RelayApp(root, a.port, a.listen)
    root.update_idletasks()
    root.minsize(520, root.winfo_reqheight())
    root.mainloop()


if __name__ == "__main__":
    main()
