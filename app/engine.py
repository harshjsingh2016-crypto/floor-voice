"""Rules for the factory floor agent: sequence, pace and delivery dates.

Everything here is plain arithmetic on the session's mock data. The voice model
never decides a number or a ranking: it calls a tool, the tool calls these
functions, and the model speaks the result.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

STAGES = ("cutting", "sewing", "packing", "dispatch")
ADVISED_STAGES = ("cutting", "sewing")  # stages with sequence and pace advice
FINISH_DAYS = 4  # finishing, packing and transit after the last piece is sewn
HORIZON_DAYS = 180

STAGE_WORDS = {
    "cutting": ("cut", "cutting", "katai", "kataai", "cutting done"),
    "sewing": ("sew", "sewing", "sewn", "stitch", "stitching", "silai", "silaai"),
    "packing": ("pack", "packing", "packed", "finishing"),
    "dispatch": ("dispatch", "dispatched", "shipped", "shipping", "despatch"),
}

# Spoken Hindi colour words the model may pass through untranslated.
COLOUR_WORDS = {
    "kala": "black", "kaala": "black", "kali": "black", "neela": "blue", "nila": "blue",
    "lal": "red", "laal": "red", "hara": "olive", "safed": "white", "grey": "grey",
    "gray": "grey", "navy": "navy", "maroon": "wine",
}


@dataclass
class Line:
    """One order line: a purchase order, style and colour."""

    key: str
    po: str
    style: str
    colour: str
    order_qty: int
    committed: date            # delivery date promised to the brand
    fabric_ok: int             # pieces the accepted in-house fabric can make
    fabric_eta: date | None    # when the rest of the fabric arrives
    cut: int = 0
    sewn: int = 0
    packed: int = 0
    dispatched: int = 0
    stock: int = 0             # brand's sellable stock today
    ros_m0: float = 1.0        # units sold per day assumed when the order was placed
    ros_now: float = 1.0       # units sold per day now
    m0_rank: int = 0           # position in the plan made when the order was placed

    @property
    def name(self) -> str:
        return f"PO {self.po} {self.style}, {self.colour}"

    @property
    def fabric_to_cut(self) -> int:
        return max(0, min(self.fabric_ok, self.order_qty) - self.cut)

    @property
    def panels_ready(self) -> int:
        return max(0, self.cut - self.sewn)

    @property
    def cover_days(self) -> float:
        return self.stock / self.ros_now if self.ros_now > 0 else 999.0

    @property
    def demand_shift_pct(self) -> int:
        return round((self.ros_now / self.ros_m0 - 1) * 100) if self.ros_m0 else 0

    def available(self, stage: str) -> int:
        """Pieces that can be worked at this stage right now."""
        if stage == "cutting":
            return self.fabric_to_cut
        if stage == "sewing":
            return self.panels_ready
        if stage == "packing":
            return max(0, self.sewn - self.packed)
        return max(0, self.packed - self.dispatched)

    def done(self, stage: str) -> int:
        return {"cutting": self.cut, "sewing": self.sewn, "packing": self.packed,
                "dispatch": self.dispatched}[stage]

    def add(self, stage: str, qty: int) -> None:
        if stage == "cutting":
            self.cut += qty
        elif stage == "sewing":
            self.sewn += qty
        elif stage == "packing":
            self.packed += qty
        else:
            self.dispatched += qty


@dataclass
class DayTotal:
    """One day's output at a stage, from the floor's past entries."""

    day: date
    stage: str
    qty: int
    in_sequence_qty: int


@dataclass
class Entry:
    day: date
    stage: str
    key: str
    qty: int
    followed: bool


@dataclass
class Issue:
    id: int
    key: str
    kind: str
    detail: str
    affected_pcs: int
    resolve_on: date | None
    blocks: str | None  # stage it stops, if any
    status: str = "open"


@dataclass
class Approval:
    id: int
    key: str
    text: str
    old_date: date
    new_date: date
    status: str = "pending"  # pending, approved, rejected


@dataclass
class State:
    today: date
    lines: dict[str, Line]
    targets: dict[str, int]              # management's fixed daily target per stage
    history: list[DayTotal] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)   # logged in this session
    issues: list[Issue] = field(default_factory=list)
    approvals: list[Approval] = field(default_factory=list)
    factory: str = ""
    floor_manager: str = ""


# ---------------------------------------------------------------- formatting

def fmt_date(d: date | None) -> str:
    return f"{d.day} {d.strftime('%b')}" if d else "not in sight"


def norm_stage(text: str) -> str | None:
    t = (text or "").strip().lower()
    for stage, words in STAGE_WORDS.items():
        if t == stage or t in words or any(w in t.split() for w in words):
            return stage
    return None


# ------------------------------------------------------------------ matching

def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z]+", (text or "").lower())
    return [COLOUR_WORDS.get(w, w) for w in words if w not in ("colour", "color", "ka", "ki", "ke", "wala")]


def _text_match(said: str, actual: str) -> bool:
    said_t, actual_t = _tokens(said), _tokens(actual)
    if not said_t:
        return True
    hits = 0
    for s in said_t:
        if any(s == a or (len(s) > 3 and (s in a or a in s))
               or difflib.SequenceMatcher(None, s, a).ratio() >= 0.8 for a in actual_t):
            hits += 1
    return hits >= max(1, (len(said_t) + 1) // 2)


def match_line(state: State, po: str = "", style: str = "", colour: str = "") -> dict:
    """Find the order line the floor manager means. Never guesses between two."""
    digits = re.sub(r"\D", "", po or "")
    lines = list(state.lines.values())
    if digits:
        by_po = [ln for ln in lines if ln.po == digits]
        if not by_po:
            close = difflib.get_close_matches(digits, sorted({ln.po for ln in lines}), n=3, cutoff=0.5)
            return {"status": "not_found", "said_po": digits, "known_pos": close or sorted({ln.po for ln in lines})}
        lines = by_po
    found = [ln for ln in lines if _text_match(colour, ln.colour) and _text_match(style, ln.style)]
    if not found and digits:
        return {"status": "ambiguous", "options": lines,
                "why": "the style or colour does not match this order"}
    if not found:
        return {"status": "not_found", "said_po": "", "known_pos": sorted({ln.po for ln in state.lines.values()})}
    if len(found) > 1:
        return {"status": "ambiguous", "options": found, "why": "more than one order line fits"}
    return {"status": "ok", "line": found[0]}


# ------------------------------------------------------------------ sequence

def is_blocked(state: State, line: Line, stage: str, on: date) -> Issue | None:
    for issue in state.issues:
        if issue.key == line.key and issue.blocks == stage and issue.status == "open":
            if issue.resolve_on is None or issue.resolve_on > on:
                return issue
    return None


def priority(line: Line) -> tuple:
    """Lowest stock cover first; the earlier promised date breaks a tie."""
    return (round(line.cover_days, 1), line.committed, line.key)


def queue(state: State, stage: str) -> list[Line]:
    """Order lines that can be worked at this stage now, most urgent first."""
    ready = [ln for ln in state.lines.values()
             if ln.available(stage) > 0 and not is_blocked(state, ln, stage, state.today)]
    return sorted(ready, key=priority)


def waiting(state: State, stage: str) -> list[tuple[Line, str]]:
    """Order lines with work left at this stage that cannot be worked yet, and why."""
    out = []
    for ln in sorted(state.lines.values(), key=priority):
        left = ln.order_qty - ln.done(stage)
        if left <= 0:
            continue
        issue = is_blocked(state, ln, stage, state.today)
        if issue:
            out.append((ln, f"{issue.kind}, clears {fmt_date(issue.resolve_on)}"))
        elif ln.available(stage) == 0:
            if stage == "cutting":
                out.append((ln, f"fabric due {fmt_date(ln.fabric_eta)}"))
            elif stage == "sewing":
                out.append((ln, "no cut panels ready"))
    return out


def reason(line: Line, stage: str) -> str:
    shift = line.demand_shift_pct
    if shift >= 10:
        selling = f"selling {shift}% faster than planned"
    elif shift <= -10:
        selling = f"selling {abs(shift)}% slower than planned"
    else:
        selling = "selling as planned"
    unit = "fabric in-house for" if stage == "cutting" else "cut panels ready:"
    return f"{line.cover_days:.0f} days of stock left, {selling}, {unit} {line.available(stage):,} pcs"


def sequence_check(state: State, line: Line, stage: str) -> dict:
    """Was this the line the sequence advised? Lines already worked today do not count against it."""
    if stage not in ADVISED_STAGES:
        return {"followed": True, "ahead": []}
    worked = {e.key for e in state.entries if e.day == state.today and e.stage == stage}
    ahead = []
    for ln in queue(state, stage):
        if ln.key == line.key:
            break
        if ln.key not in worked:
            ahead.append(ln)
    return {"followed": not ahead, "ahead": ahead}


# ---------------------------------------------------------------------- pace

def days_in_month(d: date) -> int:
    nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return (nxt - timedelta(days=1)).day


def month_days(state: State, stage: str) -> list[DayTotal]:
    return [h for h in state.history if h.stage == stage]


def today_total(state: State, stage: str) -> int:
    return sum(e.qty for e in state.entries if e.day == state.today and e.stage == stage)


def pace(state: State, stage: str) -> dict:
    """Today's output against two targets: the fixed one, and the catch-up one."""
    target = state.targets[stage]
    done_today = today_total(state, stage)
    past = month_days(state, stage)
    plan_days = len(past) + (days_in_month(state.today) - state.today.day) + 1
    month_plan = target * plan_days
    done_month = sum(h.qty for h in past) + done_today
    days_left = days_in_month(state.today) - state.today.day
    backlog = max(0, target * (len(past) + 1) - done_month)
    catch_up = round((month_plan - done_month) / days_left / 10) * 10 if days_left > 0 else target
    return {
        "stage": stage,
        "today": done_today,
        "target": target,
        "gap": done_today - target,
        "met": done_today >= target,
        "backlog": backlog,
        "catch_up": max(catch_up, 0),
        "days_left": days_left,
    }


def recent_pace(state: State, stage: str, days: int = 6) -> int:
    """Average daily output over the last few logged days: what the floor really does."""
    past = sorted(month_days(state, stage), key=lambda h: h.day)[-days:]
    return round(sum(h.qty for h in past) / len(past)) if past else state.targets[stage]


def performance(state: State) -> dict:
    out = {}
    for stage in ADVISED_STAGES:
        past = month_days(state, stage)
        now = [e for e in state.entries if e.day == state.today and e.stage == stage]
        qty = sum(h.qty for h in past) + sum(e.qty for e in now)
        in_seq = sum(h.in_sequence_qty for h in past) + sum(e.qty for e in now if e.followed)
        days = len(past) + (1 if now else 0)
        target = state.targets[stage]
        day_totals = [h.qty for h in past] + ([sum(e.qty for e in now)] if now else [])
        out[stage] = {
            "days": days,
            "output": qty,
            "target_output": target * days,
            "pace_pct": round(100 * qty / (target * days)) if days else 0,
            "avg_per_day": round(qty / days) if days else 0,
            "target_per_day": target,
            "days_on_target": sum(1 for q in day_totals if q >= target),
            "sequence_pct": round(100 * in_seq / qty) if qty else 0,
        }
    return out


# ---------------------------------------------------------- delivery dates

def project(state: State) -> dict[str, dict]:
    """Projected delivery date for every order line.

    Runs the floor forward a day at a time at its recent actual pace, working
    the advised sequence. A stage with entries logged today has used today.
    """
    sim = {k: [ln.cut, ln.sewn, ln.fabric_ok] for k, ln in state.lines.items()}
    cap = {s: recent_pace(state, s) for s in ADVISED_STAGES}
    closed = {s: today_total(state, s) > 0 for s in ADVISED_STAGES}
    order = sorted(state.lines.values(), key=priority)
    sew_done: dict[str, date] = {k: state.today for k, ln in state.lines.items() if ln.sewn >= ln.order_qty}

    for offset in range(HORIZON_DAYS):
        day = state.today + timedelta(days=offset)
        for ln in order:  # fabric arrivals
            if ln.fabric_eta and day >= ln.fabric_eta:
                sim[ln.key][2] = ln.order_qty
        panels_at_start = {k: v[0] - v[1] for k, v in sim.items()}
        if not (offset == 0 and closed["cutting"]):
            left = cap["cutting"]
            for ln in order:
                if left <= 0:
                    break
                if is_blocked(state, ln, "cutting", day):
                    continue
                q = min(left, max(0, min(sim[ln.key][2], ln.order_qty) - sim[ln.key][0]))
                sim[ln.key][0] += q
                left -= q
        if not (offset == 0 and closed["sewing"]):
            left = cap["sewing"]
            for ln in order:
                if left <= 0:
                    break
                if is_blocked(state, ln, "sewing", day):
                    continue
                q = min(left, max(0, panels_at_start[ln.key]))
                sim[ln.key][1] += q
                left -= q
                if q and sim[ln.key][1] >= ln.order_qty:
                    sew_done[ln.key] = day
        if len(sew_done) == len(state.lines):
            break

    out = {}
    for k, ln in state.lines.items():
        done = sew_done.get(k)
        delivery = done + timedelta(days=FINISH_DAYS) if done else None
        slip = (delivery - ln.committed).days if delivery else None
        out[k] = {"delivery": delivery, "committed": ln.committed, "slip_days": slip,
                  "late": slip is None or slip > 0}
    return out


# ------------------------------------------------------------------ updates

def validate(state: State, line: Line, stage: str, qty: int) -> str | None:
    """Return why an entry cannot be saved, or None if it can."""
    if qty <= 0:
        return "The quantity must be more than zero."
    left = line.order_qty - line.done(stage)
    if left <= 0:
        return f"{stage.capitalize()} is already complete for {line.name}."
    issue = is_blocked(state, line, stage, state.today)
    if issue:
        return f"{line.name} is on hold for {stage}: {issue.kind}, clears {fmt_date(issue.resolve_on)}."
    avail = line.available(stage)
    if qty > avail:
        source = {"cutting": "fabric in-house covers", "sewing": "cut panels ready are",
                  "packing": "sewn pieces waiting to pack are", "dispatch": "packed pieces waiting are"}[stage]
        return f"{qty:,} is more than can be {_past(stage)}: {source} only {avail:,} pcs for {line.name}."
    return None


def _past(stage: str) -> str:
    return {"cutting": "cut", "sewing": "sewn", "packing": "packed", "dispatch": "dispatched"}[stage]


def apply_update(state: State, line: Line, stage: str, qty: int) -> Entry:
    followed = sequence_check(state, line, stage)["followed"]
    line.add(stage, qty)
    entry = Entry(state.today, stage, line.key, qty, followed)
    state.entries.append(entry)
    return entry
