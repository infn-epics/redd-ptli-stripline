"""pTLi stripline IOC on epik8s-pyioc / iocmng, serving CA and PVA (structure of gwo-flags)."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import signal
import threading
import time

import numpy as np
import yaml
from iocmng.base.task import TaskBase
from iocmng.core.plugin_spec import PluginSpec

from .build import build
from .sequencer import ControlDriver, StriplineDriver

log = logging.getLogger(__name__)

HERE = Path(__file__).parent
CONFIGS = {"control": HERE / "config_control.yaml", "stripline": HERE / "config_stripline.yaml"}
MAX_STRING = 39   # DBR_STRING holds 40 bytes including the terminator
MAX_ERROR = 240


def padded_chars(text: str, length: int = MAX_ERROR) -> np.ndarray:
    """A char waveform always published full length, NUL padded (Phoebus cannot decode shorter arrays)."""
    data = text.encode(errors="replace")[:length]
    return np.frombuffer(data.ljust(length, b"\0"), dtype=np.uint8)


class DeviceIOC(TaskBase):
    """One device, <iocprefix>:<device name>:<PV>: the control device or one stripline.

    iocmng reads the driver PVs every poll_period, then every ``interval`` calls :meth:`execute`.
    """

    def __init__(self, *args, device, driver, role, **kwargs):
        self.device = device
        self.role = role
        super().__init__(*args, **kwargs)   # sets self.driver = None
        self._own_driver = driver           # iocmng sets self.driver from create_driver()

    def initialize(self) -> None:
        pass

    def execute(self) -> None:
        """Age of the data: last complete cycle (control) or last reading (stripline)."""
        key = "LastPoll" if self.role == "control" else "Time"
        timestamp = float(self.link_values.get(key, 0) or 0)
        self.pvs["DataAge"].set(max(0.0, time.time()-timestamp) if timestamp else -1.0)
        if self.role == "control":
            message = self._own_driver.seq.last_error
            if message != getattr(self, "_shown_error", None):
                self._shown_error = message
                self.pvs["LastError"].set(message[:MAX_STRING])
                self.pvs["LastErrorLong"].set(padded_chars(message))

    def cleanup(self) -> None:
        pass

    def create_driver(self):
        return self._own_driver

    def build_pvs(self) -> None:
        from softioc import builder

        super().build_pvs()   # leaves the builder on this device's prefix
        self.pvs["DataAge"] = builder.aIn("DataAge", initial_value=-1.0, EGU="s", PREC=1)
        if self.role == "control":
            self.pvs["LastError"] = builder.stringIn("LastError", initial_value="")
            self.pvs["LastErrorLong"] = builder.WaveformIn("LastErrorLong", initial_value=padded_chars(""),
                                                           length=MAX_ERROR, FTVL="CHAR")

    def on_driver_connection(self, connected: bool) -> None:
        pass

    def on_driver_error(self, message: str) -> None:
        log.warning("%s: %s", self.name, message)

    def on_driver_recovered(self) -> None:
        pass


def run(instance) -> int:
    """pyioc-run entrypoint: one task per device, one sequencer for all of them."""
    from iocmng.core import pv_client
    from softioc import asyncio_dispatcher, builder, softioc

    logging.basicConfig(level=getattr(logging, instance.log_level),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    interfaces = [i.strip() for i in instance.interfaces.split(",") if i.strip() and i.strip() != "0.0.0.0"]
    if interfaces:
        os.environ.setdefault("EPICS_CAS_INTF_ADDR_LIST", " ".join(interfaces))
        os.environ.setdefault("EPICS_PVAS_INTF_ADDR_LIST", " ".join(interfaces))
    pv_client.init(pva=str(instance.params.get("link_protocol", "ca")) == "pva")
    common = dict(instance.params)
    devices = [{**common, **dict(d.params), "name": d.name or instance.iocname} for d in instance.devices]
    seq, control, names = build(common, devices)
    if control not in [d["name"] for d in devices]:
        raise ValueError("add a control device (control: true), e.g. {name: TRJ, control: true}")
    configs = {role: yaml.safe_load(path.read_text()) or {} for role, path in CONFIGS.items()}
    tasks = []
    for device, params in zip(instance.devices, devices):
        name = params["name"]
        role = "control" if name == control else "stripline"
        driver = ControlDriver(seq) if role == "control" else StriplineDriver(seq, name)
        spec = PluginSpec.from_config(config=configs[role], parameters_override=params, default_prefix=name.upper())
        task = DeviceIOC(name=name, plugin_spec=spec, device=device, driver=driver, role=role)
        task.pv_prefix = device.prefix.rstrip(":")
        task.build_pvs()
        tasks.append(task)
        log.info("%s %s: prefix %s", role, name, device.prefix)
    log.info("%d striplines, %s", len(names), "simulated" if seq.simulated else "live")
    builder.LoadDatabase()
    softioc.iocInit(asyncio_dispatcher.AsyncioDispatcher())

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    seq.start()
    for task in tasks:
        task.initialize()
        task.start()
    stop.wait()
    for task in tasks:
        task.stop()
    seq.stop()
    pv_client.close()
    return 0
