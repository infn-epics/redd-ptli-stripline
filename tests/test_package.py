"""Package files that the framework reads (no iocmng needed)."""
from pathlib import Path

import yaml

from stripline_ioc.build import build

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "src" / "stripline_ioc"


def test_example_builds_in_simulation():
    conf = yaml.safe_load((ROOT / "example.yaml").read_text())
    common = {k: v for k, v in conf.items() if k != "devices"}
    devices = [{**common, **d} for d in conf["devices"]]
    seq, control, names = build(common, devices)
    assert control == "TRJ" and names == ["BPSTT002", "BPSTT001", "BPSTR002", "BPSTR001"]
    assert [s.route for s in seq.striplines] == [(0, 1), (0, 2), (3,), (4,)] and seq.settle_time == 1.0
    assert all(s.cal.method == "dos" and s.cal.kx == 18.25 and s.cal.electrodes == "ADBC" for s in seq.striplines)


def test_example_live_builds_the_real_drivers():
    from stripline_ioc.instruments import ModbusMux, SiglentScope
    conf = yaml.safe_load((ROOT / "example.yaml").read_text())
    conf["simulate"] = False
    common = {k: v for k, v in conf.items() if k != "devices"}
    devices = [{**common, **d} for d in conf["devices"]]
    seq, _, _ = build(common, devices)                     # no connection is opened here
    assert isinstance(seq.mux, ModbusMux) and isinstance(seq.scope, SiglentScope)
    assert (seq.mux.server, seq.mux.channels, seq.scope.link.server) == ("192.168.140.204", 5, "192.168.140.69")
    assert not seq.mux.connected


def test_pv_declarations_match_the_drivers():
    from stripline_ioc.sequencer import ControlDriver, StriplineDriver
    seq, _, _ = build({"simulate": True}, [{"name": "TRJ", "control": True}, {"name": "S", "position": 0}])
    for role, driver in (("control", ControlDriver(seq)), ("stripline", StriplineDriver(seq, "S"))):
        conf = yaml.safe_load((PKG / f"config_{role}.yaml").read_text())["arguments"]
        names = list(conf["inputs"]) + list(conf["outputs"])
        values = driver.read(names)
        assert sorted(values) == sorted(names), role
        for name, item in conf["inputs"].items():
            assert item["access"] == "rw"
            driver.write(name, item["value"])


def test_descriptor_lists_every_parameter_used():
    spec = yaml.safe_load((PKG / "pyioc.yaml").read_text())
    params = spec["devices"]["parameters"]
    src = (PKG / "build.py").read_text()
    import re
    used = set(re.findall(r'_get\((?:d|dev|source|common|controls\[0\]), "([a-z_0-9]+)"', src))
    assert used - {"name"} <= set(params), used - set(params)
    assert spec["entrypoint"] == "stripline_ioc.ioc:run"
    assert (ROOT / "pyproject.toml").read_text().count("stripline-scope") == 1
