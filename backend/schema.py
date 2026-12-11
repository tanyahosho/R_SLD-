"""Pydantic models for the SLD JSON (single source of truth) and config loading."""
from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CONFIG_DIR = Path(__file__).parent / "config"


@lru_cache(maxsize=None)
def load_config(name: str) -> dict[str, Any]:
    """Load a yaml file from config/ (cached)."""
    with open(CONFIG_DIR / f"{name}.yaml", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def options() -> dict[str, Any]:
    return load_config("options")


def templates() -> dict[str, Any]:
    return load_config("section_templates")


def rules() -> dict[str, Any]:
    return load_config("bom_rules")


def enum_values(key: str) -> list[Any]:
    """Allowed values for an options.yaml enum (list of {value,label} or plain list)."""
    items = options()[key]
    return [i["value"] if isinstance(i, dict) else i for i in items]


def is_open_enum(key: str) -> bool:
    """True when the user may type a value that is not in the chip list."""
    return key in (options().get("open_enums") or [])


def clean_custom(text: Any) -> str:
    """'switch disconnector ' -> 'SWITCH_DISCONNECTOR' (how typed enum values are stored)."""
    return re.sub(r"[^A-Z0-9]+", "_", str(text).strip().upper()).strip("_")[:30]


def _check(value: Any, key: str, field: str) -> Any:
    allowed = enum_values(key)
    if value not in allowed and is_open_enum(key) and isinstance(value, str) and clean_custom(value):
        return clean_custom(value)
    if value not in allowed:
        raise ValueError(f"{field} '{value}' is not allowed. Allowed: {', '.join(map(str, allowed))}")
    return value


CT_RATIO_RE = re.compile(r"^(\d+)/(1|5)A$")


def ct_primary(ct_ratio: str) -> int:
    """'800/5A' -> 800."""
    m = CT_RATIO_RE.match(ct_ratio)
    return int(m.group(1)) if m else 0


def check_extras(v: list[str]) -> list[str]:
    """Feeder / motor extras: allowed values only, in a fixed order, no repeats."""
    allowed = enum_values("feeder_extras")
    bad = [x for x in v if x not in allowed]
    if bad:
        raise ValueError(f"Feeder extra '{bad[0]}' is not allowed. Allowed: {', '.join(allowed)}")
    return [x for x in allowed if x in v]


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Project(_Base):
    name: str = "Untitled Panel"
    drawing_no: str = ""
    date: str = Field(default_factory=lambda: date.today().isoformat())


class Page(_Base):
    size: str = "A4"
    orientation: str = "landscape"

    @field_validator("size")
    @classmethod
    def _size(cls, v: str) -> str:
        return _check(v, "page_sizes", "Page size")

    @field_validator("orientation")
    @classmethod
    def _orient(cls, v: str) -> str:
        return _check(v, "orientations", "Orientation")


class Supply(_Base):
    source: str = "TRANSFORMER"
    voltage: str = "415V_3PH"

    @field_validator("source")
    @classmethod
    def _src(cls, v: str) -> str:
        return _check(v, "supply_sources", "Supply source")

    @field_validator("voltage")
    @classmethod
    def _volt(cls, v: str) -> str:
        return _check(v, "voltages", "Voltage")


class BusbarSection(_Base):
    id: str
    rating_a: int = Field(gt=0)
    material: str = "CU"
    neutral: str = "HALF"

    @field_validator("material")
    @classmethod
    def _mat(cls, v: str) -> str:
        return _check(v, "materials", "Busbar material")

    @field_validator("neutral")
    @classmethod
    def _neu(cls, v: str) -> str:
        return _check(v, "neutral_sizes", "Neutral")


class _Poles(_Base):
    @field_validator("poles", check_fields=False)
    @classmethod
    def _poles(cls, v: int) -> int:
        return _check(v, "poles", "Poles")


class _Trip(BaseModel):
    """Breaker trip setting AT; None means the same as the frame rating AF."""

    @property
    def trip(self) -> int:
        return self.trip_a or self.rating_a  # type: ignore[attr-defined]


class IncomerParams(_Poles, _Trip):
    breaker: str = "ACB"
    rating_a: int = Field(gt=0)
    trip_a: int | None = Field(default=None, gt=0)
    poles: int = 4
    ct_ratio: str = ""
    mfm: bool = True
    av_meters: bool = True
    lamps: bool = True
    spd: bool = True
    protection: bool = True        # protection CT + IDMTL O/C + DTL E/F relays + S/T + T/L
    elr: bool = False              # earth leakage: ZCT + ELR + shunt trip (sub-board incomers)
    dm_link: str = "EMS"           # the digital meter reports to EMS or BMS
    pole_text: str = ""            # "" = as components.yaml says; "4P" / "TPN" when the source writes it

    @field_validator("breaker")
    @classmethod
    def _brk(cls, v: str) -> str:
        return _check(v, "incomer_breakers", "Incomer breaker")

    @field_validator("dm_link")
    @classmethod
    def _link(cls, v: str) -> str:
        v = (v or "EMS").upper()
        if v not in ("EMS", "BMS"):
            raise ValueError(f"Meter link '{v}' is not allowed. Allowed: EMS, BMS")
        return v

    @field_validator("pole_text")
    @classmethod
    def _pole_text(cls, v: str) -> str:
        v = (v or "").upper()
        if v not in ("", "4P", "TPN"):
            raise ValueError(f"Pole text '{v}' is not allowed. Allowed: 4P, TPN")
        return v

    @model_validator(mode="after")
    def _ct(self) -> "IncomerParams":
        if not self.ct_ratio:
            self.ct_ratio = f"{self.rating_a}/{rules()['ct_secondary']}"
        if not CT_RATIO_RE.match(self.ct_ratio):
            raise ValueError(f"CT ratio '{self.ct_ratio}' is not in the right format (for example 800/5A)")
        return self


class MeteringParams(_Base):
    mfm: bool = True
    ammeter: bool = False
    voltmeter: bool = False
    ct_ratio: str = "800/5A"

    @field_validator("ct_ratio")
    @classmethod
    def _ct(cls, v: str) -> str:
        if not CT_RATIO_RE.match(v):
            raise ValueError(f"CT ratio '{v}' is not in the right format (for example 800/5A)")
        return v


class BusCouplerParams(_Poles, _Trip):
    breaker: str = "ACB"
    rating_a: int = Field(gt=0)
    trip_a: int | None = Field(default=None, gt=0)
    poles: int = 4

    @field_validator("breaker")
    @classmethod
    def _brk(cls, v: str) -> str:
        return _check(v, "bus_coupler_breakers", "Bus coupler breaker")


class Feeder(_Poles, _Trip):
    id: str
    type: str
    rating_a: int = Field(gt=0)
    trip_a: int | None = Field(default=None, gt=0)
    poles: int = 4
    load_name: str = "Spare"
    load_type: str = "LOAD"
    extras: list[str] = Field(default_factory=list)

    @field_validator("load_type")
    @classmethod
    def _end(cls, v: str) -> str:
        return _check(v, "feeder_ends", "Feeder end")

    @field_validator("type")
    @classmethod
    def _type(cls, v: str) -> str:
        return _check(v, "feeder_types", "Feeder type")

    @field_validator("extras")
    @classmethod
    def _extras(cls, v: list[str]) -> list[str]:
        return check_extras(v)


def pole_label(poles: int, device: str = "", style: str | None = None) -> str:
    """Reference drawing style: 1 SPN, 2 DP, 3 TP, 4 TPN (4P where components.yaml says pole_style: 4p,
    e.g. ACBs and isolators)."""
    import registry
    if poles == 4 and (style or (registry.pole_style(device) if device else "tpn")) == "4p":
        return "4P"
    return {1: "SPN", 2: "DP", 3: "TP", 4: "TPN"}.get(poles, f"{poles}P")


class Motor(_Base):
    id: str
    kw: float = Field(gt=0)
    starter: str = "AUTO"
    load_name: str = "Motor"
    extras: list[str] = Field(default_factory=list)

    @field_validator("extras")
    @classmethod
    def _extras(cls, v: list[str]) -> list[str]:
        return check_extras(v)

    @field_validator("starter")
    @classmethod
    def _starter(cls, v: str) -> str:
        return _check(v, "starters", "Starter")


class OtherParams(_Base):
    """Other section (iSLD): enclosure choices + busduct header. The rest is derived (other.py)."""
    wp_normal: str = "NORMAL"
    enclosure_type: str = "AUTO"
    header: bool = False
    header_csa: int = Field(default=0, ge=0)
    header_qty: int = Field(default=0, ge=0)
    header_desc: str = ""

    @field_validator("wp_normal")
    @classmethod
    def _wp(cls, v: str) -> str:
        return _check(v, "enclosure_wp", "Enclosure (normal / weatherproof)")

    @field_validator("enclosure_type")
    @classmethod
    def _etype(cls, v: str) -> str:
        return _check(v, "enclosure_types", "Enclosure type")


PARAMS_BY_TYPE: dict[str, type[BaseModel] | None] = {
    "OTHER": OtherParams,
    "INCOMER": IncomerParams,
    "METERING": MeteringParams,
    "BUS_COUPLER": BusCouplerParams,
    "OUTGOING": None,
    "MOTOR_FEEDER": None,
}


class Section(_Base):
    id: str
    type: str
    name: str = ""
    busbar_section: str = "BS1"
    params: IncomerParams | MeteringParams | BusCouplerParams | OtherParams | None = None
    feeders: list[Feeder] = Field(default_factory=list)
    motors: list[Motor] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _typed_params(cls, data: Any) -> Any:
        """Parse `params` with the model that matches the section type."""
        if not isinstance(data, dict):
            return data
        stype = data.get("type")
        _check(stype, "section_types", "Section type")
        model = PARAMS_BY_TYPE[stype]
        raw = data.get("params")
        data = dict(data)
        if model is None:
            data["params"] = None
        else:
            if isinstance(raw, BaseModel):
                raw = raw.model_dump()
            merged = {**_template_defaults(stype), **(raw or {})}
            data["params"] = model.model_validate(merged)
        if not data.get("name"):
            data["name"] = templates()[stype]["default_name"]
        return data


def _template_defaults(stype: str) -> dict[str, Any]:
    d = dict(templates()[stype].get("defaults") or {})
    # "{rating_a}/5A" style defaults are filled by the params model itself
    return {k: v for k, v in d.items() if not (isinstance(v, str) and "{" in v)}


class SLD(_Base):
    project: Project = Field(default_factory=Project)
    page: Page = Field(default_factory=Page)
    supply: Supply = Field(default_factory=Supply)
    busbar_sections: list[BusbarSection]
    sections: list[Section]

    @model_validator(mode="after")
    def _refs(self) -> "SLD":
        bs_ids = [b.id for b in self.busbar_sections]
        if len(set(bs_ids)) != len(bs_ids):
            raise ValueError("Busbar section IDs are repeated")
        if not 1 <= len(bs_ids) <= 2:
            raise ValueError("There can be only 1 or 2 busbar sections")
        sec_ids = [s.id for s in self.sections]
        if len(set(sec_ids)) != len(sec_ids):
            raise ValueError("Section IDs are repeated")
        dev_ids = [d.id for s in self.sections for d in [*s.feeders, *s.motors]]
        if len(set(dev_ids)) != len(dev_ids):
            raise ValueError("Feeder/motor IDs are repeated")
        for s in self.sections:
            if s.busbar_section not in bs_ids:
                raise ValueError(f"Section {s.id} uses busbar '{s.busbar_section}', which does not exist")
        return self


def new_drawing_no(seq: int = 1) -> str:
    """OL-YYYYMMDD-001."""
    prefix = options()["drawing"]["drawing_no_prefix"]
    return f"{prefix}-{date.today():%Y%m%d}-{seq:03d}"
