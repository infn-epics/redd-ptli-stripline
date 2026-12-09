import math
import socket
import threading
import time

import pytest

from stripline_ioc.build import build
from stripline_ioc.instruments import LineLink, Mux, Scope, first_number
from stripline_ioc.position import Calibration, channels_for
from stripline_ioc.sequencer import ControlDriver, Sequencer, Stripline, StriplineDriver

ORDER = ["BPSTM001", "BPSTM002", "BPSTM003", "BPSTT004", "BPSTT003", "BPSTT002", "BPSTT001", "BPSTR002",
         "BPSTR001"]


def devices():
    return [dict(name="TRJ", control=True)] + [dict(name=n, position=k, s=float(k)) for k, n in enumerate(ORDER)]


def test_build_simulated_and_single_cycle():
    seq, control, names = build({"simulate": True, "settle_time": 0}, devices())
    assert control == "TRJ" and names == ORDER and seq.simulated
    seq.set_mode("Single")
    seq.cycle()
    assert seq.mode == 0 and seq.cycles == 1 and seq.state == 0 and seq.last_error == ""
    assert seq.mux.selections == list(range(9))                # historical order, one after the other
    r = StriplineDriver(seq, "BPSTT003").read(["X", "Y", "SUM", "Valid", "Updates", "Time", "S", "Enable"])
    assert r["Valid"] == 1 and r["Updates"] == 1 and r["Time"] > 0 and r["S"] == 4.0 and r["Enable"] == 1
    assert r["X"] == pytest.approx(1.5 * math.sin(0.9 * 4 + 0.3), abs=1.0) and r["SUM"] == pytest.approx(2.0, rel=0.05)


def test_disabled_and_errors_go_on():
    seq, _, _ = build({"simulate": True, "settle_time": 0}, devices())
    ControlDriver(seq).write("Mode", 1)
    StriplineDriver(seq, "BPSTM002").write("Enable", 0)
    del seq.scope.beam[3]                                       # BPSTT004: no signal
    seq.cycle()
    assert 1 not in seq.mux.selections
    bad = StriplineDriver(seq, "BPSTT004").read(["Valid", "Reason", "Updates"])
    assert bad == {"Valid": 0, "Reason": "no signal on mux position 3", "Updates": 1}
    assert StriplineDriver(seq, "BPSTR001").read(["Valid"])["Valid"] == 1      # the cycle went on
    c = ControlDriver(seq).read(["State", "LastError", "Enabled", "Cycles", "Mode"])
    assert c == {"State": 2, "LastError": "BPSTT004: no signal on mux position 3", "Enabled": 8, "Cycles": 1,
                 "Mode": 1}
    with pytest.raises(PermissionError):
        StriplineDriver(seq, "BPSTT004").write("X", 1)
    with pytest.raises(ValueError):
        ControlDriver(seq).write("Mode", 7)


def test_stop_interrupts_the_cycle_and_thread_runs():
    seq, _, _ = build({"simulate": True, "settle_time": 0.05}, devices())
    seq.start()
    try:
        seq.set_mode("Continuous")
        end = time.monotonic() + 5
        while seq.cycles < 2 and time.monotonic() < end:
            time.sleep(0.02)
        assert seq.cycles >= 2 and seq.cycle_time > 0.4
        seq.set_mode("Stop")
        time.sleep(0.2)
        n = sum(s.updates for s in seq.striplines)
        time.sleep(0.3)
        assert sum(s.updates for s in seq.striplines) == n and seq.state == 0
    finally:
        seq.stop()


def test_configuration_errors():
    with pytest.raises(ValueError, match="position"):
        build({"simulate": True}, [dict(name="A")])
    with pytest.raises(ValueError, match="own mux position"):
        build({"simulate": True}, [dict(name="A", position=1), dict(name="B", position=1)])
    with pytest.raises(ValueError, match="no stripline"):
        build({"simulate": True}, [dict(name="TRJ", control=True)])


# ------------------------------------------------- instruments over real TCP
class FakeLab:
    """One TCP server playing the mux (port 1) and one the oscilloscope (port 2)."""
    def __init__(self):
        self.position = None
        self.armed = 0
        self.log = []
        self.cal = Calibration()
        self.beam = {0: (1.0, -0.5), 1: (-2.0, 0.3)}
        self.stop = threading.Event()
        self.servers = [self._server(self._mux), self._server(self._scope)]

    def _server(self, handler):
        lst = socket.socket()
        lst.bind(("127.0.0.1", 0))
        lst.listen()
        lst.settimeout(0.1)

        def run():
            while not self.stop.is_set():
                try:
                    conn, _ = lst.accept()
                except socket.timeout:
                    continue
                with conn:
                    conn.settimeout(0.1)
                    data = b""
                    while not self.stop.is_set():
                        try:
                            chunk = conn.recv(256)
                        except socket.timeout:
                            continue
                        if not chunk:
                            break
                        data += chunk
                        while b"\n" in data:
                            line, data = data.split(b"\n", 1)
                            reply = handler(line.decode())
                            if reply is not None:
                                conn.sendall((reply + "\n").encode())
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return lst

    def port(self, i):
        return self.servers[i].getsockname()[1]

    def _mux(self, line):
        self.log.append(line)
        if line.startswith("SEL "):
            self.position = int(line[4:])
            return "OK"
        if line == "SEL?":
            return str(self.position)

    def _scope(self, line):
        self.log.append(line)
        if line == "ACQ:STATE RUN":
            self.armed += 1
            return None
        if line == "ACQ:STATE?":
            return "0"
        if line.startswith("MEAS") and line.endswith(":VAL?"):
            ch = int(line[4])
            x, y = self.beam[self.position]
            return "%.6e" % channels_for(x, y, 2.0, self.cal)[ch - 1]
        return "ERR"

    def close(self):
        self.stop.set()
        for s in self.servers:
            s.close()


@pytest.fixture
def lab():
    lab = FakeLab()
    yield lab
    lab.close()


def test_live_instruments_over_tcp(lab):
    common = {"simulate": False, "settle_time": 0,
              "mux": {"server": "127.0.0.1", "port": lab.port(0), "select": "SEL {position}", "reply": "OK",
                      "readback": "SEL?", "readback_reply": "{position}", "timeout": 1},
              "scope": {"server": "127.0.0.1", "port": lab.port(1), "arm": ["ACQ:STATE RUN"],
                        "done": "ACQ:STATE?", "done_reply": "0", "read": "MEAS{channel}:VAL?", "timeout": 1}}
    seq, _, _ = build(common, [dict(name="TRJ", control=True), dict(name="S0", position=0),
                               dict(name="S1", position=1)])
    seq.set_mode("Single")
    seq.cycle()
    r0 = StriplineDriver(seq, "S0").read(["X", "Y", "Valid"])
    r1 = StriplineDriver(seq, "S1").read(["X", "Y", "Valid"])
    assert r0["Valid"] and r0["X"] == pytest.approx(1.0, abs=1e-4) and r0["Y"] == pytest.approx(-0.5, abs=1e-4)
    assert r1["X"] == pytest.approx(-2.0, abs=1e-4)
    assert lab.armed == 2 and "SEL 0" in lab.log and "SEL 1" in lab.log
    assert ControlDriver(seq).read(["MuxConnected", "ScopeConnected"]) == {"MuxConnected": 1, "ScopeConnected": 1}
    # wrong readback of the mux: that stripline invalid, reason given
    lab._mux_orig = lab._mux
    seq.mux.readback_reply = "9"
    seq.set_mode("Single")
    seq.cycle()
    assert StriplineDriver(seq, "S0").read(["Valid", "Reason"])["Reason"].startswith("mux: readback '0'")
    seq.stop()


def test_link_errors():
    with pytest.raises(ValueError):
        LineLink("", 1)
    with pytest.raises(ValueError, match="channel"):
        Scope({"server": "h", "read": "MEAS?"})
    with pytest.raises(ValueError, match="position"):
        Mux({"server": "h", "select": "SEL"})
    assert first_number("VAL 1.25E-1 V") == 0.125
    with pytest.raises(ValueError):
        first_number("nothing")
    l = LineLink("127.0.0.1", 9, timeout=0.2)        # closed port: error, link closed
    with pytest.raises(OSError):
        l.query("X?")
    assert not l.connected
