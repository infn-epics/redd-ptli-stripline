"""Multiplexer and oscilloscope over TCP, and their simulators.

Hardware in use (``type``, see the classes at the end of the file):
    mux:   ``modbus``  - ICP DAS ET-7267 relay module (Modbus TCP)
    scope: ``siglent`` - Siglent SDS6054L, measurements P1..P12 (SCPI)
the same protocol as the Windows script bpm_gui.py.

Generic instruments (``type: text``, default) are driven by text templates of
the configuration (SCPI-like line protocols):

oscilloscope (``scope`` map):
    server, port, timeout                 TCP address (5025 is the usual SCPI raw port)
    terminator                            line end, default "\\n"
    arm                                   commands sent before a reading, e.g.
                                          ["ACQuire:STOPAfter SEQuence", "ACQuire:STATE RUN"]
    done, done_reply                      query polled until its reply equals done_reply
                                          (e.g. "ACQuire:STATE?" -> "0"); empty: no wait
    read                                  query of one channel marker, {channel} = 1..4,
                                          e.g. "MEASUrement:MEAS{channel}:VALue?"
mux (``mux`` map):
    server, port, timeout, terminator
    select                                command, {position} = stripline position,
                                          {position:02d} etc. allowed
    reply                                 expected reply of select (empty: none read)
    readback, readback_reply              optional query and expected reply, checked
                                          after the select (e.g. "ROUT?" -> "{position}")

Escapes \\r and \\n are accepted in every template. A transport error closes the
connection; it is opened again at the next use. Nothing is ever resent
automatically.
"""
from __future__ import annotations

import math
import random
import re
import socket
import time

NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def unescape(text):
    return str(text or "").replace("\\r", "\r").replace("\\n", "\n").replace("\\t", "\t")


def first_number(reply):
    m = NUMBER.search(reply or "")
    if not m:
        raise ValueError(f"no number in reply {reply!r}")
    v = float(m.group(0))
    if math.isnan(v) or math.isinf(v):
        raise ValueError(f"not a finite number: {reply!r}")
    return v


class LineLink:
    """One TCP connection, line oriented, bounded timeouts, closed on any error."""
    def __init__(self, server, port, timeout=2.0, terminator="\n"):
        if not server:
            raise ValueError("server address missing")
        self.server, self.port = server, int(port)
        self.timeout = float(timeout)
        self.terminator = unescape(terminator) or "\n"
        self.sock = None
        self.buffer = b""

    @property
    def connected(self):
        return self.sock is not None

    def connect(self):
        if self.sock is None:
            self.sock = socket.create_connection((self.server, self.port), self.timeout)
            self.sock.settimeout(self.timeout)
            self.buffer = b""

    def close(self):
        try:
            if self.sock is not None:
                self.sock.close()
        finally:
            self.sock, self.buffer = None, b""

    def send(self, command):
        try:
            self.connect()
            self.sock.sendall((unescape(command) + self.terminator).encode())
        except Exception:
            self.close()
            raise

    def query(self, command):
        self.send(command)
        end = self.terminator.encode()
        deadline = time.monotonic() + self.timeout
        try:
            while end not in self.buffer:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError(f"{self.server}:{self.port}: no reply to {command!r}")
                self.sock.settimeout(left)
                chunk = self.sock.recv(4096)
                if not chunk:
                    raise ConnectionError(f"{self.server}:{self.port} closed the connection")
                self.buffer += chunk
                if len(self.buffer) > 65536:
                    raise ValueError("oversized reply")
            line, self.buffer = self.buffer.split(end, 1)
            return line.decode(errors="replace").strip()
        except Exception:
            self.close()
            raise


class Scope:
    """Oscilloscope markers of the four channels."""
    def __init__(self, cfg, link=None):
        self.cfg = dict(cfg or {})
        self.link = link or LineLink(self.cfg.get("server"), self.cfg.get("port", 5025),
                                     self.cfg.get("timeout", 2.0), self.cfg.get("terminator", "\n"))
        self.read_template = self.cfg.get("read") or ""
        if "{channel" not in self.read_template:
            raise ValueError("scope.read must contain {channel}, e.g. MEASUrement:MEAS{channel}:VALue?")
        self.arm_commands = [c for c in (self.cfg.get("arm") or []) if c]
        self.done = self.cfg.get("done") or ""
        self.done_reply = str(self.cfg.get("done_reply", "1"))
        self.acquire_timeout = float(self.cfg.get("acquire_timeout", 2.0))

    @property
    def connected(self):
        return self.link.connected

    def close(self):
        self.link.close()

    def acquire(self, stop=None):
        """Arm the oscilloscope and wait for a new acquisition (beam shot)."""
        for c in self.arm_commands:
            self.link.send(c)
        if not self.done:
            return
        deadline = time.monotonic() + self.acquire_timeout
        while True:
            if self.link.query(self.done).strip() == self.done_reply:
                return
            if stop is not None and stop():
                raise InterruptedError("stopped")
            if time.monotonic() >= deadline:
                raise TimeoutError(f"no acquisition within {self.acquire_timeout:g} s (no beam?)")
            time.sleep(0.02)

    def read(self, stop=None):
        """Marker readings of channels 1..4."""
        return [first_number(self.link.query(self.read_template.format(channel=ch))) for ch in (1, 2, 3, 4)]


class Mux:
    """RF multiplexer that connects the four electrodes of one stripline to the oscilloscope
    (generic text protocol)."""
    def __init__(self, cfg, link=None):
        self.cfg = dict(cfg or {})
        self.link = link or LineLink(self.cfg.get("server"), self.cfg.get("port", 4001),
                                     self.cfg.get("timeout", 2.0), self.cfg.get("terminator", "\n"))
        self.select_template = self.cfg.get("select") or ""
        if "{position" not in self.select_template:
            raise ValueError("mux.select must contain {position}")
        self.reply = self.cfg.get("reply") or ""
        self.readback = self.cfg.get("readback") or ""
        self.readback_reply = self.cfg.get("readback_reply") or "{position}"
        self.position = None

    @property
    def connected(self):
        return self.link.connected

    def close(self):
        self.link.close()
        self.position = None

    def release(self):
        """No command for the generic multiplexer: the last position stays selected."""
        self.position = None

    def select(self, position):
        self.position = None
        command = self.select_template.format(position=position)
        if self.reply:
            got = self.link.query(command)
            want = unescape(self.reply.format(position=position)).strip()
            if got != want:
                raise ValueError(f"mux: reply {got!r} to {command!r}, expected {want!r}")
        else:
            self.link.send(command)
        if self.readback:
            got = self.link.query(self.readback.format(position=position))
            want = unescape(self.readback_reply.format(position=position)).strip()
            if got != want:
                raise ValueError(f"mux: readback {got!r}, expected {want!r} (position {position})")
        self.position = position


class SimulatedMux:
    def __init__(self):
        self.position = None
        self.selections = []
        self.connected = True

    def close(self):
        self.position = None

    def release(self):
        self.position = None
        self.releases = getattr(self, "releases", 0) + 1

    def select(self, position):
        self.position = position
        self.selections.append(position)


class SimulatedScope:
    """Signals of a smooth trajectory with noise: position p of the mux -> stripline
    ``beam[p] = (x, y, sum, calibration)`` set by the IOC."""
    def __init__(self, mux, noise=0.02, seed=None):
        self.mux = mux
        self.noise = float(noise)
        self.beam = {}
        self.random = random.Random(seed)
        self.connected = True
        self.shots = 0

    def close(self):
        pass

    def acquire(self, stop=None):
        self.shots += 1

    def read(self, stop=None):
        from .position import channels_for
        if self.mux.position not in self.beam:
            raise TimeoutError(f"no signal on mux position {self.mux.position}")
        x, y, total, cal = self.beam[self.mux.position]
        x += self.random.gauss(0.0, 0.1)
        y += self.random.gauss(0.0, 0.1)
        return [v * (1.0 + self.random.gauss(0.0, self.noise / 10)) for v in channels_for(x, y, total, cal)]


# =============================================================================
# Hardware in use since 2026 (same protocol as the Windows script bpm_gui.py)
# =============================================================================

class ModbusMux:
    """ICP DAS ET-7267 relay module over Modbus TCP: FC15 writes the relays, FC01 reads them back.

    ``mux`` map: type: modbus, server, port (502), unit (1), first_coil (0),
    channels (5: relays CH0..CH4 are driven, the others never touched),
    break_time (0.05 s with every relay open between two striplines), timeout.

    A stripline is selected by the set of relays closed together (``relays`` of
    the stripline device, e.g. "0,1"). Every select opens all relays first: two
    striplines are never connected at the same time. Every write is checked by
    reading the relays back.
    """
    def __init__(self, cfg, sock_factory=None):
        import struct
        self.struct = struct
        self.cfg = dict(cfg or {})
        self.server = self.cfg.get("server")
        if not self.server:
            raise ValueError("mux.server missing")
        self.port = int(self.cfg.get("port", 502))
        self.unit = int(self.cfg.get("unit", 1))
        self.first_coil = int(self.cfg.get("first_coil", 0))
        self.channels = int(self.cfg.get("channels", 5))
        if not 1 <= self.channels <= 16:
            raise ValueError("mux.channels must be between 1 and 16")
        self.break_time = float(self.cfg.get("break_time", 0.05))
        self.timeout = float(self.cfg.get("timeout", 2.0))
        self.sock_factory = sock_factory or (lambda: socket.create_connection((self.server, self.port), self.timeout))
        self.sock = None
        self.tid = 0
        self.position = None

    @property
    def connected(self):
        return self.sock is not None

    def close(self):
        try:
            if self.sock is not None:
                self.sock.close()
        finally:
            self.sock = None
            self.position = None

    def check_route(self, relays):
        relays = tuple(sorted(int(r) for r in relays))
        if not relays or any(not 0 <= r < self.channels for r in relays):
            raise ValueError(f"mux: relays {relays} outside CH0..CH{self.channels - 1}")
        return relays

    def _recv(self, n):
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("mux: connection closed by the module")
            data += chunk
        return data

    def _request(self, pdu):
        st = self.struct
        try:
            if self.sock is None:
                self.sock = self.sock_factory()
                self.sock.settimeout(self.timeout)
            self.tid = (self.tid + 1) & 0xFFFF
            self.sock.sendall(st.pack(">HHHB", self.tid, 0, len(pdu) + 1, self.unit) + pdu)
            tid, proto, length, _ = st.unpack(">HHHB", self._recv(7))
            if not 2 <= length <= 260:
                raise ValueError(f"mux: Modbus length {length}")
            reply = self._recv(length - 1)
            if tid != self.tid or proto != 0 or len(reply) < 2:
                raise ValueError("mux: invalid Modbus reply")
            if reply[0] & 0x80:
                raise ValueError(f"mux: Modbus exception {reply[1]}")
            if reply[0] != pdu[0]:
                raise ValueError("mux: unexpected Modbus reply")
            return reply
        except Exception:
            self.close()
            raise

    def read_relays(self):
        """Relays closed now, e.g. (0, 1)."""
        st = self.struct
        reply = self._request(st.pack(">BHH", 1, self.first_coil, self.channels))
        nbytes = (self.channels + 7) // 8
        if len(reply) < 2 + nbytes or reply[1] < nbytes:
            raise ValueError("mux: invalid Modbus reply")
        mask = int.from_bytes(reply[2:2 + nbytes], "little")
        return tuple(ch for ch in range(self.channels) if mask >> ch & 1)

    def _write(self, relays):
        st = self.struct
        relays = tuple(sorted(relays))
        mask = sum(1 << ch for ch in relays)
        nbytes = (self.channels + 7) // 8
        self._request(st.pack(">BHHB", 15, self.first_coil, self.channels, nbytes) + mask.to_bytes(nbytes, "little"))
        state = self.read_relays()
        if state != relays:
            raise ValueError(f"mux: relays closed {state}, requested {relays}")

    def release(self):
        """Open every relay."""
        self.position = None
        self._write(())

    def select(self, relays):
        relays = self.check_route(relays)
        self.release()
        time.sleep(self.break_time)
        self._write(relays)
        self.position = relays


class SiglentScope:
    """Siglent SDS6000 series (SDS6054L) over SCPI raw socket, measurements in Advanced mode.

    ``scope`` map: type: siglent, server, port (5025), timeout, reads (1),
    read_interval (0.2 s), slots (optional {channel: Pn}).

    The oscilloscope runs freely and is only queried, its setup is never changed:
    the four channels C1..C4 must have the same peak measurement (PKPK, MAX or
    MIN, in this order of preference) among P1..P12. Their slots are found at the
    first use (or given by ``slots``); if the oscilloscope does not answer the
    slot queries, P1..P4 = C1..C4 is assumed, as bpm_gui.py does.
    A reading is refused when the trigger is in STOP (frozen measurements).
    ``reads`` readings, ``read_interval`` apart, are averaged.
    """
    PEAK_TYPES = ("PKPK", "MAX", "MIN")
    DEFAULT_SLOTS = {1: 1, 2: 2, 3: 3, 4: 4}

    def __init__(self, cfg, link=None):
        self.cfg = dict(cfg or {})
        self.link = link or LineLink(self.cfg.get("server"), self.cfg.get("port", 5025),
                                     self.cfg.get("timeout", 2.0), self.cfg.get("terminator", "\n"))
        self.reads = int(self.cfg.get("reads", 1))
        if not 1 <= self.reads <= 1000:
            raise ValueError("scope.reads must be between 1 and 1000")
        self.read_interval = float(self.cfg.get("read_interval", 0.2))
        given = self.cfg.get("slots") or {}
        self.fixed = {int(k): int(v) for k, v in dict(given).items()} if given else None
        if self.fixed is not None and sorted(self.fixed) != [1, 2, 3, 4]:
            raise ValueError("scope.slots must give the slot of channels 1, 2, 3 and 4")
        self.slots = None
        self.kind = ""

    @property
    def connected(self):
        return self.link.connected

    def close(self):
        self.link.close()
        self.slots = None

    def find_slots(self):
        """(type, {channel: slot}) of the peak measurement on C1..C4."""
        found = {t: {} for t in self.PEAK_TYPES}
        for n in range(1, 13):
            base = f":MEASure:ADVanced:P{n}"
            state = self.link.query(base + "?").upper()
            if state in ("OFF", "0"):
                continue
            if state not in ("ON", "1"):
                raise LookupError(f"scope: unexpected reply {state!r}")
            kind = self.link.query(base + ":TYPE?").upper()
            source = self.link.query(base + ":SOURce1?").upper()
            if kind in found and source in ("C1", "C2", "C3", "C4"):
                found[kind].setdefault(int(source[1]), n)
        for kind in self.PEAK_TYPES:
            if len(found[kind]) == 4:
                return kind, found[kind]
        raise ValueError("scope: no peak measurement (PKPK/MAX/MIN) on all of C1..C4 "
                         "(set it in Measure, Advanced mode)")

    def _ensure_slots(self):
        if self.slots is not None and self.link.connected:
            return
        if self.fixed is not None:
            self.kind, self.slots = "P (configured)", dict(self.fixed)
            return
        try:
            self.kind, self.slots = self.find_slots()
        except (LookupError, TimeoutError):
            self.link.close()                  # start clean, no late replies
            self.kind, self.slots = "P1-P4 (type not checked)", dict(self.DEFAULT_SLOTS)

    def acquire(self, stop=None):
        self._ensure_slots()
        if self.link.query(":TRIGger:STATus?").strip().upper() == "STOP":
            raise RuntimeError("scope in STOP: measurements frozen")

    def read_slot(self, n):
        text = self.link.query(f":MEASure:ADVanced:P{n}:VALue?")
        m = NUMBER.search(text)
        if "*" in text or not m:
            return math.nan
        v = float(m.group(0))
        return v if abs(v) < 1e30 else math.nan

    def read(self, stop=None):
        self._ensure_slots()
        sums = [0.0] * 4
        for k in range(self.reads):
            if k:
                end = time.monotonic() + self.read_interval
                while time.monotonic() < end:
                    if stop is not None and stop():
                        raise InterruptedError("stopped")
                    time.sleep(min(0.02, max(0.0, end - time.monotonic())))
            for i, ch in enumerate((1, 2, 3, 4)):
                sums[i] += self.read_slot(self.slots[ch])
        return [v / self.reads for v in sums]


def make_mux(cfg):
    kind = str((cfg or {}).get("type", "text")).lower()
    if kind == "modbus":
        return ModbusMux(cfg)
    if kind == "text":
        return Mux(cfg)
    raise ValueError(f"mux.type must be modbus or text, found {kind!r}")


def make_scope(cfg):
    kind = str((cfg or {}).get("type", "text")).lower()
    if kind == "siglent":
        return SiglentScope(cfg)
    if kind == "text":
        return Scope(cfg)
    raise ValueError(f"scope.type must be siglent or text, found {kind!r}")
