"""The probe models the app knows (#114): how each connects, what it reports, and how well it has been tried.

One row per model. A new model is one entry here (plus its decoder), not a change to a screen. `tested` is the
honest part: it says what has actually been done with it, so the probes page can say so.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

REAL_COOKS = "real cooks"         # read in cooks by a person, readings logged
DECODER_ONLY = "decoder only"     # decodes in recordings or on the bench, not yet used in a cook
UNTESTED = "untested"


@dataclass(frozen=True)
class DeviceModel:
    transport: str                # "rtl_433" now; "ble" for Bluetooth later
    model: str                    # what the receiver calls it (rtl_433's `model`)
    name: str                     # what people call it
    band: str                     # "433.92 MHz"
    probes: int
    battery_reported: bool        # does it say how full its battery is? (the ThermoPro radio probes do not)
    tested: str
    note: str = ""


MODELS: tuple[DeviceModel, ...] = (
    DeviceModel("rtl_433", "Thermopro-TP12", "ThermoPro TP-08S", "433.92 MHz", 2, False, REAL_COOKS,
                "Two meat probes. Decoded by rtl_433 as the TP12. The id changes when the battery does."),
    DeviceModel("rtl_433", "Thermopro-TP11", "ThermoPro TP-07S", "433.92 MHz", 1, False, REAL_COOKS,
                "One probe, used for oven air. Decoded as the TP11. The id changes when the battery does."),
)


def lookup(transport: str, model: str) -> DeviceModel | None:
    return next((m for m in MODELS if m.transport == transport and m.model == model), None)


def catalog() -> list[dict]:
    return [asdict(m) for m in MODELS]
