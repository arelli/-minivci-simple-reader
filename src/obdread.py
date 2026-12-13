#!/usr/bin/env python3
"""
obdread.py - read-only OBD-II core: adapters, protocols, decoders. Used by the GUI (obdread_gui.py)
and usable on its own from the command line.

Adapters:
  * J2534 pass-thru cables (Mini-VCI, Tactrix OpenPort, Mongoose, VXDIAG, ...) via their driver DLL
    from the Windows registry, plus a bundled open-source driver for Mini-VCI cables.
  * ELM327 adapters over USB/Bluetooth (COM port) or Wi-Fi (tcp://192.168.0.10:35000).
Protocols: CAN 11/29-bit at 500/250 kbit/s, KWP2000, ISO 9141-2, J1850 VPW/PWM (J2534 or ELM327).

Only read services are ever sent (enforced in Transport.request). Clearing codes, writing, actuator
tests and resets are never sent.

Command line:
  python obdread.py list | live [--log run.csv] | dtc | probe   [--j2534 NAME | --elm PORT] [--protocol P]
"""
import argparse
import csv
import ctypes
import os
import re
import socket
import struct
import sys
import time
from datetime import datetime

# Read services only. Never 0x04/0x14 (clear codes), 0x2E/0x3B (write), 0x30/0x31 (actuators/routines), 0x11 (reset), 0x27
__version__ = "1.0.0"

READ_ONLY_SERVICES = {0x01, 0x02, 0x03, 0x05, 0x06, 0x07, 0x09, 0x13, 0x17, 0x1A, 0x21}


# --------------------------------------------------------------------------- #
# OBD-II PID decoders (SAE J1979)
# --------------------------------------------------------------------------- #
def _u16(d):
    return d[0] * 256 + d[1]


def _pct(x):
    return round(x * 100 / 255, 1)


def _trim(x):
    return round((x - 128) * 100 / 128, 2)


def _fuel_sys(v):
    return {0: "-", 1: "OL", 2: "CL", 4: "OL-drive", 8: "OL-fault", 16: "CL-fault"}.get(v, hex(v))


def _o2(label):
    return lambda d: [(label, round(d[0] / 200, 3), "V"),
                      (label + " trim", "unused" if d[1] == 0xFF else _trim(d[1]), "%")]


# pid -> (data bytes, decoder returning [(name, value, unit), ...])
PIDS = {
    0x01: (4, lambda d: [("MIL", "ON" if d[0] & 0x80 else "OFF", ""), ("DTC count", d[0] & 0x7F, "")]),
    0x03: (2, lambda d: [("Fuel system 1", _fuel_sys(d[0]), ""), ("Fuel system 2", _fuel_sys(d[1]), "")]),
    0x04: (1, lambda d: [("Calc load", _pct(d[0]), "%")]),
    0x05: (1, lambda d: [("Coolant temp", d[0] - 40, "C")]),
    0x06: (1, lambda d: [("Short FT B1", _trim(d[0]), "%")]),
    0x07: (1, lambda d: [("Long FT B1", _trim(d[0]), "%")]),
    0x0B: (1, lambda d: [("MAP", d[0], "kPa")]),
    0x0C: (2, lambda d: [("Engine speed", _u16(d) / 4, "rpm")]),
    0x0D: (1, lambda d: [("Vehicle speed", d[0], "km/h")]),
    0x0E: (1, lambda d: [("Ignition advance", d[0] / 2 - 64, "deg")]),
    0x0F: (1, lambda d: [("Intake air temp", d[0] - 40, "C")]),
    0x10: (2, lambda d: [("MAF", _u16(d) / 100, "g/s")]),
    0x11: (1, lambda d: [("Throttle pos", _pct(d[0]), "%")]),
    0x14: (2, _o2("O2 B1S1")),
    0x15: (2, _o2("O2 B1S2")),
    0x16: (2, _o2("O2 B1S3")),
    0x17: (2, _o2("O2 B1S4")),
    0x18: (2, _o2("O2 B2S1")),
    0x19: (2, _o2("O2 B2S2")),
    0x13: (1, lambda d: [("O2 sensors present", " ".join(n for b, n in ((1, "B1S1"), (2, "B1S2"), (4, "B1S3"), (8, "B1S4"),
                                                                  (16, "B2S1"), (32, "B2S2")) if d[0] & b) or "none", "")]),
    0x1C: (1, lambda d: [("OBD standard", {1: "OBD-II", 2: "OBD", 3: "OBD+OBD-II", 6: "EOBD", 7: "EOBD+OBD-II",
                                         9: "EOBD+OBD+OBD-II"}.get(d[0], str(d[0])), "")]),
    0x1F: (2, lambda d: [("Run time", _u16(d), "s")]),
    0x08: (1, lambda d: [("Short FT B2", _trim(d[0]), "%")]),
    0x09: (1, lambda d: [("Long FT B2", _trim(d[0]), "%")]),
    0x0A: (1, lambda d: [("Fuel pressure", d[0] * 3, "kPa")]),
    0x12: (1, lambda d: [("Secondary air status", {1: "upstream", 2: "downstream", 4: "outside/off",
                                                    8: "pump on"}.get(d[0], hex(d[0])), "")]),
    0x1E: (1, lambda d: [("Aux input (PTO)", "ON" if d[0] & 1 else "OFF", "")]),
    0x22: (2, lambda d: [("Fuel rail pressure (rel)", round(_u16(d) * 0.079, 1), "kPa")]),
    0x23: (2, lambda d: [("Fuel rail pressure", _u16(d) * 10, "kPa")]),
    0x2C: (1, lambda d: [("EGR commanded", _pct(d[0]), "%")]),
    0x2D: (1, lambda d: [("EGR error", _trim(d[0]), "%")]),
    0x2F: (1, lambda d: [("Fuel level", _pct(d[0]), "%")]),
    0x32: (2, lambda d: [("EVAP vapour pressure", round(int.from_bytes(d[:2], "big", signed=True) / 4, 1), "Pa")]),
    0x3C: (2, lambda d: [("Catalyst temp B1S1", round(_u16(d) / 10 - 40, 1), "C")]),
    0x3D: (2, lambda d: [("Catalyst temp B2S1", round(_u16(d) / 10 - 40, 1), "C")]),
    0x3E: (2, lambda d: [("Catalyst temp B1S2", round(_u16(d) / 10 - 40, 1), "C")]),
    0x3F: (2, lambda d: [("Catalyst temp B2S2", round(_u16(d) / 10 - 40, 1), "C")]),
    0x4D: (2, lambda d: [("Time with MIL on", _u16(d), "min")]),
    0x4E: (2, lambda d: [("Time since codes cleared", _u16(d), "min")]),
    0x51: (1, lambda d: [("Fuel type", {1: "Petrol", 2: "Methanol", 3: "Ethanol", 4: "Diesel", 5: "LPG", 6: "CNG",
                                        8: "Electric", 17: "Hybrid petrol", 19: "Hybrid diesel"}.get(d[0], str(d[0])),
                          "")]),
    0x52: (1, lambda d: [("Ethanol content", _pct(d[0]), "%")]),
    0x53: (2, lambda d: [("EVAP abs vapour pressure", round(_u16(d) / 200, 2), "kPa")]),
    0x59: (2, lambda d: [("Fuel rail abs pressure", _u16(d) * 10, "kPa")]),
    0x5A: (1, lambda d: [("Rel accel pedal", _pct(d[0]), "%")]),
    0x5B: (1, lambda d: [("Hybrid battery remaining", _pct(d[0]), "%")]),
    0x5C: (1, lambda d: [("Engine oil temp", d[0] - 40, "C")]),
    0x5D: (2, lambda d: [("Injection timing", round(_u16(d) / 128 - 210, 2), "deg")]),
    0x5E: (2, lambda d: [("Fuel rate", round(_u16(d) / 20, 2), "L/h")]),
    0x61: (1, lambda d: [("Driver demand torque", d[0] - 125, "%")]),
    0x62: (1, lambda d: [("Actual engine torque", d[0] - 125, "%")]),
    0x63: (2, lambda d: [("Reference torque", _u16(d), "Nm")]),
    0xA6: (4, lambda d: [("Odometer", round(int.from_bytes(d[:4], "big") / 10, 1), "km")]),
    0x21: (2, lambda d: [("Distance w/ MIL", _u16(d), "km")]),
    0x2E: (1, lambda d: [("EVAP purge cmd", _pct(d[0]), "%")]),
    0x30: (1, lambda d: [("Warm-ups since clear", d[0], "")]),
    0x31: (2, lambda d: [("Distance since clear", _u16(d), "km")]),
    0x33: (1, lambda d: [("Baro pressure", d[0], "kPa")]),
    0x42: (2, lambda d: [("ECU voltage", round(_u16(d) / 1000, 2), "V")]),
    0x43: (2, lambda d: [("Absolute load", round(_u16(d) * 100 / 255, 1), "%")]),
    0x44: (2, lambda d: [("Lambda cmd", round(_u16(d) / 32768, 3), "")]),
    0x45: (1, lambda d: [("Rel throttle", _pct(d[0]), "%")]),
    0x46: (1, lambda d: [("Ambient temp", d[0] - 40, "C")]),
    0x47: (1, lambda d: [("Abs throttle B", _pct(d[0]), "%")]),
    0x49: (1, lambda d: [("Accel pedal D", _pct(d[0]), "%")]),
    0x4C: (1, lambda d: [("Throttle actuator cmd", _pct(d[0]), "%")]),
}


for _i in range(8):
    PIDS[0x24 + _i] = (4, (lambda n: lambda d: [("O2 S%d lambda" % n, round(_u16(d) * 2 / 65536, 3), ""),
                                                ("O2 S%d voltage" % n, round(_u16(d[2:]) * 8 / 65536, 3), "V")])(_i + 1))
    PIDS[0x34 + _i] = (4, (lambda n: lambda d: [("O2 S%d lambda (wb)" % n, round(_u16(d) * 2 / 65536, 3), ""),
                                                ("O2 S%d current" % n, round(_u16(d[2:]) / 256 - 128, 2), "mA")])(_i + 1))


def decode_dtc(a, b):
    return "%s%d%X%02X" % ("PCBU"[a >> 6], (a >> 4) & 3, a & 0xF, b)


def parse_dtcs(responses, service_resp, is_can):
    codes = []
    for r in responses:
        if not r or r[0] != service_resp:
            continue
        body = r[1:]
        if is_can and body:
            body = body[1:1 + 2 * body[0]]  # first byte = number of codes
        for i in range(0, len(body) - 1, 2):
            if body[i] or body[i + 1]:
                c = decode_dtc(body[i], body[i + 1])
                if c not in codes:
                    codes.append(c)
    return codes



# --------------------------------------------------------------------------- #
# Diagnostics beyond live data (all read-only)
# --------------------------------------------------------------------------- #
def decode_readiness(d):
    """Mode 01 PID 01 (4 bytes) -> [(monitor, 'complete'|'NOT complete'|'n/a')] for a petrol engine."""
    a, b, c, e = d[:4]
    rows = []
    for bit, name in ((0, "Misfire"), (1, "Fuel system"), (2, "Comprehensive components")):
        rows.append((name, "n/a" if not b & (1 << bit) else ("NOT complete" if b & (1 << (bit + 4)) else "complete")))
    for bit, name in ((0, "Catalyst"), (1, "Heated catalyst"), (2, "EVAP system"), (3, "Secondary air"),
                      (4, "A/C refrigerant"), (5, "O2 sensor"), (6, "O2 sensor heater"), (7, "EGR system")):
        rows.append((name, "n/a" if not c & (1 << bit) else ("NOT complete" if e & (1 << bit) else "complete")))
    return rows


def _bitmap_pids(bits, base):
    return [base + i + 1 for i in range(32) if bits & (1 << (31 - i))]


def read_freeze_frame(t):
    """Mode 02 frame 0 -> (dtc or None, [(name, value, unit)])."""
    d = [r for r in t.request(b"\x02\x02\x00", 1.0) if len(r) >= 5 and r[0] == 0x42 and r[1] == 0x02]
    if not d or d[0][3:5] == b"\x00\x00":
        return None, []
    dtc = decode_dtc(d[0][3], d[0][4])
    sup = [r for r in t.request(b"\x02\x00\x00", 1.0) if len(r) >= 7 and r[0] == 0x42]
    pids = _bitmap_pids(int.from_bytes(sup[0][3:7], "big"), 0) if sup else []
    rows = []
    for p in pids:
        if p in PIDS and p != 0x02:
            n, fn = PIDS[p]
            rr = [r for r in t.request(bytes([0x02, p, 0x00]), 0.8) if len(r) >= 3 + n and r[0] == 0x42 and r[1] == p]
            if rr:
                rows += fn(rr[0][3:3 + n])
    return dtc, rows


O2_TIDS = {1: ("Rich-to-lean threshold voltage", 0.005, "V"), 2: ("Lean-to-rich threshold voltage", 0.005, "V"),
           3: ("Low voltage for switch-time calc", 0.005, "V"), 4: ("High voltage for switch-time calc", 0.005, "V"),
           5: ("Rich-to-lean switch time", 0.004, "s"), 6: ("Lean-to-rich switch time", 0.004, "s"),
           7: ("Minimum sensor voltage in test", 0.005, "V"), 8: ("Maximum sensor voltage in test", 0.005, "V"),
           9: ("Time between sensor transitions", 0.04, "s"), 10: ("Sensor period", 0.04, "s")}


def read_o2_tests(t):
    """Mode 05 (non-CAN) -> [(sensor, test, value, min, max, unit, verdict)]."""
    rows = []
    for sensor, label in ((1, "B1S1 (front)"), (2, "B1S2 (rear)")):
        sup = [r for r in t.request(bytes([5, 0, sensor]), 0.8) if len(r) >= 7 and r[0] == 0x45]
        if not sup:
            continue
        for tid in _bitmap_pids(int.from_bytes(sup[0][3:7], "big"), 0):
            if tid not in O2_TIDS:
                continue
            name, k, unit = O2_TIDS[tid]
            rr = [r for r in t.request(bytes([5, tid, sensor]), 0.8) if len(r) >= 4 and r[0] == 0x45 and r[1] == tid]
            if not rr:
                continue
            v = rr[0][3:]
            val = round(v[0] * k, 3)
            lo = round(v[1] * k, 3) if len(v) >= 3 else ""
            hi = round(v[2] * k, 3) if len(v) >= 3 else ""
            if lo == "":
                verdict = ""
            elif val == 0 and tid in (7, 9, 10):
                verdict = "not measured yet"
            else:
                verdict = "PASS" if lo <= val <= hi else "outside limits"
            rows.append((label, name, val, lo, hi, unit, verdict))
    return rows


MID_NAMES = {0x01: "O2 sensor B1S1", 0x02: "O2 sensor B1S2", 0x03: "O2 sensor B1S3", 0x05: "O2 sensor B2S1",
             0x06: "O2 sensor B2S2", 0x21: "Catalyst B1", 0x22: "Catalyst B2", 0x31: "EGR / VVT", 0x39: "EVAP 0.150\"",
             0x3A: "EVAP 0.090\"", 0x3B: "EVAP 0.040\"", 0x3C: "EVAP 0.020\"", 0x3D: "Purge flow",
             0x41: "O2 heater B1S1", 0x42: "O2 heater B1S2", 0x45: "O2 heater B2S1", 0x61: "Heated catalyst B1",
             0x71: "Secondary air", 0x81: "Fuel system B1", 0x82: "Fuel system B2", 0xA1: "Misfire (general)"}
MID_NAMES.update({0xA1 + c: "Misfire cylinder %d" % c for c in range(1, 13)})


def read_mode06_can(t):
    """Mode 06 on CAN: per monitor (MID) several tests, each with value/min/max in standard scaling ids."""
    mids, base = [], 0
    while base <= 0xE0:
        r = [x for x in t.request(bytes([6, base]), 1.0) if len(x) >= 6 and x[0] == 0x46 and x[1] == base]
        if not r:
            break
        bits = int.from_bytes(r[0][2:6], "big")
        mids += [m for m in _bitmap_pids(bits, base) if m % 0x20]
        if not bits & 1:
            break
        base += 0x20
    rows = []
    for mid in mids:
        for r in t.request(bytes([6, mid]), 1.0):
            if len(r) < 11 or r[0] != 0x46 or r[1] != mid:
                continue
            body = r[1:]
            for i in range(0, len(body) - 8, 9):
                m, tid, uas = body[i], body[i + 1], body[i + 2]
                val, lo, hi = (int.from_bytes(body[i + k:i + k + 2], "big") for k in (3, 5, 7))
                ok = lo <= val <= hi
                rows.append(("%s (MID %02X)" % (MID_NAMES.get(m, "Monitor"), m), "%02X" % tid, val,
                             "range", "%d - %d (scale id %02X)" % (lo, hi, uas), "PASS" if ok else "FAIL"))
    return rows


def read_mode06(t):
    """Mode 06 -> [(test, component, value, limit_type, limit, verdict)] in raw manufacturer units."""
    if t.is_can:
        return read_mode06_can(t)
    sup = [r for r in t.request(b"\x06\x00", 1.0) if len(r) >= 6 and r[0] == 0x46 and r[1] == 0]
    rows = []
    if not sup:
        return rows
    for tid in _bitmap_pids(int.from_bytes(sup[0][2:6], "big"), 0):
        for r in t.request(bytes([6, tid]), 1.0):
            if len(r) >= 7 and r[0] == 0x46 and r[1] == tid:
                cid, val, lim = r[2], r[3] * 256 + r[4], r[5] * 256 + r[6]
                is_min = bool(cid & 0x80)
                ok = val >= lim if is_min else val <= lim
                rows.append(("%02X" % tid, "%02X" % (cid & 0x7F), val, "min" if is_min else "max", lim,
                             "PASS" if ok else "FAIL"))
    return rows


IPT_NAMES = ["OBD monitoring conditions met", "Ignition cycles", "Catalyst B1 completions", "Catalyst B1 conditions",
             "Catalyst B2 completions", "Catalyst B2 conditions", "O2 sensor B1 completions", "O2 sensor B1 conditions",
             "O2 sensor B2 completions", "O2 sensor B2 conditions", "EGR/VVT completions", "EGR/VVT conditions",
             "Secondary air completions", "Secondary air conditions", "EVAP completions", "EVAP conditions",
             "Rear O2 B1 completions", "Rear O2 B1 conditions", "Rear O2 B2 completions", "Rear O2 B2 conditions"]


def read_vehicle_info(t):
    """Mode 09 -> dict with VIN, calibration ID, CVN, in-use performance counters."""
    info = {}
    def frames(pid, to=2.0):
        rr = [r for r in t.request(bytes([9, pid]), to) if len(r) >= 3 and r[0] == 0x49 and r[1] == pid]
        return [r for r in sorted(rr, key=lambda r: r[2])]
    vin = read_vin(t)
    if vin:
        info["VIN"] = vin
    cal = b"".join(r[3:7] for r in frames(4)).replace(b"\x00", b"").decode("ascii", "replace")
    if cal:
        info["Calibration ID"] = cal
    cvn = frames(6)
    if cvn:
        info["Calibration verification no."] = " ".join(r[3:7].hex().upper() for r in cvn)
    ipt = b"".join(r[3:7] for r in frames(8))
    for i in range(0, min(len(ipt), 2 * len(IPT_NAMES)), 2):
        info["In-use: " + IPT_NAMES[i // 2]] = ipt[i] * 256 + ipt[i + 1]
    return info


# Manufacturer local IDs (mode 21) found on a 2013 Toyota Aygo engine ECU. Their meaning is not published;
# shown as raw numbers so they can be watched/recorded and compared with Techstream.
TOYOTA_21 = {0xB0: 2, 0xD1: 1, 0xE1: 2, 0xE4: 1, 0xE5: 1, 0xE8: 3, 0xE9: 4, 0xEB: 2, 0xEF: 3}


def open_kwp_module(dev, addr):
    """KWP2000 fast init with physical addressing to one module (e.g. 0x58 = airbag). Returns a transport."""
    t = object.__new__(J2534Transport)
    t.dev, t.ch, t.is_can = dev, None, False
    bits, py_bits = dll_bits(dev["dll"]), struct.calcsize("P") * 8
    if bits and bits != py_bits:
        raise J2534Error("driver bitness mismatch")
    t.dll = ctypes.WinDLL(dev["dll"])
    _apply_env(dev)
    t.dev_id = u32()
    t._check(t.dll.PassThruOpen(None, ctypes.byref(t.dev_id)), "PassThruOpen")
    try:
        t._connect(ISO14230, 10400)
        t._set_config([(DATA_RATE, 10400), (LOOPBACK, 0)])
        t._pass_all_filter()
        req, resp = t._msg(ISO14230, [0x81, addr, 0xF1, 0x81]), PASSTHRU_MSG()
        t._check(t.dll.PassThruIoctl(t.ch, FAST_INIT, ctypes.byref(req), ctypes.byref(resp)),
                 "Module 0x%02X did not answer fast init" % addr)
    except Exception:
        t.close()
        raise
    t.kwp_target = addr
    t.clear_rx = True
    t.description = "KWP2000 module 0x%02X" % addr
    return t


def _txt(d):
    if d and sum(32 <= b < 127 for b in d) >= len(d) * 0.6:
        return "".join(chr(b) if 32 <= b < 127 else " " for b in d).strip()
    return d.hex(" ").upper()


def discover_extras(t):
    """Manufacturer 'mode 21' local IDs (found on Toyota K-line ECUs). Returns the IDs that answer, or []."""
    if t.is_can:
        return []
    try:
        if read_toyota_extra(t, 0xE0) is None and read_toyota_extra(t, 0xC0) is None:
            return []
        return [lid for lid in TOYOTA_21 if read_toyota_extra(t, lid) is not None]
    except Exception:
        return []


KNOWN_KWP_MODULES = {0x10: "Engine", 0x18: "Transmission", 0x28: "ABS / brakes", 0x29: "ABS / brakes",
                     0x40: "Body", 0x54: "Radio (seen on Toyota Aygo)", 0x58: "Airbag (seen on Toyota Aygo)",
                     0x60: "Instrument cluster", 0xC0: "Immobiliser"}


def scan_kwp_modules(dev, addrs=None, progress=None):
    """Find modules that answer KWP2000 fast init on the K-line and read what they offer (read-only).
    Returns {addr: {label: value}}. A full scan of 254 addresses takes a few minutes."""
    found = {}
    addrs = list(addrs or range(1, 0xFF))
    for n, addr in enumerate(addrs):
        if progress:
            progress(n, len(addrs), addr)
        if addr in (0x33, 0xF1):
            continue
        try:
            t = open_kwp_module(dev, addr)
        except Exception:
            continue
        info = {}
        try:
            for req, resp, label, kind in ((b"\x13", 0x53, "Fault codes", "dtc"),
                                           (b"\x17\xff\x00", 0x57, "Fault codes (status)", "raw"),
                                           (b"\x1a\x80", 0x5A, "ECU identification", "txt"),
                                           (b"\x21\x03", 0x61, "Local ID 03", "txt")):
                r = [x for x in t.request(req, 1.0) if x and x[0] == resp]
                if not r:
                    continue
                body = r[0][1:]
                if kind == "dtc":
                    cnt = body[0] if body else 0
                    codes = [decode_dtc(body[1 + 2 * i], body[2 + 2 * i]) for i in range(cnt) if 2 + 2 * i < len(body)]
                    info[label] = ", ".join(codes) if codes else "none"
                elif kind == "raw":
                    cnt = body[0] if body else 0
                    codes = ["%02X%02X" % (body[1 + 2 * i], body[2 + 2 * i]) for i in range(cnt) if 2 + 2 * i < len(body)]
                    info[label] = ", ".join(codes) if codes else "none"
                else:
                    info[label] = _txt(body[1:])
        finally:
            t.close()
        found[addr] = info or {"(answers)": "no readable data"}
    return found


def read_toyota_extra(t, lid):
    rr = [r for r in t.request(bytes([0x21, lid]), 0.6) if len(r) >= 2 and r[0] == 0x61 and r[1] == lid]
    return rr[0][2:] if rr else None


# --------------------------------------------------------------------------- #
# Transport base
# --------------------------------------------------------------------------- #
class Transport:
    description = "?"
    is_can = False

    def request(self, payload, timeout=1.0):
        if payload[0] not in READ_ONLY_SERVICES:
            raise PermissionError("Service 0x%02X blocked: this tool is read-only" % payload[0])
        return self._query(bytes(payload), timeout)

    def _query(self, payload, timeout):
        raise NotImplementedError

    def battery_voltage(self):
        return None

    def keepalive(self):
        pass

    def close(self):
        pass


# --------------------------------------------------------------------------- #
# J2534 pass-thru (Mini-VCI etc.)
# --------------------------------------------------------------------------- #
u32 = ctypes.c_uint32  # Windows 'unsigned long' is 32-bit


class PASSTHRU_MSG(ctypes.Structure):
    _fields_ = [("ProtocolID", u32), ("RxStatus", u32), ("TxFlags", u32), ("Timestamp", u32),
                ("DataSize", u32), ("ExtraDataIndex", u32), ("Data", ctypes.c_uint8 * 4128)]


class SBYTE_ARRAY(ctypes.Structure):
    _fields_ = [("NumOfBytes", u32), ("BytePtr", ctypes.POINTER(ctypes.c_uint8))]


class SCONFIG(ctypes.Structure):
    _fields_ = [("Parameter", u32), ("Value", u32)]


class SCONFIG_LIST(ctypes.Structure):
    _fields_ = [("NumOfParams", u32), ("ConfigPtr", ctypes.POINTER(SCONFIG))]


J1850VPW, J1850PWM, ISO9141, ISO14230, ISO15765 = 1, 2, 3, 4, 6
CAN_29BIT_ID = 0x100

# Protocol keys, in the order "auto" tries them (the last one that worked is tried first).
PROTOCOLS = ["auto", "can", "kwp", "iso9141", "can29", "can250", "can29_250", "j1850vpw", "j1850pwm"]
PROTOCOL_LABELS = {"auto": "Auto-detect", "can": "CAN 11-bit 500k (most cars 2008+)", "can29": "CAN 29-bit 500k",
                   "can250": "CAN 11-bit 250k", "can29_250": "CAN 29-bit 250k",
                   "kwp": "KWP2000 fast init (K-line)", "iso9141": "ISO 9141-2 (K-line)",
                   "j1850vpw": "J1850 VPW (older GM)", "j1850pwm": "J1850 PWM (older Ford)"}
READ_VBATT, FIVE_BAUD_INIT, FAST_INIT, CLEAR_RX_BUFFER = 3, 4, 5, 8
SET_CONFIG, DATA_RATE, LOOPBACK = 2, 1, 3
P3_MIN, P4_MIN = 0x0A, 0x0C  # units of 0.5 ms
PASS_FILTER, FLOW_CONTROL_FILTER = 1, 3
TX_MSG_TYPE, TX_INDICATION = 0x01, 0x08
ISO15765_FRAME_PAD = 0x40
ERR_TIMEOUT, ERR_BUFFER_EMPTY = 0x09, 0x10


class J2534Error(Exception):
    pass


def list_j2534_devices():
    if os.name != "nt":
        return []
    import winreg
    out, seen = [], set()
    for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
        try:
            root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\PassThruSupport.04.04",
                                  0, winreg.KEY_READ | view)
        except OSError:
            continue
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                k = winreg.OpenKey(root, sub, 0, winreg.KEY_READ | view)
                lib = winreg.QueryValueEx(k, "FunctionLibrary")[0]
            except OSError:
                continue
            try:
                name = winreg.QueryValueEx(k, "Name")[0]
            except OSError:
                name = sub
            protos = []
            for p in ("ISO15765", "ISO14230", "ISO9141", "CAN"):
                try:
                    if winreg.QueryValueEx(k, p)[0]:
                        protos.append(p)
                except OSError:
                    pass
            if lib.lower() not in seen:
                seen.add(lib.lower())
                out.append({"name": name, "dll": lib, "protocols": protos})
    return out


HERE = os.path.dirname(os.path.abspath(__file__))
APP_NAME = "MiniVCI Simple Reader"


def resource_dir():
    """Folder with bundled files (PyInstaller unpacks them to sys._MEIPASS)."""
    return getattr(sys, "_MEIPASS", HERE)


def data_dir():
    """Per-user settings folder (%APPDATA%\\MiniVCI Simple Reader)."""
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, APP_NAME)
    os.makedirs(d, exist_ok=True)
    return d


def bundled_mvci_dll():
    """Open-source Mini-VCI driver (github.com/falcon35180/MVCI-J2534) built for this Python's bitness."""
    name = "mvci64.dll" if struct.calcsize("P") == 8 else "mvci32.dll"
    for folder in (os.path.join(resource_dir(), "mvci"), os.path.join(HERE, "mvci"),
                   os.path.join(HERE, "..", "drivers", "mvci", "bin")):
        p = os.path.normpath(os.path.join(folder, name))
        if os.path.exists(p):
            return p
    return None


def list_serial_ports():
    """[(port, description, 'VID:PID')], likely Mini-VCI/FTDI ports first."""
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    out = []
    for p in list_ports.comports():
        vp = "%04X:%04X" % (p.vid, p.pid) if p.vid is not None else ""
        out.append((p.device, p.description or "", vp))
    likely = lambda x: ("VCI" in x[1].upper()) or x[2].startswith("0403")
    return sorted(out, key=lambda x: (not likely(x), x[0]))


def mvci_devices():
    dll = bundled_mvci_dll()
    if not dll:
        return []
    out = []
    for port, desc, vp in list_serial_ports():
        if not (vp.startswith("0403") or "VCI" in desc.upper()):
            continue  # Mini-VCI cables use an FTDI USB chip (VID 0403)
        num = re.sub(r"\D", "", port)
        out.append({"name": "Mini-VCI (open driver) on %s - %s %s" % (port, desc, vp), "dll": dll,
                    "env": {"MVCI_USED2XX": "0", "MVCI_COMPORT": num}, "protocols": []})
    return out


def _apply_env(dev):
    for k, v in dev.get("env", {}).items():
        os.environ[k] = v


def dll_bits(path):
    """Return 32 or 64 by reading the DLL's PE header (None if unknown)."""
    try:
        with open(path, "rb") as f:
            f.seek(0x3C)
            pe = struct.unpack("<I", f.read(4))[0]
            f.seek(pe + 4)
            machine = struct.unpack("<H", f.read(2))[0]
        return {0x14C: 32, 0x8664: 64, 0xAA64: 64}.get(machine)
    except OSError:
        return None


def j2534_probe(dev, dll=None):
    """Open the cable without needing a car: return firmware/DLL/API versions and pin-16 voltage."""
    if dll is None:
        bits, py_bits = dll_bits(dev["dll"]), struct.calcsize("P") * 8
        if bits and bits != py_bits:
            raise J2534Error("%d-bit driver needs %d-bit Python (this one is %d-bit)" % (bits, bits, py_bits))
        dll = ctypes.WinDLL(dev["dll"])
    _apply_env(dev)
    did = u32()
    rc = dll.PassThruOpen(None, ctypes.byref(did))
    if rc:
        buf = ctypes.create_string_buffer(256)
        try:
            dll.PassThruGetLastError(buf)
        except Exception:
            pass
        raise J2534Error("PassThruOpen failed (0x%02X) %s - is the cable plugged in?"
                         % (rc, buf.value.decode(errors="ignore")))
    info = {"name": dev["name"], "dll": dev["dll"]}
    try:
        fw, dv, api = (ctypes.create_string_buffer(80) for _ in range(3))
        if dll.PassThruReadVersion(did, fw, dv, api) == 0:
            info.update(firmware=fw.value.decode(errors="ignore"), dll_version=dv.value.decode(errors="ignore"),
                        api_version=api.value.decode(errors="ignore"))
        mv = u32()
        if "env" not in dev and dll.PassThruIoctl(did, READ_VBATT, None, ctypes.byref(mv)) == 0:
            info["voltage"] = mv.value / 1000
    finally:
        dll.PassThruClose(did)
    return info


def read_vin(t):
    rs = [r for r in t.request(b"\x09\x02", 1.5) if len(r) > 3 and r[0] == 0x49 and r[1] == 0x02]
    if not rs:
        return None
    if t.is_can:
        raw = rs[0][3:]
    else:  # K-line: 5 frames, each 49 02 <seq> + 4 bytes
        raw = b"".join(r[3:7] for r in sorted(rs, key=lambda r: r[2]))
    return raw.replace(b"\x00", b"").decode("ascii", errors="replace")[-17:] or None


class J2534Transport(Transport):
    def __init__(self, dev, protocol="auto", dll=None):
        self.dev = dev
        if dll is None:
            bits = dll_bits(dev["dll"])
            py_bits = struct.calcsize("P") * 8
            if bits and bits != py_bits:
                raise J2534Error(
                    "%s is a %d-bit driver but this program is %d-bit.\n"
                    "Use the Windows installer (32-bit build, works with most J2534 drivers) or run from "
                    "source with %d-bit Python." % (dev["dll"], bits, py_bits, bits))
            dll = ctypes.WinDLL(dev["dll"])
        self.dll = dll
        _apply_env(dev)
        self.dev_id = u32()
        self.ch = None
        self._check(self.dll.PassThruOpen(None, ctypes.byref(self.dev_id)), "PassThruOpen")

        order = list(PROTOCOLS[1:]) if protocol == "auto" else [protocol]
        last_file = os.path.join(data_dir(), "last_protocol.txt")
        if protocol == "auto":
            try:
                last = open(last_file).read().strip()
                if last in order:
                    order = [last] + [p for p in order if p != last]
            except OSError:
                pass
        errors = []
        for p in order:
            try:
                getattr(self, "_connect_" + p)()
                if self._query(b"\x01\x00", 1.5):
                    self.proto_key = p
                    self.clear_rx = False  # replies are matched by PID, so no per-request buffer clear
                    if self.proto in (ISO9141, ISO14230):
                        # Shorter inter-message gaps (tested OK on a 2013 Aygo); reverted if the ECU stops answering
                        self._set_config([(P3_MIN, 20), (P4_MIN, 0)])
                        self.fast_timing = True
                    try:
                        with open(last_file, "w") as f:
                            f.write(p)
                    except OSError:
                        pass
                    return
                errors.append("%s: no answer" % p)
            except Exception as e:  # incl. driver crashes (OSError): always release the cable
                errors.append("%s: %s" % (p, e))
            self._disconnect()
        self.dll.PassThruClose(self.dev_id)
        raise J2534Error("Car did not answer on any protocol (ignition ON?).\n  " + "\n  ".join(errors))

    # -- helpers --
    def _check(self, rc, what):
        if rc:
            buf = ctypes.create_string_buffer(256)
            try:
                self.dll.PassThruGetLastError(buf)
            except Exception:
                pass
            raise J2534Error("%s failed (0x%02X) %s" % (what, rc, buf.value.decode(errors="ignore")))

    def _msg(self, proto, data, flags=0):
        m = PASSTHRU_MSG()
        m.ProtocolID, m.TxFlags, m.DataSize = proto, flags, len(data)
        for i, b in enumerate(data):
            m.Data[i] = b
        return m

    def _connect(self, proto, baud, flags=0):
        self.proto = proto
        ch = u32()
        self._check(self.dll.PassThruConnect(self.dev_id, proto, flags, baud, ctypes.byref(ch)), "PassThruConnect")
        self.ch = ch

    def _set_config(self, pairs):
        for p, v in pairs:  # one parameter per call: some drivers mishandle lists
            arr = (SCONFIG * 1)(SCONFIG(p, v))
            lst = SCONFIG_LIST(1, arr)
            self.dll.PassThruIoctl(self.ch, SET_CONFIG, ctypes.byref(lst), None)

    def _pass_all_filter(self):
        mask, patt = self._msg(self.proto, [0]), self._msg(self.proto, [0])
        fid = u32()
        self._check(self.dll.PassThruStartMsgFilter(self.ch, PASS_FILTER, ctypes.byref(mask),
                                                    ctypes.byref(patt), None, ctypes.byref(fid)),
                    "StartMsgFilter")

    def _connect_can_any(self, baud, ext):
        self._connect(ISO15765, baud, CAN_29BIT_ID if ext else 0)
        self.is_can = True
        self.can_flags = ISO15765_FRAME_PAD | (CAN_29BIT_ID if ext else 0)
        if ext:   # 29-bit: tester F1 -> engine ECU 10
            self.can_req, resp = [0x18, 0xDA, 0x10, 0xF1], [0x18, 0xDA, 0xF1, 0x10]
        else:     # 11-bit: 7E0 -> engine ECU, answers on 7E8
            self.can_req, resp = [0, 0, 0x07, 0xE0], [0, 0, 0x07, 0xE8]
        self.description = "J2534 %s - CAN %s-bit %dk" % (self.dev["name"], "29" if ext else "11", baud // 1000)
        f = self.can_flags
        mask = self._msg(ISO15765, [0xFF, 0xFF, 0xFF, 0xFF], f)
        patt, fc = self._msg(ISO15765, resp, f), self._msg(ISO15765, self.can_req, f)
        fid = u32()
        self._check(self.dll.PassThruStartMsgFilter(self.ch, FLOW_CONTROL_FILTER, ctypes.byref(mask),
                                                    ctypes.byref(patt), ctypes.byref(fc), ctypes.byref(fid)),
                    "StartMsgFilter")

    def _connect_can(self):
        self._connect_can_any(500000, False)

    def _connect_can29(self):
        self._connect_can_any(500000, True)

    def _connect_can250(self):
        self._connect_can_any(250000, False)

    def _connect_can29_250(self):
        self._connect_can_any(250000, True)

    def _connect_j1850(self, proto, baud, label):
        self._connect(proto, baud)
        self.is_can = False
        self.description = "J2534 %s - %s" % (self.dev["name"], label)
        self._pass_all_filter()

    def _connect_j1850vpw(self):
        self._connect_j1850(J1850VPW, 10400, "J1850 VPW")

    def _connect_j1850pwm(self):
        self._connect_j1850(J1850PWM, 41600, "J1850 PWM")

    def _connect_kwp(self):
        self._connect(ISO14230, 10400)
        self.is_can = False
        self.description = "J2534 %s - ISO 14230 KWP2000 (K-line)" % self.dev["name"]
        self._set_config([(DATA_RATE, 10400), (LOOPBACK, 0)])
        self._pass_all_filter()
        req = self._msg(ISO14230, [0xC1, 0x33, 0xF1, 0x81])  # StartCommunication
        resp = PASSTHRU_MSG()
        self._check(self.dll.PassThruIoctl(self.ch, FAST_INIT, ctypes.byref(req), ctypes.byref(resp)),
                    "Fast init")

    def _connect_iso9141(self):
        self._connect(ISO9141, 10400)
        self.is_can = False
        self.description = "J2534 %s - ISO 9141-2 (K-line)" % self.dev["name"]
        self._set_config([(DATA_RATE, 10400), (LOOPBACK, 0)])
        self._pass_all_filter()
        addr = (ctypes.c_uint8 * 1)(0x33)
        kb = (ctypes.c_uint8 * 2)()
        inp = SBYTE_ARRAY(1, ctypes.cast(addr, ctypes.POINTER(ctypes.c_uint8)))
        out = SBYTE_ARRAY(2, ctypes.cast(kb, ctypes.POINTER(ctypes.c_uint8)))
        self._check(self.dll.PassThruIoctl(self.ch, FIVE_BAUD_INIT, ctypes.byref(inp), ctypes.byref(out)),
                    "5-baud init")

    def _disconnect(self):
        if self.ch is not None:
            try:
                self.dll.PassThruDisconnect(self.ch)
            except Exception:
                pass
            self.ch = None

    def _frame(self, payload):
        if self.proto == ISO15765:
            return self._msg(ISO15765, self.can_req + list(payload), self.can_flags)
        if self.proto == J1850PWM:
            return self._msg(J1850PWM, [0x61, 0x6A, 0xF1] + list(payload))
        if self.proto == J1850VPW:
            return self._msg(J1850VPW, [0x68, 0x6A, 0xF1] + list(payload))
        if self.proto == ISO14230:
            tgt = getattr(self, "kwp_target", None)
            if tgt is not None:  # physical addressing to one module
                return self._msg(ISO14230, [0x80 | len(payload), tgt, 0xF1] + list(payload))
            return self._msg(ISO14230, [0xC0 | len(payload), 0x33, 0xF1] + list(payload))
        return self._msg(ISO9141, [0x68, 0x6A, 0xF1] + list(payload))

    def _unframe(self, m):
        if m.RxStatus & (TX_MSG_TYPE | TX_INDICATION):
            return None
        b = bytes(m.Data[:m.DataSize])
        if self.proto == ISO15765:
            return b[4:] if len(b) > 4 else None
        if len(b) < 4:
            return None
        if self.proto == ISO14230:
            fmt, i = b[0], (3 if b[0] & 0xC0 else 1)
            ln = fmt & 0x3F
            if ln == 0:
                ln, i = b[i], i + 1
            return b[i:i + ln]
        data = b[3:]
        if data[:1] in (b"\x43", b"\x47"):
            data = data[:7]  # ISO9141 DTC frames are fixed size; drop checksum if present
        return data

    clear_rx = True
    fast_timing = False
    _misses = 0

    last_io = 0.0
    _fails = 0

    @property
    def kline(self):
        return getattr(self, "proto", None) in (ISO9141, ISO14230)

    def _query(self, payload, timeout):
        out = self._query1(payload, timeout)
        self.last_io = time.time()
        if payload[0] == 0x01 and self.fast_timing:
            self._misses = 0 if out else self._misses + 1
            if self._misses >= 3:  # ECU stopped answering: go back to ISO standard timing
                self._set_config([(P3_MIN, 110), (P4_MIN, 10)])
                self.fast_timing = False
                self.description += " (standard timing)"
        if payload[0] == 0x01:
            self._fails = 0 if out else self._fails + 1
            if self._fails >= 4 and self.kline and getattr(self, "proto_key", None):
                self._fails = 0
                self.reinit()
                out = self._query1(payload, timeout)
        return out

    def reinit(self):
        """K-line ECUs drop the session after ~5 s of silence (or ignition off/on): redo the slow init."""
        self._disconnect()
        getattr(self, "_connect_" + self.proto_key)()
        self.clear_rx = False
        self.last_io = time.time()
        self.reinits = getattr(self, "reinits", 0) + 1

    def keepalive(self):
        """Call regularly while idle: keeps K-line sessions open (they time out after ~5 s)."""
        if self.kline and time.time() - self.last_io > 2.0:
            self._query(b"\x01\x00", 0.6)

    def _query1(self, payload, timeout):
        if self.clear_rx or payload[0] != 0x01:
            self.dll.PassThruIoctl(self.ch, CLEAR_RX_BUFFER, None, None)
        m, n = self._frame(payload), u32(1)
        self._check(self.dll.PassThruWriteMsgs(self.ch, ctypes.byref(m), ctypes.byref(n), 1000), "WriteMsgs")
        want, out = payload[0] | 0x40, []
        deadline = time.time() + timeout
        while time.time() < deadline:
            r, n = PASSTHRU_MSG(), u32(1)
            rc = self.dll.PassThruReadMsgs(self.ch, ctypes.byref(r), ctypes.byref(n), 50)
            if rc not in (0, ERR_TIMEOUT, ERR_BUFFER_EMPTY):
                self._check(rc, "ReadMsgs")
            if n.value == 0:
                continue
            d = self._unframe(r)
            if not d:
                continue
            if d[0] == 0x7F and len(d) >= 3 and d[1] == payload[0]:
                if d[2] == 0x78:  # response pending
                    deadline = time.time() + timeout
                    continue
                out.append(d)
                break
            if d[0] == want:
                out.append(d)
                if payload[0] == 0x01 and len(d) >= 2 and d[1] == payload[1]:
                    break  # live data: one ECU (ECM) answers with one frame
                deadline = min(deadline, time.time() + 0.15)  # codes/VIN may span several frames
        return out

    def battery_voltage(self):
        if "env" in self.dev:
            return None  # Mini-VCI reports a fixed 12.0 V regardless of the real battery voltage
        mv = u32()
        try:
            if self.dll.PassThruIoctl(self.dev_id, READ_VBATT, None, ctypes.byref(mv)) == 0:
                return mv.value / 1000
        except Exception:
            pass
        return None

    def close(self):
        self._disconnect()
        try:
            self.dll.PassThruClose(self.dev_id)
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# ELM327
# --------------------------------------------------------------------------- #
def parse_elm(text):
    out, multi, total = [], {}, None
    for line in text.replace("\r", "\n").split("\n"):
        l = line.strip().upper()
        if (not l or l.startswith("SEARCHING") or l in ("OK", "?", ">", "NO DATA")
                or "ERROR" in l or "STOPPED" in l or "UNABLE" in l or "BUS INIT" in l):
            continue
        l = l.replace(" ", "").rstrip(">")
        m = re.fullmatch(r"([0-9A-F]):([0-9A-F]+)", l)
        if m:
            multi[int(m.group(1), 16)] = m.group(2)
        elif re.fullmatch(r"[0-9A-F]{3}", l):
            total = int(l, 16)
        elif re.fullmatch(r"(?:[0-9A-F]{2})+", l):
            out.append(bytes.fromhex(l))
    if multi:
        data = bytes.fromhex("".join(multi[k] for k in sorted(multi)))
        out.append(data[:total] if total else data)
    return out


class _SocketPort:
    """Minimal serial-like wrapper for Wi-Fi ELM327 adapters (usually 192.168.0.10:35000)."""
    def __init__(self, host, port):
        self.s = socket.create_connection((host, port), 5)
        self.s.settimeout(0.1)

    def write(self, b):
        self.s.sendall(b)

    def read(self, n):
        try:
            return self.s.recv(n)
        except socket.timeout:
            return b""

    def reset_input_buffer(self):
        self.s.settimeout(0)
        try:
            while self.s.recv(4096):
                pass
        except (BlockingIOError, OSError):
            pass
        self.s.settimeout(0.1)

    def close(self):
        self.s.close()


class ELM327Transport(Transport):
    def __init__(self, port, baud=None, protocol="auto", ser=None):
        if ser is None and port.lower().startswith("tcp://"):
            host, _, prt = port[6:].partition(":")
            try:
                ser = _SocketPort(host, int(prt or 35000))
            except OSError as e:
                raise RuntimeError("Cannot reach Wi-Fi adapter %s: %s (join its Wi-Fi network first)" % (port, e))
        if ser is None:
            import serial
            for b in ([baud] if baud else [38400, 9600, 115200, 57600, 230400, 500000]):
                try:
                    s = serial.Serial(port, b, timeout=0.1)
                except Exception as e:
                    raise RuntimeError("Cannot open %s: %s" % (port, e))
                self.ser = s
                if "ELM" in self._cmd("ATZ", 2.0).upper():
                    break
                s.close()
            else:
                raise RuntimeError("No ELM327 answering on %s" % port)
        else:
            self.ser = ser
            self._cmd("ATZ", 2.0)
        for c in ("ATE0", "ATL0", "ATS0", "ATH0", "ATAT1"):
            self._cmd(c)
        sp = {"auto": "ATSP0", "can": "ATSP6", "can29": "ATSP7", "can250": "ATSP8", "can29_250": "ATSP9",
              "kwp": "ATSP5", "iso9141": "ATSP3", "j1850pwm": "ATSP1", "j1850vpw": "ATSP2"}[protocol]
        self._cmd(sp)
        if not self._query(b"\x01\x00", 12.0):  # first query triggers protocol search
            raise RuntimeError("ELM327 found but the car did not answer (ignition ON?)")
        dpn = self._cmd("ATDPN").strip().lstrip("A").strip(">").strip()
        self.is_can = dpn[:1] in tuple("6789ABC")
        name = {"3": "ISO 9141-2", "4": "KWP2000 5-baud", "5": "KWP2000 fast", "6": "CAN 11bit 500k",
                "7": "CAN 29bit 500k", "8": "CAN 11bit 250k", "9": "CAN 29bit 250k"}.get(dpn[:1], dpn)
        self.description = "ELM327 on %s - %s" % (port, name)
        # On CAN, talk to the engine ECU only (otherwise gearbox/hybrid ECUs answer too)
        if dpn[:1] in ("6", "8"):
            self._cmd("ATSH7E0")
        elif dpn[:1] in ("7", "9"):
            self._cmd("ATCP18")
            self._cmd("ATSHDA10F1")

    def _cmd(self, cmd, timeout=2.0):
        self.ser.reset_input_buffer()
        self.ser.write((cmd + "\r").encode())
        buf, deadline = b"", time.time() + timeout
        while time.time() < deadline:
            chunk = self.ser.read(256)
            if chunk:
                buf += chunk
                if b">" in buf:
                    break
        return buf.decode(errors="ignore")

    def _query(self, payload, timeout):
        return parse_elm(self._cmd(payload.hex().upper(), max(timeout, 2.0)))

    def battery_voltage_raw(self):
        return self.battery_voltage()

    def battery_voltage(self):
        m = re.search(r"(\d+\.\d+)", self._cmd("ATRV"))
        return float(m.group(1)) if m else None

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass


def find_elm_ports():
    try:
        from serial.tools import list_ports
        return [p.device for p in list_ports.comports()]
    except ImportError:
        return []


# --------------------------------------------------------------------------- #
# High-level operations
# --------------------------------------------------------------------------- #
def pick(responses, pid):
    for r in responses:
        if len(r) >= 2 and r[0] == 0x41 and r[1] == pid:
            return r[2:]
    return None


def supported_pids(t):
    sup, base = set(), 0x00
    while base <= 0xA0:
        bits = 0
        for r in t.request(bytes([0x01, base])):
            if len(r) >= 6 and r[0] == 0x41 and r[1] == base:
                bits |= int.from_bytes(r[2:6], "big")
        if not bits:
            break
        for i in range(32):
            if bits & (1 << (31 - i)):
                sup.add(base + i + 1)
        if (base + 0x20) not in sup:
            break
        base += 0x20
    return sup


def read_all(t, pids):
    rows = []
    for p in pids:
        n, fn = PIDS[p]
        d = pick(t.request(bytes([0x01, p]), 0.6), p)
        if d is not None and len(d) >= n:
            rows += fn(d[:n])
    return rows


def open_transport(a):
    if a.elm:
        return ELM327Transport(a.elm, a.baud, a.protocol)
    devs = list_j2534_devices()
    if a.j2534:
        devs = [d for d in devs if a.j2534.lower() in d["name"].lower()]
        if not devs:
            raise RuntimeError("No J2534 device matching '%s' (run: obdread.py list)" % a.j2534)
    errs = []
    for d in devs:
        try:
            return J2534Transport(d, a.protocol)
        except J2534Error as e:
            errs.append("%s: %s" % (d["name"], e))
    if not a.j2534:
        for port in find_elm_ports():
            try:
                return ELM327Transport(port, a.baud, a.protocol)
            except Exception as e:
                errs.append("%s: %s" % (port, e))
    raise RuntimeError("No working adapter found.\n" + ("\n".join(errs) or
                       "No J2534 driver registered and no COM ports (is the cable plugged in / driver installed?)"))


def cmd_list(_a):
    devs = list_j2534_devices()
    print("Serial ports:")
    for port, desc, vp in list_serial_ports():
        print("  %-6s %-40s %s" % (port, desc, vp))
    print("Bundled open Mini-VCI driver:", bundled_mvci_dll() or "not found")
    print("J2534 pass-thru drivers:")
    for d in devs:
        print("  %-35s %s-bit  %s\n      %s" % (d["name"], dll_bits(d["dll"]) or "?",
                                               ",".join(d["protocols"]), d["dll"]))
    if not devs:
        print("  (none)")
    print("COM ports (possible ELM327):", ", ".join(find_elm_ports()) or "(none / pyserial not installed)")
    print("This Python is %d-bit." % (struct.calcsize("P") * 8))


def cmd_probe(a):
    devs = list_j2534_devices() + mvci_devices()
    if a.j2534:
        devs = [d for d in devs if a.j2534.lower() in d["name"].lower()]
    if not devs:
        raise RuntimeError("No J2534 driver found in the registry")
    for d in devs:
        try:
            print("PROBE", j2534_probe(d))
        except Exception as e:
            print("PROBE FAILED", d["name"], "-", e)


def cmd_dtc(a):
    t = open_transport(a)
    try:
        print("Connected:", t.description)
        stored = parse_dtcs(t.request(b"\x03", 2.0), 0x43, t.is_can)
        pending = parse_dtcs(t.request(b"\x07", 2.0), 0x47, t.is_can)
        mil = pick(t.request(b"\x01\x01"), 0x01)
        if mil:
            print("MIL (check engine light):", "ON" if mil[0] & 0x80 else "OFF")
        print("Stored codes :", ", ".join(stored) or "none")
        print("Pending codes:", ", ".join(pending) or "none")
    finally:
        t.close()


def cmd_live(a):
    if os.name == "nt":
        os.system("")  # enable ANSI escape codes in the Windows console
    t = open_transport(a)
    writer, fh = None, None
    try:
        sup = supported_pids(t)
        if a.pids:
            pids = [int(x, 16) for x in a.pids.split(",")]
        else:
            pids = [p for p in sorted(PIDS) if p in sup]
        if not pids:
            raise RuntimeError("ECU reports no supported PIDs")
        loops, t0 = 0, time.time()
        while True:
            start = time.time()
            rows = read_all(t, pids)
            vb = t.battery_voltage() if loops % 5 == 0 else vb if loops else None
            loops += 1
            dt = time.time() - start
            lines = ["\x1b[H\x1b[2J" + t.description,
                     "Battery: %s   refresh: %.2fs   %s   (Ctrl+C to quit)" % (
                         "%.2f V" % vb if vb else "n/a", dt, datetime.now().strftime("%H:%M:%S")),
                     "-" * 52]
            lines += ["%-26s %12s  %s" % (n, v, u) for n, v, u in rows]
            print("\n".join(lines), flush=True)
            if a.log:
                rec = {"time": datetime.now().isoformat(timespec="milliseconds"),
                       "t_s": round(time.time() - t0, 3), "battery_V": vb}
                rec.update({"%s [%s]" % (n, u) if u else n: v for n, v, u in rows})
                if writer is None:
                    fh = open(a.log, "w", newline="", encoding="utf-8")
                    writer = csv.DictWriter(fh, fieldnames=list(rec), extrasaction="ignore")
                    writer.writeheader()
                writer.writerow(rec)
                fh.flush()
            if a.interval > dt:
                time.sleep(a.interval - dt)
    except KeyboardInterrupt:
        pass
    finally:
        t.close()
        if fh:
            fh.close()
            print("Saved", a.log)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only OBD-II reader (J2534 or ELM327)")
    ap.add_argument("command", choices=["list", "live", "dtc", "probe"])
    ap.add_argument("--j2534", metavar="NAME", help="use J2534 driver whose name contains NAME")
    ap.add_argument("--elm", metavar="PORT", help="use ELM327 on this COM port, e.g. COM3")
    ap.add_argument("--baud", type=int, help="ELM327 baud rate (default: auto)")
    ap.add_argument("--protocol", default="auto", choices=["auto", "can", "kwp", "iso9141"])
    ap.add_argument("--pids", help="comma-separated hex PIDs to poll, e.g. 0C,0D,05")
    ap.add_argument("--log", metavar="FILE.csv", help="write live data to CSV")
    ap.add_argument("--interval", type=float, default=0.0, help="min seconds between refreshes")
    a = ap.parse_args(argv)
    try:
        {"list": cmd_list, "live": cmd_live, "dtc": cmd_dtc, "probe": cmd_probe}[a.command](a)
    except (RuntimeError, J2534Error) as e:
        print("ERROR:", e, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
