"""Mock data for the demo. Every name, order and number here is invented.

Dates are set relative to today so the demo always looks current. Each
browser session gets its own copy; nothing is written back anywhere.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from .engine import DayTotal, Line, State

FACTORY = "Sunrise Garments, Unit 2"
FLOOR_MANAGER = "Ramesh"
TARGETS = {"cutting": 1800, "sewing": 1600}  # management's fixed daily targets
SEWING_LINES = 8

# po, style, colour, order qty, promised in (days), fabric in-house (pcs), fabric due in (days),
# cut, sewn, packed, dispatched, brand stock, sale rate when ordered, sale rate now
_LINES = [
    ("4471", "Aero Cotton Trunk", "Midnight Navy", 12000, 11, 12000, None, 9600, 6240, 5400, 4800, 2100, 260, 300),
    ("4471", "Aero Cotton Trunk", "Jet Black",      8000, 12,  8000, None, 3200, 1800, 1200,    0,  900, 180, 290),
    ("4502", "Flex Modal Brief",  "Charcoal Grey",  6000,  9,  6000, None, 6000, 4900, 4300, 3600, 3900, 150, 110),
    ("4502", "Flex Modal Brief",  "Wine Red",       4000, 13,  4000, None, 1500,    0,    0,    0,  700,  90, 130),
    ("4519", "Breeze Woven Boxer", "Olive Check",   5000, 24,  3000,    4,  800,    0,    0,    0, 1600, 100,  95),
    ("4533", "Core Crew Tee",     "Steel Blue",     9000, 40,  9000, None,    0,    0,    0,    0, 5200, 200, 140),
    ("4533", "Core Crew Tee",     "Jet Black",      7000, 22,  7000, None,    0,    0,    0,    0, 1300, 160, 240),
    ("4540", "Daily Rib Vest",    "Arctic White",  10000, 38,     0,    7,    0,    0,    0,    0, 6000, 220, 230),
]


def _wobble(n: int, salt: float) -> float:
    """A repeatable number between 0 and 1 for day n."""
    x = math.sin(n * 12.9898 + salt * 78.233) * 43758.5453
    return x - math.floor(x)


def _history(today: date) -> list[DayTotal]:
    """Daily totals from the 1st of the month to yesterday (at least 10 days)."""
    start = today.replace(day=1)
    if (today - start).days < 10:
        start = today - timedelta(days=10)
    out = []
    day = start
    while day < today:
        n = day.toordinal()
        for stage, low, spread, seq_low in (("cutting", 0.88, 0.16, 0.66), ("sewing", 0.86, 0.16, 0.58)):
            qty = round(TARGETS[stage] * (low + spread * _wobble(n, 1 if stage == "cutting" else 2)) / 10) * 10
            in_seq = round(qty * (seq_low + 0.3 * _wobble(n, 3 if stage == "cutting" else 4)))
            out.append(DayTotal(day, stage, qty, in_seq))
        day += timedelta(days=1)
    return out


def seed(today: date | None = None) -> State:
    today = today or date.today()
    lines = {}
    for rank, row in enumerate(_LINES, start=1):
        (po, style, colour, qty, due_in, fabric, fabric_in, cut, sewn, packed, disp, stock, ros0, ros1) = row
        key = f"{po}-{colour.split()[-1].lower()}"
        lines[key] = Line(
            key=key, po=po, style=style, colour=colour, order_qty=qty,
            committed=today + timedelta(days=due_in), fabric_ok=fabric,
            fabric_eta=today + timedelta(days=fabric_in) if fabric_in else None,
            cut=cut, sewn=sewn, packed=packed, dispatched=disp,
            stock=stock, ros_m0=ros0, ros_now=ros1, m0_rank=rank,
        )
    return State(today=today, lines=lines, targets=dict(TARGETS), history=_history(today),
                 factory=FACTORY, floor_manager=FLOOR_MANAGER)
