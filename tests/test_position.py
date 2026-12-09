import math

import pytest

from stripline_ioc.position import (KX, KX_LOG, KY, KY_LOG, Calibration, channels_for, parse_floats,
                                    position)

LOG = dict(method="log", electrodes="ABCD", kx=KX_LOG, ky=KY_LOG)      # DAPHNE note CD-14


def test_default_is_bpm_gui():
    """Same numbers as bpm_gui.py: X = K (C1 - C4)/(C1 + C4), Y = K (C3 - C2)/(C3 + C2), K = 18.25 mm."""
    assert (KX, KY) == (18.25, 18.25)
    c1, c2, c3, c4 = 0.31, 0.22, 0.27, 0.19
    p = position([c1, c2, c3, c4], Calibration())
    assert p.valid and p.x == pytest.approx(18.25 * (c1 - c4) / (c1 + c4))
    assert p.y == pytest.approx(18.25 * (c3 - c2) / (c3 + c2))
    assert (p.a, p.b, p.c, p.d) == (c1, c3, c4, c2) and p.sum == pytest.approx(c1 + c2 + c3 + c4)


def test_dos_inverse_round_trip():
    cal = Calibration(x0=0.3, gains="1,1.05,0.95,1")
    p = position(channels_for(-2.5, 4.0, 1.0, cal), cal)
    assert p.x == pytest.approx(-2.5) and p.y == pytest.approx(4.0) and p.sum == pytest.approx(1.0)


def test_cd14_constants_and_layout():
    assert (KX_LOG, KY_LOG) == (20.83, 20.66)
    cal = Calibration(**LOG)
    # A right, C left: A > C means beam to the right (+x); B top, D bottom
    p = position([2.0, 1.0, 1.0, 1.0], cal)
    assert p.valid and p.x == pytest.approx(20.83 * math.log10(2.0)) and p.y == pytest.approx(0.0)
    p = position([1.0, 1.0, 1.0, 2.0], cal)
    assert p.y == pytest.approx(-20.66 * math.log10(2.0)) and p.sum == 5.0


def test_theory_consistent_with_kx():
    # 30 deg electrodes, 37 mm radius: x = b*phi/(8 sin(phi/2)) * ln(A/C)
    phi, b = math.radians(30), 37.0
    k_log10 = b * phi / (8 * math.sin(phi / 2)) * math.log(10)
    assert k_log10 == pytest.approx(21.54, abs=0.01)
    assert abs(k_log10 - KX_LOG) / KX_LOG < 0.04


def test_inverse_round_trip_with_mapping_gains_offsets():
    cal = Calibration(method="log", electrodes="CDAB", gains="1, 1.1, 0.9, 1", x0=0.5, y0=-0.25)
    ch = channels_for(3.2, -1.7, 4.0, cal)
    p = position(ch, cal)
    assert p.valid and p.x == pytest.approx(3.2) and p.y == pytest.approx(-1.7) and p.sum == pytest.approx(4.0)


def test_negative_pulses_use_absolute_value():
    p = position([-2.0, -1.0, -1.0, -1.0], Calibration(**LOG))
    assert p.valid and p.x > 0


def test_invalid_readings():
    cal = Calibration(min_amplitude=0.05, **LOG)
    p = position([1.0, None, 1.0, 1.0], cal)
    assert not p.valid and p.reason == "no reading on B"
    p = position([1.0, 0.01, 1.0, 0.0], cal)
    assert not p.valid and p.reason == "signal too low on BD" and math.isnan(p.x)
    p = position([float("nan"), 1, 1, 1], cal)
    assert not p.valid and "A" in p.reason


def test_polynomial_correction():
    cal = Calibration(poly_x="20, 0, 5", poly_y=[20.0], **LOG)
    u = math.log10(3.0)
    p = position([3.0, 1.0, 1.0, 1.0], cal)
    assert p.x == pytest.approx(20 * u + 5 * u ** 3)


def test_configuration_errors():
    with pytest.raises(ValueError, match="method"):
        Calibration(method="lin")
    with pytest.raises(ValueError, match="permutation"):
        Calibration(electrodes="ABCC")
    with pytest.raises(ValueError, match="4 numbers"):
        Calibration(gains="1,1")
    with pytest.raises(ValueError, match="> 0"):
        Calibration(gains="1,1,0,1")
    assert parse_floats("1; 2,3") == [1.0, 2.0, 3.0]
