"""Core tests with a simulated J2534 driver and simulated ECUs. Run: python -m unittest discover tests"""
import ctypes
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import obdread as o  # noqa: E402

VALS = {0x01: [0, 0x07, 0x61, 0], 0x03: [2, 0], 0x04: [45], 0x05: [130], 0x06: [128], 0x07: [125], 0x0B: [28],
        0x0C: [0x0C, 0xF8], 0x0D: [0], 0x0E: [146], 0x0F: [80], 0x11: [23], 0x14: [19, 125], 0x15: [117, 255]}


def bitmap(base):
    bits = 0
    for p in VALS:
        if base < p <= base + 32:
            bits |= 1 << (32 - (p - base))
    return list(bits.to_bytes(4, "big"))


def ecu(req):
    if req[0] == 1:
        p = req[1]
        if p in (0, 0x20, 0x40):
            return [0x41, p] + bitmap(p)
        return [0x41, p] + VALS[p] if p in VALS else None
    if req[0] == 3:
        return [0x43, 0x01, 0x04, 0x20]  # one code, CAN style (count byte)
    if req[0] == 9 and req[1] == 2:
        return [0x49, 2, 1] + list(b"VF1AB000123456789")
    return None


class FakeDLL:
    """Answers like a J2534 driver connected to one engine ECU on `proto_ok`."""
    def __init__(self, proto_ok):
        self.ok, self.q, self.proto, self.flags = proto_ok, [], None, 0

    def PassThruOpen(self, n, i): i._obj.value = 1; return 0
    def PassThruClose(self, i): return 0
    def PassThruConnect(self, d, p, f, b, ch): self.proto, self.flags = p, f; ch._obj.value = 7; return 0
    def PassThruDisconnect(self, c): return 0
    def PassThruGetLastError(self, b): return 0
    def PassThruStartMsgFilter(self, *a): return 0
    def PassThruReadVersion(self, d, fw, dv, api): fw.value, dv.value, api.value = b"1.0", b"1.0", b"04.04"; return 0

    def PassThruIoctl(self, c, i, inp, out=None):
        if i in (o.FAST_INIT, o.FIVE_BAUD_INIT) and self.proto != self.ok:
            return 0x09
        if i == o.READ_VBATT:
            out._obj.value = 12480
        return 0

    def PassThruWriteMsgs(self, c, m, n, t):
        m = m._obj
        b = list(m.Data[:m.DataSize])
        if self.proto != self.ok:
            return 0
        if self.proto == o.ISO15765:
            ext = bool(self.flags & o.CAN_29BIT_ID)
            assert b[:4] == ([0x18, 0xDA, 0x10, 0xF1] if ext else [0, 0, 7, 0xE0])
            r = ecu(b[4:])
            if r:
                self.q.append(([0x18, 0xDA, 0xF1, 0x10] if ext else [0, 0, 7, 0xE8]) + r)
        elif self.proto == o.ISO14230:
            assert b[0] == 0xC0 | len(b[3:])
            r = ecu(b[3:])
            if r:
                self.q.append([0x80 | len(r), 0xF1, 0x10] + r + [0xAA])
        else:
            r = ecu(b[3:])
            if r:
                self.q.append([0x48, 0x6B, 0x10] + r)
        return 0

    def PassThruReadMsgs(self, c, m, n, t):
        if not self.q:
            n._obj.value = 0
            return 0x10
        d = self.q.pop(0)
        mm = m._obj
        mm.DataSize = len(d)
        for i, x in enumerate(d):
            mm.Data[i] = x
        n._obj.value = 1
        return 0


DEV = {"name": "Fake", "dll": "fake.dll"}


class TestTransports(unittest.TestCase):
    def _connect(self, proto_id, key):
        t = o.J2534Transport(DEV, key, dll=FakeDLL(proto_id))
        sup = o.supported_pids(t)
        rows = dict((n, v) for n, v, _ in o.read_all(t, [p for p in sorted(o.PIDS) if p in sup]))
        return t, rows

    def test_protocols_decode_same_values(self):
        for proto_id, key in ((o.ISO15765, "can"), (o.ISO15765, "can29"), (o.ISO14230, "kwp"),
                              (o.ISO9141, "iso9141")):
            t, rows = self._connect(proto_id, key)
            self.assertEqual(rows["Engine speed"], 830.0, key)
            self.assertEqual(rows["Coolant temp"], 90, key)
            self.assertEqual(rows["MIL"], "OFF", key)
            t.close()

    def test_auto_finds_kline(self):
        t = o.J2534Transport(DEV, "auto", dll=FakeDLL(o.ISO9141))
        self.assertIn("9141", t.description)
        t.close()

    def test_dtc_and_vin_on_can(self):
        t, _ = self._connect(o.ISO15765, "can")
        self.assertEqual(o.parse_dtcs(t.request(b"\x03"), 0x43, True), ["P0420"])
        self.assertEqual(o.read_vin(t), "VF1AB000123456789")
        t.close()

    def test_read_only_guard(self):
        t, _ = self._connect(o.ISO15765, "can")
        for svc in (0x04, 0x14, 0x2E, 0x3B, 0x31, 0x11, 0x27, 0x10, 0x30):
            with self.assertRaises(PermissionError):
                t.request(bytes([svc]))
        t.close()

    def test_probe(self):
        info = o.j2534_probe(DEV, dll=FakeDLL(o.ISO15765))
        self.assertEqual(info["api_version"], "04.04")


class SessionDLL(FakeDLL):
    """K-line ECU that stops answering until the next 5-baud init (like a real ECU after 5 s of silence)."""
    asleep = False
    inits = 0

    def PassThruIoctl(self, c, i, inp, out=None):
        if i == o.FIVE_BAUD_INIT:
            self.asleep = False
            self.inits += 1
        return FakeDLL.PassThruIoctl(self, c, i, inp, out)

    def PassThruWriteMsgs(self, c, m, n, t):
        return 0 if self.asleep else FakeDLL.PassThruWriteMsgs(self, c, m, n, t)


class TestKlineSession(unittest.TestCase):
    def test_recovers_after_session_timeout(self):
        dll = SessionDLL(o.ISO9141)
        t = o.J2534Transport(DEV, "iso9141", dll=dll)
        self.assertEqual(dll.inits, 1)
        dll.asleep = True                      # ECU closed the session
        got = [o.pick(t.request(b"\x01\x0c", 0.2), 0x0C) for _ in range(5)]
        self.assertIsNotNone(got[-1], "should have re-initialised and read rpm again")
        self.assertEqual(dll.inits, 2)
        t.close()

    def test_keepalive_only_when_idle(self):
        dll = SessionDLL(o.ISO9141)
        t = o.J2534Transport(DEV, "iso9141", dll=dll)
        t.last_io = 0                          # long idle -> keepalive sends a request
        t.keepalive()
        self.assertGreater(t.last_io, 0)
        t.close()


class TestDecoders(unittest.TestCase):
    def test_dtc(self):
        self.assertEqual(o.decode_dtc(0x01, 0x33), "P0133")
        self.assertEqual(o.decode_dtc(0x44, 0x20), "C0420")
        self.assertEqual(o.decode_dtc(0x9A, 0x01), "B1A01")
        self.assertEqual(o.parse_dtcs([bytes([0x43, 2, 0x01, 0x33, 0x03, 0x00])], 0x43, True), ["P0133", "P0300"])
        self.assertEqual(o.parse_dtcs([bytes([0x43, 0x01, 0x71, 0, 0, 0, 0])], 0x43, False), ["P0171"])

    def test_readiness(self):
        r = dict(o.decode_readiness(bytes.fromhex("00076100")))
        self.assertEqual(r["Catalyst"], "complete")
        self.assertEqual(r["EGR system"], "n/a")

    def test_pid_table(self):
        self.assertEqual(o.PIDS[0x0C][1](bytes([0x0C, 0xF8])), [("Engine speed", 830.0, "rpm")])
        self.assertEqual(o.PIDS[0x24][1](bytes([0x80, 0, 0x40, 0])), [("O2 S1 lambda", 1.0, ""),
                                                                    ("O2 S1 voltage", 2.0, "V")])
        for pid, (n, fn) in o.PIDS.items():  # every decoder handles all-zero and all-FF input
            fn(bytes(n))
            fn(bytes([255] * n))

    def test_elm_parser(self):
        self.assertEqual(o.parse_elm("SEARCHING...\r410C0CF8\r\r>"), [bytes.fromhex("410C0CF8")])
        multi = o.parse_elm("00A\r0: 43 04 01 33 04 20\r1: 01 00 02 00 00 00 00\r>")
        self.assertEqual(o.parse_dtcs(multi, 0x43, True), ["P0133", "P0420", "P0100", "P0200"])

    def test_mode06_can_parse(self):
        class T(o.Transport):
            is_can = True

            def _query(self, payload, timeout):
                if payload == b"\x06\x00":
                    return [bytes([0x46, 0, 0x80, 0, 0, 0])]           # MID 01 supported
                if payload == b"\x06\x01":
                    return [bytes([0x46, 1, 1, 0x0A, 0x01, 0x90, 0, 0x50, 0x01, 0xF4]) +
                            bytes([1, 2, 0x0A, 0x00, 0x10, 0, 0, 0x00, 0x05])]
                return []
        rows = o.read_mode06(T())
        self.assertEqual([r[5] for r in rows], ["PASS", "FAIL"])


if __name__ == "__main__":
    unittest.main()
