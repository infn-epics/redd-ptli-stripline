"""Acquisition cycle: one stripline after the other through the multiplexer.

For every enabled stripline, in configuration order:
    1. the multiplexer selects it (position, or set of relays for the ET-7267);
    2. wait settle_time (relays, and at least one beam shot after the switch);
    3. the oscilloscope is armed and a new acquisition awaited;
    4. the four channel markers are read and converted to X, Y, SUM.

Mode: Stop, Continuous (cycle after cycle), Single (one cycle, then Stop).
The readings of different striplines are NOT simultaneous: every stripline has
its own time stamp. Errors make that stripline invalid (with the reason) and
the cycle goes on; a transport error closes the connection, which is opened
again at the next use. At the end of every cycle the multiplexer opens all its
relays (as bpm_gui.py does), so nothing stays connected while stopped.

Manual selection (PV Manual of the control device, only in Stop): a stripline
name connects that stripline without measuring, OFF opens every relay.

The drivers below are the iocmng view of the sequencer: one for the control
device (Mode, State, ...), one per stripline (X, Y, SUM, ...).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import logging
import threading
import time

from .position import Calibration, Position, position

log = logging.getLogger(__name__)

MODES = ("Stop", "Continuous", "Single")
STATES = ("Idle", "Running", "Error")


@dataclass
class Stripline:
    name: str
    position: int
    cal: Calibration
    s: float = float("nan")
    enabled: bool = True
    relays: tuple = ()                # relays closed together (ET-7267); empty: use position
    result: Position = field(default_factory=Position)
    time: float = 0.0                 # unix time of the last reading (0 = never)
    updates: int = 0

    @property
    def route(self):
        """What the multiplexer is asked to select."""
        return tuple(self.relays) if self.relays else self.position


class Sequencer:
    def __init__(self, striplines, mux, scope, settle_time=0.2, simulated=False):
        self.striplines = list(striplines)
        names = [s.name for s in self.striplines]
        if len(set(names)) != len(names):
            raise ValueError("stripline names must be unique")
        routes = [s.route for s in self.striplines]
        if len(set(routes)) != len(routes):
            raise ValueError("every stripline needs its own mux position (or set of relays)")
        self.by_name = {s.name: s for s in self.striplines}
        self.mux, self.scope = mux, scope
        self.settle_time = float(settle_time)
        self.simulated = bool(simulated)
        self.mode = 0
        self.state = 0
        self.current = ""
        self.cycles = 0
        self.cycle_time = 0.0
        self.last_cycle = 0.0
        self.last_error = ""
        self.manual = "OFF"
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.quit = threading.Event()
        self.thread = None

    # ------------------------------------------------------------ control
    def set_mode(self, value):
        if isinstance(value, str):
            if value not in MODES:
                raise ValueError(f"Mode must be one of {MODES}")
            value = MODES.index(value)
        value = int(value)
        if not 0 <= value < len(MODES):
            raise ValueError("invalid Mode")
        with self.lock:
            self.mode = value
        self.wake.set()

    def set_settle(self, value):
        v = float(value)
        if not 0 <= v <= 60:
            raise ValueError("Settle must be between 0 and 60 s")
        self.settle_time = v

    def set_enabled(self, name, value):
        self.by_name[name].enabled = bool(int(value))

    def set_manual(self, value):
        """Connect one stripline without measuring (name), or open every relay (OFF / empty)."""
        name = str(value or "").strip()
        if name.upper() in ("", "OFF", "NONE"):
            name = "OFF"
        elif name not in self.by_name:
            raise ValueError(f"Manual: unknown stripline {name!r} (OFF to open the relays)")
        with self.lock:
            if self.mode != 0 or self.state == 1:
                raise PermissionError("Manual: stop the acquisition first")
            try:
                if name == "OFF":
                    self.mux.release()
                else:
                    self.mux.select(self.by_name[name].route)
            except Exception as e:
                self.manual = "?"
                self.last_error = f"Manual {name}: {e}"[:240]
                raise
            self.manual = name

    def _release(self):
        try:
            self.mux.release()
        except Exception as e:
            self.last_error = f"mux release: {e}"[:240]
            log.warning("%s", self.last_error)

    def start(self):
        self.thread = threading.Thread(target=self._loop, name="stripline-sequencer", daemon=True)
        self.thread.start()

    def stop(self):
        self.quit.set()
        self.wake.set()
        if self.thread is not None:
            self.thread.join(timeout=5)
        self._release()
        for inst in (self.mux, self.scope):
            try:
                inst.close()
            except Exception:
                pass

    # -------------------------------------------------------------- cycle
    def _running(self):
        return self.mode != 0 and not self.quit.is_set()

    def _loop(self):
        while not self.quit.is_set():
            if not self._running():
                self.state, self.current = 0, ""
                self.wake.wait(0.5)
                self.wake.clear()
                continue
            self.cycle()

    def _sleep(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if not self._running():
                return False
            time.sleep(min(0.02, max(0.0, end - time.monotonic())))
        return True

    def cycle(self):
        """One acquisition of every enabled stripline (also used by the tests)."""
        start = time.monotonic()
        errors = 0
        with self.lock:
            self.state = 1
            self.manual = ""
        for s in self.striplines:
            if not s.enabled:
                continue
            if not self._running():
                break
            self.current = s.name
            try:
                self.mux.select(s.route)
                if not self._sleep(self.settle_time):
                    break
                self.scope.acquire(stop=lambda: not self._running())
                channels = self.scope.read(stop=lambda: not self._running())
                result = position(channels, s.cal)
            except InterruptedError:
                break
            except Exception as e:                       # this stripline only
                errors += 1
                self.last_error = f"{s.name}: {e}"[:240]
                log.warning("%s", self.last_error)
                result = Position(reason=str(e)[:39])
            with self.lock:
                s.result = result
                s.time = time.time()
                s.updates += 1
        else:
            self.cycles += 1
            self.cycle_time = time.monotonic() - start
            self.last_cycle = time.time()
            if errors == 0:
                self.last_error = ""
        self.current = ""
        self._release()
        self.manual = "OFF"
        self.state = 2 if errors else 1
        with self.lock:
            if self.mode == 2:                           # Single: one cycle
                self.mode = 0
        if self.mode == 0:
            self.state = 2 if errors else 0


class ControlDriver:
    """iocmng driver of the control device."""
    def __init__(self, seq):
        self.seq = seq

    def connect(self):
        pass

    def close(self):
        pass

    def read(self, names):
        q = self.seq
        values = {"Mode": q.mode, "State": q.state, "Current": q.current, "Cycles": q.cycles,
                  "CycleTime": q.cycle_time, "LastPoll": q.last_cycle, "Settle": q.settle_time, "Manual": q.manual,
                  "Simulated": int(q.simulated), "Striplines": len(q.striplines),
                  "Enabled": sum(1 for s in q.striplines if s.enabled), "LastError": q.last_error[:39],
                  "MuxConnected": int(bool(getattr(q.mux, "connected", False))),
                  "ScopeConnected": int(bool(getattr(q.scope, "connected", False)))}
        return {n: values[n] for n in names if n in values}

    def write(self, name, value):
        if name == "Mode":
            return self.seq.set_mode(value)
        if name == "Settle":
            return self.seq.set_settle(value)
        if name == "Manual":
            return self.seq.set_manual(value)
        raise PermissionError(f"{name} is read only")

    def command(self, name):
        raise PermissionError(f"{name}: use Mode")


class StriplineDriver:
    """iocmng driver of one stripline device."""
    def __init__(self, seq, name):
        self.seq, self.name = seq, name

    def connect(self):
        pass

    def close(self):
        pass

    def read(self, names):
        s = self.seq.by_name[self.name]
        r = s.result
        values = {"X": r.x, "Y": r.y, "SUM": r.sum, "A": r.a, "B": r.b, "C": r.c, "D": r.d,
                  "Valid": int(r.valid), "Reason": r.reason[:39], "Time": s.time, "Updates": s.updates,
                  "Enable": int(s.enabled), "Position": s.position, "Relays": ",".join(map(str, s.relays)),
                  "S": s.s,
                  "Selected": int(self.seq.current == self.name)}
        return {n: values[n] for n in names if n in values}

    def write(self, name, value):
        if name == "Enable":
            return self.seq.set_enabled(self.name, value)
        raise PermissionError(f"{name} is read only")

    def command(self, name):
        raise PermissionError(f"{name}: not a command")
