#!/usr/bin/env python3
"""Checks this computer (and, if asked, the scope and Arduino) before a scan session.

  python check_setup.py                       # software, drivers, disk space
  python check_setup.py --hardware            # + scope and Arduino on this computer
  python check_setup.py --hardware --relay 192.168.1.20:5050    # Arduino on the other computer
  python check_setup.py --practice            # the same hardware checks on the simulated test ring

Each line is PASS, WARN or FAIL, with what to do about it. A copy goes to data/setup_check_<date>.txt.
The hardware checks only read; they don't save frames. Put the 100 ohm test ring on for them, or the tank.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
COLOR = sys.stdout.isatty() and sys.platform != "win32"
MARK = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", "skip": "skip"}
TINT = {"pass": "\033[32m", "warn": "\033[33m", "fail": "\033[31m", "skip": "\033[90m"}
lines: list[str] = []


def say(text=""):
    print(text)
    lines.append(text)


def show(status, name, text, advice=""):
    tag = MARK[status]
    tagc = f"{TINT[status]}{tag}\033[0m" if COLOR else tag
    print(f"  [{tagc}] {name}: {text}")
    lines.append(f"  [{tag}] {name}: {text}")
    if advice and status != "pass":
        say(f"         -> {advice}")


def basic_imports():
    """Plain imports first: if numpy is missing, the rest can't even load."""
    bad = []
    for mod, fix in (
        ("numpy", "pip install numpy"),
        ("scipy", "pip install scipy"),
        ("matplotlib", "pip install matplotlib"),
        ("tkinter", "reinstall Python from python.org with 'tcl/tk and IDLE' ticked"),
    ):
        try:
            __import__(mod)
        except ImportError:
            bad.append((mod, fix))
    return bad


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "--hardware", action="store_true", help="also check the scope and Arduino"
    )
    ap.add_argument(
        "--practice",
        action="store_true",
        help="hardware checks on the simulated test ring",
    )
    ap.add_argument("--port", help="Arduino serial port (found by itself if left out)")
    ap.add_argument("--relay", help="host:port of mux_relay.py on the other computer")
    ap.add_argument(
        "--resource", help="VISA name of the scope (found by itself if left out)"
    )
    ap.add_argument(
        "--gain", type=float, default=242.0, help="amplifier gain TP4 / (MEAS+ - MEAS-)"
    )
    a = ap.parse_args()

    say(f"EIT setup check, {datetime.now():%Y-%m-%d %H:%M}")
    say(f"Python {sys.version.split()[0]} at {sys.executable}")
    bad = basic_imports()
    if bad:
        for mod, fix in bad:
            show("fail", mod, "missing", fix)
        say("\nRun 'Setup (run once)' in the kit folder, then run this again.")
        return 1

    import eit_scan as sc  # noqa: E402  (needs numpy and scipy)

    nfail = 0

    def report(c):
        nonlocal nfail
        nfail += c.status == "fail"
        show(c.status, c.name, c.text, c.advice)

    say("\nThis computer")
    for c in sc.environment_report():
        report(c)

    if a.hardware or a.practice:
        say("\nScope and Arduino" + (" (simulated test ring)" if a.practice else ""))
        if a.hardware and not (a.port or a.relay or a.resource):
            # nothing given: use what the scan window last connected with (relay or port, VISA name)
            try:
                import json

                last = json.loads((sc.DATA_DIR / "scan_settings.json").read_text())
                if last.get("ard") == "relay" and last.get("relay"):
                    a.relay = last["relay"]
                elif last.get("ard") == "local" and last.get("port"):
                    a.port = last["port"]
                a.resource = last.get("resource") or None
                if a.relay or a.port:
                    say(
                        f"  (as the scan window last connected: {'relay ' + a.relay if a.relay else 'port ' + a.port})"
                    )
            except (OSError, ValueError):
                pass
        try:
            be = sc.HardwareBackend(
                port=a.port, relay=a.relay, resource=a.resource, fake=a.practice
            )
        except sc.ScanError as e:
            show(
                "fail",
                "Connect",
                str(e).splitlines()[0],
                "\n            ".join(str(e).splitlines()[1:]),
            )
            nfail += 1
        else:
            say(f"  {be.describe()}".replace("\n", "\n  "))
            try:
                report(sc.check_mux(be))
                c = sc.check_scope(be)
                if c.status != "pass":
                    show(
                        "warn",
                        "Scope settings",
                        c.text,
                        "setting it up for EIT (1 ms/div, CH1 20 mV, CH2 1 V)",
                    )
                    be.setup_scope(1.0)
                    c = sc.check_scope(be)
                report(c)
                sc.ea.GAIN = a.gain
                rs = sc.bench_readings(be, n=10)
                for c in (sc.check_drive(rs), sc.check_tp4(rs), sc.check_noise(rs)):
                    report(c)
                ev = sorted({e for r in rs for e in r.get("events", [])})
                for e in ev:
                    say(f"         note: {e}")
            except sc.ScanError as e:
                show("fail", "Readings", str(e).splitlines()[0])
                nfail += 1
            finally:
                be.close()

    say(
        "\n"
        + (
            "All good."
            if nfail == 0
            else f"{nfail} problem(s) to fix first (FAIL lines above)."
        )
    )
    try:
        sc.DATA_DIR.mkdir(parents=True, exist_ok=True)
        out = sc.DATA_DIR / f"setup_check_{datetime.now():%Y-%m-%d_%H%M}.txt"
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"(saved to {out})")
    except OSError:
        pass
    return 1 if nfail else 0


if __name__ == "__main__":
    sys.exit(main())
