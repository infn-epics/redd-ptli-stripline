"""Beam position from the four stripline electrode amplitudes.

Two methods (``method``):

``dos`` (difference over sum, default) - the acquisition in use since 2026
(mux ICP DAS ET-7267 + oscilloscope Siglent SDS6054L, script bpm_gui.py):

    X = Kx * (A - C) / (A + C) + x0        Kx = Ky = 18.25 mm
    Y = Ky * (B - D) / (B + D) + y0

    with the wiring of bpm_gui.py, X = Kx (C1 - C4)/(C1 + C4) and
    Y = Ky (C3 - C2)/(C3 + C2): channels 1..4 carry the electrodes A, D, B, C
    (``electrodes: ADBC``).

``log`` (log ratio):

DAPHNE technical note CD-14 (A. Stella, O. Coiro, 2004), transfer line striplines:
four 50 ohm electrodes, 0.15 m long, 30 deg wide, vacuum chamber radius 37 mm,
A right (+x), B top (+y), C left (-x), D bottom (-y):

    X = Kx * log10(A / C) + x0        Kx = 20.83 mm
    Y = Ky * log10(B / D) + y0        Ky = 20.66 mm

The printed eq. (1) of the note has A/D and B/C; its figure, its text and Fig. 3
(U = log(A/C)) use A/C, which matches the electrode layout. The logarithm base
is not stated: for 30 deg electrodes in a 37 mm chamber, ln(A/C) ~ 0.107 x [mm],
i.e. x ~ 21.5 mm * log10(A/C), consistent with Kx = 20.83 mm.

Large offsets: the note used a non-linear fit whose coefficients are not
published. ``poly_x`` / ``poly_y`` (coefficients of u, u^2, u^3, ...) replace the
linear term when given; u is the log10 ratio (``log``) or the difference
over sum (``dos``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math

ELECTRODES = "ABCD"
METHODS = ("dos", "log")
KX_LOG = 20.83                            # CD-14
KY_LOG = 20.66
K_DOS = 18.25                             # bpm_calibrazione.json (2026)
ELECTRODES_DOS = "ADBC"                   # wiring of bpm_gui.py: C1=A, C2=D, C3=B, C4=C
KX = K_DOS
KY = K_DOS


def parse_floats(text, count=None, name="value"):
    """'1, 1.02, 0.98' -> [1.0, 1.02, 0.98]; '' -> []."""
    if text is None or text == "":
        values = []
    elif isinstance(text, (list, tuple)):
        values = [float(v) for v in text]
    else:
        values = [float(v) for v in str(text).replace(";", ",").split(",") if v.strip()]
    if count is not None and values and len(values) != count:
        raise ValueError(f"{name}: {count} numbers expected, found {len(values)}")
    if any(math.isnan(v) or math.isinf(v) for v in values):
        raise ValueError(f"{name}: finite numbers expected")
    return values


@dataclass
class Calibration:
    """How the four oscilloscope channels of one stripline become X, Y, SUM."""
    kx: float = KX
    ky: float = KY
    x0: float = 0.0
    y0: float = 0.0
    electrodes: str = ELECTRODES_DOS      # electrode on channel 1..4
    gains: list = field(default_factory=lambda: [1.0, 1.0, 1.0, 1.0])
    poly_x: list = field(default_factory=list)
    poly_y: list = field(default_factory=list)
    min_amplitude: float = 0.0            # every electrode must exceed it [scope unit]
    method: str = "dos"

    def __post_init__(self):
        self.method = str(self.method or "dos").strip().lower()
        if self.method not in METHODS:
            raise ValueError(f"method must be one of {METHODS}, found {self.method!r}")
        e = str(self.electrodes).upper().strip()
        if sorted(e) != sorted(ELECTRODES):
            raise ValueError(f"electrodes must be a permutation of ABCD, found {self.electrodes!r}")
        self.electrodes = e
        self.gains = parse_floats(self.gains, 4, "gains") or [1.0] * 4
        if any(g <= 0 for g in self.gains):
            raise ValueError("gains must be > 0")
        self.poly_x = parse_floats(self.poly_x, name="poly_x")
        self.poly_y = parse_floats(self.poly_y, name="poly_y")
        for name in ("kx", "ky", "x0", "y0", "min_amplitude"):
            v = float(getattr(self, name))
            if math.isnan(v) or math.isinf(v):
                raise ValueError(f"{name} must be finite")
            setattr(self, name, v)

    def amplitudes(self, channels):
        """Channel readings (1..4) -> {'A': .., 'B': .., 'C': .., 'D': ..} (absolute values x gain)."""
        if len(channels) != 4:
            raise ValueError("four channel readings expected")
        out = {}
        for letter, value, gain in zip(self.electrodes, channels, self.gains):
            out[letter] = None if value is None else abs(float(value)) * gain
        return out


@dataclass
class Position:
    x: float = float("nan")
    y: float = float("nan")
    sum: float = float("nan")
    a: float = float("nan")
    b: float = float("nan")
    c: float = float("nan")
    d: float = float("nan")
    valid: bool = False
    reason: str = ""


def _axis(u, k, poly, offset):
    if poly:
        return sum(c * u ** (i + 1) for i, c in enumerate(poly)) + offset
    return k * u + offset


def position(channels, cal: Calibration) -> Position:
    """X, Y [mm] and SUM from the four channel readings; invalid (with the reason)
    when a reading is missing, not finite or below min_amplitude."""
    amp = cal.amplitudes(channels)
    p = Position(**{k.lower(): (v if v is not None else float("nan")) for k, v in amp.items()})
    missing = [k for k, v in amp.items() if v is None or math.isnan(v) or math.isinf(v)]
    if missing:
        p.reason = "no reading on " + "".join(sorted(missing))
        return p
    p.sum = sum(amp.values())
    low = [k for k, v in amp.items() if v <= cal.min_amplitude or v <= 0]
    if low:
        p.reason = "signal too low on " + "".join(sorted(low))
        return p
    if cal.method == "log":
        ux = math.log10(amp["A"] / amp["C"])
        uy = math.log10(amp["B"] / amp["D"])
    else:
        ux = (amp["A"] - amp["C"]) / (amp["A"] + amp["C"])
        uy = (amp["B"] - amp["D"]) / (amp["B"] + amp["D"])
    p.x = _axis(ux, cal.kx, cal.poly_x, cal.x0)
    p.y = _axis(uy, cal.ky, cal.poly_y, cal.y0)
    p.valid = True
    return p


def channels_for(x, y, total, cal: Calibration):
    """Inverse of :func:`position` for the linear formula (simulator): channel
    readings 1..4 that give x, y and SUM = total."""
    if cal.method == "log":
        rx = 10 ** ((x - cal.x0) / cal.kx)    # A / C
        ry = 10 ** ((y - cal.y0) / cal.ky)    # B / D
    else:
        ux = min(0.99, max(-0.99, (x - cal.x0) / cal.kx))
        uy = min(0.99, max(-0.99, (y - cal.y0) / cal.ky))
        rx, ry = (1 + ux) / (1 - ux), (1 + uy) / (1 - uy)
    half = total / 2.0
    amp = {"A": half * rx / (1 + rx), "C": half / (1 + rx), "B": half * ry / (1 + ry), "D": half / (1 + ry)}
    return [amp[letter] / gain for letter, gain in zip(cal.electrodes, cal.gains)]
