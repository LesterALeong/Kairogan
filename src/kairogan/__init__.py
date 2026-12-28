"""Small, deterministic checks for claimed account gains."""

from dataclasses import dataclass
from typing import Literal


__all__ = ["GainCheck", "verify_gain"]

GainStatus = Literal["supported", "contradicted", "insufficient"]


@dataclass(frozen=True)
class GainCheck:
    """Result of comparing a claimed gain with a balance and cash-flow record."""

    status: GainStatus
    calculated: int | None
    claimed: int


def _require_int(name: str, value: object) -> int:
    if type(value) is not int:
        raise TypeError(f"{name} must be an exact int")
    return value


def verify_gain(
    *, opening: int, closing: int, net_flow: int | None, claimed: int
) -> GainCheck:
    """Check a claimed signed gain in integer minor units.

    The calculated gain is ``closing - opening - net_flow``.  A missing net
    flow prevents the calculation and produces an insufficient result.
    """

    opening = _require_int("opening", opening)
    closing = _require_int("closing", closing)
    claimed = _require_int("claimed", claimed)
    if net_flow is not None:
        net_flow = _require_int("net_flow", net_flow)

    if net_flow is None:
        return GainCheck(status="insufficient", calculated=None, claimed=claimed)

    calculated = closing - opening - net_flow
    status: GainStatus = "supported" if calculated == claimed else "contradicted"
    return GainCheck(status=status, calculated=calculated, claimed=claimed)
