"""Sequencer from the IOC configuration (values.yaml entry), shared by ioc.py and the tests.

Devices of the IOC:
  * one control device (``control: true``, default name TRJ): Mode, State, Settle, ...
  * one device per stripline: ``relays`` closed together on the ET-7267 (e.g. "0,1")
    or ``position`` on a generic multiplexer, calibration (method, kx, ky, x0, y0,
    electrodes, gains, poly_x, poly_y), ``s`` along the line.
Instrument parameters (``simulate``, ``scope``, ``mux``, ``settle_time``,
``min_amplitude``) are read from the IOC level (or the control device).
"""
from __future__ import annotations

import math

from .instruments import SimulatedMux, SimulatedScope, make_mux, make_scope
from .position import KX, KY, ELECTRODES_DOS, Calibration, parse_floats
from .sequencer import Sequencer, Stripline


def _get(obj, key, default=None):
    if isinstance(obj, dict):
        return obj.get(key, default)
    params = getattr(obj, "params", None)
    if isinstance(params, dict) and key in params:
        return params[key]
    return getattr(obj, key, default)


def _bool(v):
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return bool(v)


def calibration(dev, common):
    return Calibration(kx=float(_get(dev, "kx", KX) or KX), ky=float(_get(dev, "ky", KY) or KY),
                       x0=float(_get(dev, "x0", 0.0) or 0.0), y0=float(_get(dev, "y0", 0.0) or 0.0),
                       electrodes=_get(dev, "electrodes", ELECTRODES_DOS) or ELECTRODES_DOS,
                       method=_get(dev, "method", "dos") or "dos",
                       gains=_get(dev, "gains", "") or "", poly_x=_get(dev, "poly_x", "") or "",
                       poly_y=_get(dev, "poly_y", "") or "",
                       min_amplitude=float(_get(common, "min_amplitude", 0.0) or 0.0))


def build(common, devices):
    """(sequencer, control device name, [stripline names]).

    common: IOC level parameters (dict or object); devices: list of dicts/objects
    with ``name`` and their parameters."""
    controls = [d for d in devices if _bool(_get(d, "control", False))]
    if len(controls) > 1:
        raise ValueError("only one control device (control: true)")
    control = _get(controls[0], "name") if controls else "TRJ"
    source = controls[0] if controls else common
    simulate = _bool(_get(source, "simulate", _get(common, "simulate", True)))
    strips = []
    for d in devices:
        if d in controls:
            continue
        name = _get(d, "name")
        relays = tuple(sorted(int(r) for r in parse_floats(_get(d, "relays", "") or "", name=f"{name} relays")))
        pos = _get(d, "position")
        pos = -1 if pos is None else int(pos)
        if not relays and pos < 0:
            raise ValueError(f"stripline {name}: relays (ET-7267) or position (multiplexer input) missing")
        s = _get(d, "s")
        strips.append(Stripline(name=name, position=pos, relays=relays, cal=calibration(d, common),
                                s=float(s) if s is not None else math.nan,
                                enabled=_bool(_get(d, "enabled", True))))
    if not strips:
        raise ValueError("no stripline device")
    settle = float(_get(source, "settle_time", _get(common, "settle_time", 0.2)) or 0.0)
    if simulate:
        mux = SimulatedMux()
        scope = SimulatedScope(mux, noise=float(_get(common, "sim_noise", 0.02) or 0.0))
        for k, s in enumerate(strips):
            # a gentle betatron-like trajectory, mm
            x = 1.5 * math.sin(0.9 * k + 0.3)
            y = -0.8 * math.cos(0.7 * k)
            scope.beam[s.route] = (x, y, 2.0, s.cal)
    else:
        mux = make_mux(_get(source, "mux", _get(common, "mux", {})) or {})
        scope = make_scope(_get(source, "scope", _get(common, "scope", {})) or {})
        for s in strips:
            if hasattr(mux, "check_route"):
                if not s.relays:
                    raise ValueError(f"stripline {s.name}: relays missing (ET-7267 multiplexer)")
                mux.check_route(s.relays)
            elif s.position < 0:
                raise ValueError(f"stripline {s.name}: position missing (generic multiplexer)")
    return Sequencer(strips, mux, scope, settle, simulated=simulate), control, [s.name for s in strips]
