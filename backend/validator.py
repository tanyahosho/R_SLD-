"""Engineering checks on a parsed SLD. Errors block generation, warnings don't."""
from __future__ import annotations

from dataclasses import dataclass, field

from schema import SLD, BusCouplerParams, IncomerParams, ct_primary, rules


@dataclass
class CheckResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _motor_flc(kw: float) -> float:
    return kw * rules()["motor"]["flc_per_kw"]


def validate(sld: SLD) -> CheckResult:
    """Run all engineering checks and return plain-English messages."""
    cfg = rules()["validation"]
    res = CheckResult()
    single_phase = sld.supply.voltage == "230V_1PH"
    busbars = {b.id: b for b in sld.busbar_sections}

    incomers = [s for s in sld.sections if s.type == "INCOMER"]
    couplers = [s for s in sld.sections if s.type == "BUS_COUPLER"]
    loads = [s for s in sld.sections if s.type in ("OUTGOING", "MOTOR_FEEDER")]

    if not incomers:
        res.errors.append("There is no Incoming. Add an Incoming section first.")
    if len(busbars) == 2 and not couplers:
        res.errors.append("There are 2 busbar sections but no bus coupler. Add a Bus Coupler.")
    if len(busbars) == 1 and couplers:
        res.errors.append("A bus coupler needs 2 busbar sections. Set busbar sections to 2 or remove the coupler.")
    for bb_id in busbars:
        if not any(s.busbar_section == bb_id and s.type not in ("BUS_COUPLER", "OTHER") for s in sld.sections):
            res.errors.append(
                f"Busbar {bb_id} has nothing on it. Put at least one section on {bb_id}, "
                "or set busbar sections to 1."
            )
    if not any(s.feeders or s.motors for s in loads):
        res.errors.append("There is no outgoing or motor feeder. Add at least one feeder.")

    # Busbar size must exist in the yaml table (bom_rules.yaml -> busbar.sizes)
    from bom_engine import busbar_size
    for bb in busbars.values():
        try:
            busbar_size(bb.rating_a, bb.material)
        except ValueError:
            res.errors.append(f"Busbar {bb.id}: {bb.rating_a}A {bb.material} is above the largest busbar size "
                              "in bom_rules.yaml (busbar -> sizes). Add a bigger size there or lower the rating.")

    # Trip setting AT can't be above the frame AF
    for s in sld.sections:
        devs = [s.params] if isinstance(s.params, (IncomerParams, BusCouplerParams)) else []
        for d in [*devs, *s.feeders]:
            if d.trip_a and d.trip_a > d.rating_a:
                who = getattr(d, "id", s.id)
                res.errors.append(f"{who}: trip setting {d.trip_a}AT is above the frame {d.rating_a}AF.")

    # Incomer rating per busbar section (largest incomer on that bus)
    inc_rating: dict[str, int] = {}
    for s in incomers:
        p: IncomerParams = s.params  # type: ignore[assignment]
        inc_rating[s.busbar_section] = max(inc_rating.get(s.busbar_section, 0), p.rating_a)
        bb = busbars[s.busbar_section]
        if bb.rating_a < p.rating_a:
            res.errors.append(
                f"{s.id}: busbar {bb.id} ({bb.rating_a}A) is smaller than the Incoming ({p.rating_a}A)."
            )
        if p.breaker == "ACB" and p.rating_a < cfg["acb_min_rating_a"]:
            res.errors.append(
                f"{s.id}: ACBs are not made at {p.rating_a}A. Use an MCCB below {cfg['acb_min_rating_a']}A."
            )
        if single_phase and p.poles > 2:
            res.errors.append(f"{s.id}: a {p.poles}P Incoming cannot be used on a 230V 1Ph supply.")
        if p.breaker == "ISOLATOR":
            res.warnings.append(f"{s.id}: an isolator gives no overload or short-circuit protection. "
                                "Make sure the upstream board protects this panel.")
        if ct_primary(p.ct_ratio) != p.rating_a:
            res.warnings.append(
                f"{s.id}: CT primary ({p.ct_ratio}) does not match the Incoming rating ({p.rating_a}A)."
            )

    # Coupler bus: incomers on either side count; fall back to max incomer
    max_inc = max(inc_rating.values(), default=0)
    for s in couplers:
        p: BusCouplerParams = s.params  # type: ignore[assignment]
        if p.breaker == "ACB" and p.rating_a < cfg["acb_min_rating_a"]:
            res.errors.append(f"{s.id}: ACBs are not made at {p.rating_a}A. Use an MCCB.")
        if single_phase and p.poles > 2:
            res.errors.append(f"{s.id}: a {p.poles}P coupler cannot be used on a 230V 1Ph supply.")

    for bb in busbars.values():
        if bb.id not in inc_rating and max_inc and not couplers:
            res.errors.append(f"Busbar {bb.id} has no Incoming.")

    for s in loads:
        ref = inc_rating.get(s.busbar_section, max_inc)
        for f in s.feeders:
            if ref and f.rating_a > ref:
                res.errors.append(f"{f.id}: feeder {f.rating_a}A is larger than the Incoming ({ref}A).")
            if single_phase and f.poles > 2:
                res.errors.append(f"{f.id}: a {f.poles}P device cannot be used on a 230V 1Ph supply.")
        for m in s.motors:
            dol_max = rules()["motor"]["auto_dol_max_kw"]
            if m.starter == "STAR_DELTA" and m.kw <= dol_max:
                res.warnings.append(f"{m.id}: {m.kw:g} kW is small for Star-Delta. Use DOL "
                                    f"(Star-Delta is for motors above {dol_max:g} kW).")
            flc = _motor_flc(m.kw)
            if ref and flc > ref:
                res.errors.append(f"{m.id}: motor FLC ~{flc:.0f}A is more than the Incoming ({ref}A).")
            if single_phase:
                res.errors.append(f"{m.id}: a 3Ph motor starter will not work on a 230V 1Ph supply.")

    # Sum of outgoing ratings vs incomer, per busbar
    for bb_id, ref in inc_rating.items():
        total = sum(f.rating_a for s in loads if s.busbar_section == bb_id for f in s.feeders)
        if total > cfg["outgoing_sum_factor"] * ref:
            res.warnings.append(
                f"Busbar {bb_id}: outgoing total {total}A is more than "
                f"{cfg['outgoing_sum_factor']}x the Incoming ({ref}A). Check the diversity."
            )

    # Page capacity
    devices = sum(len(s.feeders) + len(s.motors) for s in loads) + sum(1 for s in sld.sections if s.type != "OTHER")
    cap = cfg["devices_per_page"][sld.page.size]
    if devices > cap:
        bigger = [p for p, c in cfg["devices_per_page"].items() if c >= devices]
        hint = f" Use an {bigger[0]} page." if bigger else " The drawing will be split into rows."
        res.warnings.append(f"{devices} items is a lot for an {sld.page.size} page.{hint}")

    return res
