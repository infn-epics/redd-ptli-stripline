"""ET-7267 (Modbus TCP) and Siglent SDS6054L (SCPI) drivers against fake instruments over real TCP,
with the protocol of bpm_gui.py."""
import math
import socket
import struct
import threading
import time

import pytest

from stripline_ioc.build import build
from stripline_ioc.instruments import ModbusMux, SiglentScope
from stripline_ioc.position import Calibration, channels_for
from stripline_ioc.sequencer import ControlDriver, StriplineDriver


def serve(handler, binary=False):
    """TCP server on 127.0.0.1; handler(bytes) -> (reply bytes or None, rest of the buffer)."""
    lst = socket.socket()
    lst.bind(("127.0.0.1", 0))
    lst.listen()
    lst.settimeout(0.1)
    stop = threading.Event()

    def run():
        while not stop.is_set():
            try:
                conn, _ = lst.accept()
            except socket.timeout:
                continue
            with conn:
                conn.settimeout(0.1)
                data = b""
                while not stop.is_set():
                    try:
                        chunk = conn.recv(512)
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    if not chunk:
                        break
                    data += chunk
                    while True:
                        reply, data = handler(data)
                        if reply is None:
                            break
                        if reply:
                            conn.sendall(reply)
    threading.Thread(target=run, daemon=True).start()
    return lst.getsockname()[1], stop


class FakeET7267:
    """Coils CH0..CH7; FC15 and FC01 as the ET-7267."""
    def __init__(self):
        self.coils = [0] * 8
        self.history = []            # closed relays after every FC15
        self.fail_coil = None        # a relay that does not close
        self.port, self.stop = serve(self.handle)

    def closed(self):
        return tuple(i for i, c in enumerate(self.coils) if c)

    def handle(self, data):
        if len(data) < 7:
            return None, data
        tid, proto, length, unit = struct.unpack(">HHHB", data[:7])
        if len(data) < 6 + length:
            return None, data
        pdu, rest = data[7:6 + length], data[6 + length:]
        fc = pdu[0]
        if fc == 15:
            start, count, nbytes = struct.unpack(">HHB", pdu[1:6])
            mask = int.from_bytes(pdu[6:6 + nbytes], "little")
            for i in range(count):
                self.coils[start + i] = (mask >> i) & 1
            if self.fail_coil is not None:
                self.coils[self.fail_coil] = 0
            self.history.append(self.closed())
            out = struct.pack(">BHH", 15, start, count)
        elif fc == 1:
            start, count = struct.unpack(">HH", pdu[1:5])
            mask = sum(self.coils[start + i] << i for i in range(count))
            nbytes = (count + 7) // 8
            out = struct.pack(">BB", 1, nbytes) + mask.to_bytes(nbytes, "little")
        else:
            out = struct.pack(">BB", fc | 0x80, 1)
        return struct.pack(">HHHB", tid, 0, len(out) + 1, unit) + out, rest


class FakeSiglent:
    """Measurements P1..P12; the peak on C1..C4 follows the stripline selected on the mux."""
    def __init__(self, mux, beam, slots=None):
        self.mux, self.beam = mux, beam      # beam: closed relays -> channel values C1..C4
        self.items = {n: ("OFF", "", "") for n in range(1, 13)}
        for ch, n in (slots or {1: 1, 2: 2, 3: 3, 4: 4}).items():
            self.items[n] = ("ON", "PKPK", f"C{ch}")
        self.trigger = "Auto"
        self.mute_slots = False              # does not answer the slot queries
        self.queries = []
        self.port, self.stop = serve(self.handle)

    def handle(self, data):
        if b"\n" not in data:
            return None, data
        line, rest = data.split(b"\n", 1)
        q = line.decode().strip()
        self.queries.append(q)
        if q == ":TRIGger:STATus?":
            return (self.trigger + "\n").encode(), rest
        m = q.split(":MEASure:ADVanced:P")
        if len(m) == 2:
            n, _, what = m[1].partition(":")
            n = int(n.rstrip("?"))
            state, kind, source = self.items[n]
            if what == "":
                return (b"" if self.mute_slots else (state + "\n").encode()), rest
            if what == "TYPE?":
                return (kind + "\n").encode(), rest
            if what == "SOURce1?":
                return (source + "\n").encode(), rest
            if what == "VALue?":
                values = self.beam.get(self.mux.closed())
                if values is None or state != "ON":
                    return b"****\n", rest
                return ("%.6EV\n" % values[int(source[1]) - 1]).encode(), rest
        return b"", rest


@pytest.fixture
def lab():
    cal = Calibration()
    beam = {(0, 1): channels_for(1.2, -0.4, 0.8, cal), (0, 2): channels_for(-0.7, 2.1, 0.6, cal),
            (3,): channels_for(0.0, 0.0, 0.5, cal)}            # BPSTR001 (4,): no signal
    mux = FakeET7267()
    scope = FakeSiglent(mux, beam)
    yield mux, scope, beam
    mux.stop.set()
    scope.stop.set()


def live(mux, scope, **scope_extra):
    common = {"simulate": False, "settle_time": 0.0,
              "mux": {"type": "modbus", "server": "127.0.0.1", "port": mux.port, "break_time": 0.0, "timeout": 1},
              "scope": {"type": "siglent", "server": "127.0.0.1", "port": scope.port, "timeout": 0.5, **scope_extra}}
    devices = [dict(name="TRJ", control=True), dict(name="BPSTT002", relays="0,1"), dict(name="BPSTT001", relays="0,2"),
               dict(name="BPSTR002", relays="3"), dict(name="BPSTR001", relays="4")]
    seq, _, _ = build(common, devices)
    return seq


def test_cycle_like_bpm_gui(lab):
    mux, scope, beam = lab
    seq = live(mux, scope)
    seq.mode = 2
    seq.cycle()
    # every select opens all relays first; at the end all relays open
    assert mux.history == [(), (0, 1), (), (0, 2), (), (3,), (), (4,), ()]
    assert mux.closed() == () and seq.mode == 0
    for name, route in (("BPSTT002", (0, 1)), ("BPSTT001", (0, 2)), ("BPSTR002", (3,))):
        r = StriplineDriver(seq, name).read(["X", "Y", "SUM", "Valid", "Relays"])
        c1, c2, c3, c4 = beam[route]
        assert r["Valid"] == 1 and r["Relays"] == ",".join(map(str, route))
        assert r["X"] == pytest.approx(18.25 * (c1 - c4) / (c1 + c4), abs=1e-4)      # bpm_gui.py formula
        assert r["Y"] == pytest.approx(18.25 * (c3 - c2) / (c3 + c2), abs=1e-4)
    assert StriplineDriver(seq, "BPSTT002").read(["X"])["X"] == pytest.approx(1.2, abs=1e-4)
    bad = StriplineDriver(seq, "BPSTR001").read(["Valid", "Reason"])
    assert bad == {"Valid": 0, "Reason": "no reading on ABCD"}                       # '****' from the scope
    assert ControlDriver(seq).read(["State", "Manual"]) == {"State": 0, "Manual": "OFF"}
    assert ":MEASure:ADVanced:P1:TYPE?" in scope.queries


def test_slots_found_anywhere_pkpk_preferred(lab):
    mux, scope, beam = lab
    scope.items = {n: ("OFF", "", "") for n in range(1, 13)}
    for ch in (1, 2, 3, 4):
        scope.items[ch] = ("ON", "MAX", f"C{ch}")                 # MAX on P1..P4
        scope.items[4 + 2 * ch] = ("ON", "PKPK", f"C{5 - ch}")    # PKPK on P6, P8, P10, P12 (reversed)
    s = SiglentScope({"server": "127.0.0.1", "port": scope.port, "timeout": 0.5})
    assert s.find_slots() == ("PKPK", {4: 6, 3: 8, 2: 10, 1: 12})
    scope.items[12] = ("ON", "MEAN", "C1")                        # PKPK incomplete: MAX is used
    assert s.find_slots() == ("MAX", {1: 1, 2: 2, 3: 3, 4: 4})
    scope.items[1] = ("OFF", "", "")
    with pytest.raises(ValueError, match="no peak measurement"):
        s.find_slots()
    s.close()


def test_mute_scope_falls_back_to_p1_p4(lab):
    mux, scope, beam = lab
    scope.mute_slots = True
    s = SiglentScope({"server": "127.0.0.1", "port": scope.port, "timeout": 0.3})
    s.acquire()
    assert s.slots == {1: 1, 2: 2, 3: 3, 4: 4} and "not checked" in s.kind


def test_stop_trigger_and_averaging(lab):
    mux, scope, beam = lab
    seq = live(mux, scope, reads=3, read_interval=0.01)
    scope.trigger = "Stop"
    seq.mode = 2
    seq.cycle()
    r = StriplineDriver(seq, "BPSTT002").read(["Valid", "Reason"])
    assert r["Valid"] == 0 and r["Reason"].startswith("scope in STOP")
    assert mux.closed() == ()
    scope.trigger = "Auto"
    n0 = sum(1 for q in scope.queries if q.endswith("VALue?"))
    seq.mode = 2
    seq.cycle()
    assert sum(1 for q in scope.queries if q.endswith("VALue?")) - n0 == 4 * 4 * 3
    assert StriplineDriver(seq, "BPSTT001").read(["Valid"])["Valid"] == 1


def test_relay_readback_mismatch_invalidates_only_that_stripline(lab):
    mux, scope, beam = lab
    seq = live(mux, scope)
    mux.fail_coil = 3                         # BPSTR002 cannot be selected
    seq.mode = 2
    seq.cycle()
    r = StriplineDriver(seq, "BPSTR002").read(["Valid", "Reason"])
    assert r["Valid"] == 0 and r["Reason"].startswith("mux: relays closed ()")
    assert StriplineDriver(seq, "BPSTT001").read(["Valid"])["Valid"] == 1
    assert ControlDriver(seq).read(["State"])["State"] == 2


def test_manual_selection(lab):
    mux, scope, beam = lab
    seq = live(mux, scope)
    ctl = ControlDriver(seq)
    ctl.write("Manual", "BPSTT001")
    assert mux.closed() == (0, 2) and ctl.read(["Manual"]) == {"Manual": "BPSTT001"}
    ctl.write("Manual", "OFF")
    assert mux.closed() == () and mux.history[-3:] == [(), (0, 2), ()]
    with pytest.raises(ValueError, match="unknown stripline"):
        ctl.write("Manual", "BPSTM001")
    seq.mode = 1
    with pytest.raises(PermissionError, match="stop the acquisition"):
        ctl.write("Manual", "BPSTT002")


def test_configuration_checks():
    with pytest.raises(ValueError, match="relays missing"):
        build({"simulate": False, "mux": {"type": "modbus", "server": "x"}, "scope": {"type": "siglent", "server": "y"}},
              [dict(name="S", position=1)])
    with pytest.raises(ValueError, match="outside CH0..CH4"):
        build({"simulate": False, "mux": {"type": "modbus", "server": "x"}, "scope": {"type": "siglent", "server": "y"}},
              [dict(name="S", relays="5")])
    with pytest.raises(ValueError, match="mux.type"):
        build({"simulate": False, "mux": {"type": "usb"}, "scope": {}}, [dict(name="S", relays="1")])
    with pytest.raises(ValueError, match="own mux position"):
        build({"simulate": True}, [dict(name="A", relays="1,0"), dict(name="B", relays="0,1")])
    seq, _, _ = build({"simulate": True}, [dict(name="A", relays="0,1"), dict(name="B", relays="3")])
    seq.mode = 2
    seq.cycle()
    assert seq.mux.selections == [(0, 1), (3,)] and seq.mux.position is None
    assert all(s.result.valid for s in seq.striplines)
