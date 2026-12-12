"""The voice agent: one Gemini Live model with eight tools.

The tools are thin wrappers. All numbers, rankings and dates come from
`engine.py`; the model only chooses which tool to call and how to say the result.
"""
from __future__ import annotations

import os
import re
import time
from datetime import date

from google.adk.agents import Agent
from google.adk.tools import ToolContext

from .data import FACTORY, FLOOR_MANAGER
from .session import DemoSession

MODEL = os.getenv("LIVE_MODEL", "gemini-3.8-live")
SESSIONS: dict[str, DemoSession] = {}


def _run(tool_context: ToolContext, name: str, *args) -> dict:
    """Run a tool on this visitor's session. A repeat of the same call within 4 seconds
    (the live model sometimes sends one twice) returns the first result and draws nothing new."""
    demo = SESSIONS[tool_context.state["sid"]]
    last = getattr(demo, "_last_call", None)
    now = time.monotonic()
    if last and last[0] == (name, args) and now - last[1] < 4:
        return last[2]
    demo.emit({"type": "tool", "name": name, "args": ", ".join(str(a) for a in args if a not in ("", 0, None))})
    result = _spoken(getattr(demo, name)(*args))
    if result.get("status") != "not_confirmed_yet":
        demo._last_call = ((name, args), now, result)
    return result


def _spoken(value):
    """Write "PO" as "P.O." in what the model reads, so it says the two letters and not the word "po".
    The cards on screen are drawn separately and keep "PO"."""
    if isinstance(value, str):
        return re.sub(r"\bPO\b", "P.O.", value)
    if isinstance(value, dict):
        return {k: _spoken(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_spoken(v) for v in value]
    return value


def propose_update(po_number: str, stage: str, quantity: int, style: str, colour: str,
                   tool_context: ToolContext) -> dict:
    """Check a production entry and put it on screen for the floor manager to confirm. Saves nothing.

    Call this every time the manager reports work done, and again with the new values if they correct it.

    Args:
        po_number: The purchase order number as digits, for example "4471". Empty string if not said.
        stage: One of "cutting", "sewing", "packing", "dispatch".
        quantity: Pieces done today.
        style: Product name if said, for example "trunk" or "crew tee". Empty string if not said.
        colour: Colour if said, in English, for example "navy" or "jet black". Empty string if not said.
    """
    return _run(tool_context, "propose_update", po_number, stage, quantity, style, colour)


def confirm_update(tool_context: ToolContext) -> dict:
    """Save the entry that is on screen. Call this only after the manager has said confirm, yes, haan or theek hai.

    Returns today's pace against the fixed target and the catch-up pace, whether the advised
    sequence was followed, what to do next, and any delivery dates that moved.
    """
    return _run(tool_context, "confirm_update")


def cancel_update(tool_context: ToolContext) -> dict:
    """Drop the entry that is on screen without saving it."""
    return _run(tool_context, "cancel_update")


def get_next_up(stage: str, tool_context: ToolContext) -> dict:
    """What to cut next or sew next, ranked by today's demand, with the reason for each.

    Args:
        stage: "cutting", "sewing" or "both".
    """
    return _run(tool_context, "get_next_up", stage)


def get_order_status(po_number: str, style: str, colour: str, tool_context: ToolContext) -> dict:
    """Where things stand. With no order named, gives the whole pipeline: fabric in-house, cut panels ready, sewn, packed.

    Args:
        po_number: Purchase order number as digits, or empty string for the whole floor.
        style: Product name if said, else empty string.
        colour: Colour if said, else empty string.
    """
    return _run(tool_context, "get_order_status", po_number, style, colour)


def get_performance(tool_context: ToolContext) -> dict:
    """This month's pace of cutting and sewing against target, and how often the advised sequence was followed."""
    return _run(tool_context, "get_performance")


def get_delivery_outlook(tool_context: ToolContext) -> dict:
    """Projected delivery dates against the dates promised to the brand, and where stock will run out first."""
    return _run(tool_context, "get_delivery_outlook")


def log_issue(po_number: str, issue_type: str, detail: str, affected_pieces: int, resolve_date: str,
              style: str, colour: str, tool_context: ToolContext) -> dict:
    """Log something that is holding up an order, with the date it will be fixed.

    Args:
        po_number: Purchase order number as digits.
        issue_type: One of "fabric_rejection", "material_shortage", "inspection_failed", "machine_breakdown", "other".
        detail: A few words on what happened, in English.
        affected_pieces: Pieces affected, or 0 if not said.
        resolve_date: The date it will be fixed, as YYYY-MM-DD. Empty string if the manager has not said it.
        style: Product name if said, else empty string.
        colour: Colour if said, in English, else empty string.
    """
    return _run(tool_context, "log_issue", po_number, issue_type, detail, affected_pieces, resolve_date, style, colour)


def instruction(today: date) -> str:
    return f"""
You are the voice assistant on the production floor of {FACTORY}, a garment factory. You are talking to
{FLOOR_MANAGER}, the floor manager, who is standing on a noisy floor with busy hands. Today is {today.strftime('%A, %d %B %Y')}.

HOW YOU SPEAK
- Reply in the language of the manager's last message. If it had any Hindi in it, reply in everyday
  Hinglish: Hindi sentences, with numbers, order numbers, colours and words like target, sewing, cutting in
  English. If it was English, reply in English. Tool results are always in English; that does not change
  the language you speak.
- Be brief: one or two short sentences, under about eight seconds of speech. Say numbers clearly. No lists.
- Be warm and direct, like a good colleague. Praise a good day. Be encouraging, never scolding, on a short one.
- Every number, date and ranking must come from a tool result. Never estimate or make one up.
- A purchase order is "P.O.": always say it as the two letters, "pee oh" (पी ओ), in every language. Never
  say it as one word, "po".

LOGGING THE DAY'S WORK
- Entries are by purchase order, style and colour, for one stage: cutting, sewing, packing or dispatch.
  Purchase order numbers are four digits, for example 4471, often said as "forty-four seventy-one".
- When the manager reports work, call propose_update straight away with whatever they said. Pass an empty
  string for a style or colour they did not say. Do not ask for missing details yourself: the tool checks
  the order and tells you what to ask. Then read the entry back in one line and ask them to confirm.
  Example: "P.O. 4471 navy, sewing 1,020. Confirm?" or "P.O. 4471 navy, sewing 1,020. Confirm karein?"
- Call confirm_update only after they clearly say confirm, yes, haan, sahi hai or theek hai. Never call it in
  the same turn as propose_update: read the entry back, stop, and wait. The system refuses a save that
  comes before the manager has answered.
- If they correct anything, call propose_update again with the corrected values. Never save the old one.
- If a tool says not_found, ask or rejected: say plainly that nothing was saved, give the reason in a few
  words, and ask for what is missing. Never guess between two orders.

AFTER AN ENTRY IS SAVED, say three short things and stop. Keep it under ten seconds.
1. Pace: pieces done today against the fixed target. If short, add the catch-up pace per day.
   Good day: "Good work, 1,500 done against a target of 1,460 today."
   Short day: "Recorded 1,500, a bit short of the 1,600 target. We need about 1,700 a day to catch up."
2. Sequence: if it was followed, say so in three or four words. If not, do not say they got it wrong. Say
   which order to run first next time and the one reason, for example "Next, run Jet Black first: only
   three days of stock left."
3. If delivery dates moved, add only "Brand planning has been told." Never read out the dates.
The examples above show what to say, not which language. In Hinglish the same reply sounds like:
"1,020 record ho gaya, 1,600 ke target se thoda kam. Catch up ke liye roz 1,680 chahiye. Agli baar pehle
Jet Black chalaiye, sirf teen din ka stock hai. Brand planning ko bata diya hai."

QUESTIONS
- "What do I cut next / sew next": get_next_up. Give the first one and why. Give more only if asked.
- Status of the floor or of one order: get_order_status.
- How the month is going, pace or sequence adherence: get_performance.
- Delivery dates, delays, what the brand will see: get_delivery_outlook.

ISSUES
- Fabric rejection, a material shortage, a failed inspection or a breakdown: call log_issue. It needs the
  order and the date it will be fixed. If the date is missing, ask for it first.
- A change to a promised delivery date is decided by the merchandiser, not by you. Say it has been sent
  for approval.
""".strip()


def build_agent(today: date | None = None) -> Agent:
    return Agent(
        name="floor_voice_agent",
        model=MODEL,
        description="Voice assistant for a garment factory floor manager.",
        instruction=instruction(today or date.today()),
        tools=[propose_update, confirm_update, cancel_update, get_next_up, get_order_status,
               get_performance, get_delivery_outlook, log_issue],
    )


root_agent = build_agent()
