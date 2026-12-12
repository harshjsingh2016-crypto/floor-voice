"""One visitor's demo session: the mock data, the pending entry, and the screen events.

The agent's tools are thin wrappers over the methods here. Each method returns a
small dict for the model to speak from, and emits cards for the screen.
"""
from __future__ import annotations

import itertools
from datetime import date, datetime, timedelta
from typing import Callable

from . import engine as E
from .data import SEWING_LINES, seed

TOP = 3  # rows shown and spoken from a queue


class DemoSession:
    def __init__(self, today: date | None = None, emit: Callable[[dict], None] | None = None):
        self.state = seed(today)
        self.events: list[dict] = []
        self._emit = emit or self.events.append
        self._ids = itertools.count(1)
        self.pending: dict | None = None
        self.actions: list[dict] = []
        self.notified = {k: v["delivery"] for k, v in E.project(self.state).items()}

    # ------------------------------------------------------------ plumbing

    def emit(self, event: dict) -> None:
        self._emit(event)

    def card(self, kind: str, title: str, tone: str = "blue", **rest) -> str:
        cid = rest.pop("id", None) or f"c{next(self._ids)}"
        self.emit({"type": "card", "id": cid, "kind": kind, "title": title, "tone": tone, **rest})
        return cid

    def act(self, kind: str, text: str) -> None:
        item = {"time": datetime.now().strftime("%H:%M:%S"), "kind": kind, "text": text}
        self.actions.append(item)
        self.emit({"type": "action", **item})

    def push_state(self) -> None:
        self.emit({"type": "state", "state": self.snapshot()})

    def _line_dict(self, ln: E.Line) -> dict:
        return {"key": ln.key, "po": ln.po, "style": ln.style, "colour": ln.colour, "name": ln.name}

    def _sync_brand(self) -> list[dict]:
        """Tell the brand about every delivery date that moved. Returns the moves."""
        moves = []
        for key, p in E.project(self.state).items():
            old, new = self.notified.get(key), p["delivery"]
            if old != new:
                ln = self.state.lines[key]
                days = (new - old).days if old and new else None
                how = "date not in sight" if days is None else (
                    f"{abs(days)} day{'s' if abs(days) != 1 else ''} {'later' if days > 0 else 'earlier'}")
                moves.append({"order": ln.name, "was": E.fmt_date(old), "now": E.fmt_date(new), "change": how,
                              "key": key, "days": days})
                self.notified[key] = new
        moves.sort(key=lambda m: -(m["days"] if m["days"] is not None else 999))
        if moves:
            first = "; ".join(f"{m['order']} now {m['now']}, was {m['was']}" for m in moves[:2])
            more = f"; and {len(moves) - 2} more" if len(moves) > 2 else ""
            self.act("brand", f"Brand planning told of {len(moves)} delivery date change{'s' if len(moves) != 1 else ''}: {first}{more}")
        return moves

    # ------------------------------------------------------------- entries

    def propose_update(self, po_number: str, stage: str, quantity: int, style: str = "", colour: str = "") -> dict:
        st = E.norm_stage(stage)
        if not st:
            return {"status": "ask", "message": "Which stage: cutting, sewing, packing or dispatch?"}
        m = E.match_line(self.state, po_number, style, colour)
        if m["status"] == "not_found":
            known = ", ".join("PO " + p for p in m["known_pos"])
            said = f"PO {m['said_po']}" if m["said_po"] else "That order"
            self.card("error", "Order not found", "red", subtitle=f"{said} is not on this floor. Nothing saved.",
                      note=f"Orders here: {known}")
            self.act("check", f"Entry stopped: {said} not found")
            return {"status": "not_found", "message": f"{said} is not on this floor. Nothing was saved.",
                    "orders_on_floor": m["known_pos"]}
        if m["status"] == "ambiguous" and len(m["options"]) > 3:
            # Too little was said to narrow it down: ask, rather than listing every order on the floor.
            return {"status": "ask", "message": "Nothing saved yet. Ask which purchase order, style and colour it is for."}
        if m["status"] == "ambiguous":
            opts = [ln.name for ln in m["options"]]
            self.card("choice", "Which one?", "amber", subtitle=m["why"].capitalize() + ". Nothing saved yet.",
                      rows=[{"main": ln.name, "sub": f"{ln.done(st):,} of {ln.order_qty:,} {E._past(st)}"}
                            for ln in m["options"]])
            return {"status": "ask", "message": "Ask which one they mean. Nothing saved yet.", "options": opts}
        ln: E.Line = m["line"]
        try:
            qty = int(quantity)
        except (TypeError, ValueError):
            return {"status": "ask", "message": "Ask for the quantity in pieces."}
        problem = E.validate(self.state, ln, st, qty)
        if problem:
            self.pending = None
            self.card("error", "Not saved", "red", subtitle=problem, pointer={"tab": "pipeline", "focus": ln.key,
                                                                              "label": "See this order in Pipeline"})
            self.act("check", f"Entry stopped: {problem}")
            return {"status": "rejected", "message": problem + " Nothing was saved."}
        cid = (self.pending or {}).get("card") or f"c{next(self._ids)}"
        self.pending = {"key": ln.key, "stage": st, "qty": qty, "card": cid, "read_back": False, "answered": False}
        self._update_card("pending")
        return {"status": "needs_confirmation", "order": ln.name, "stage": st, "quantity": qty,
                "message": "Read this back in one short line and ask them to say confirm. Not saved yet."}

    def _update_card(self, status: str) -> None:
        p = self.pending
        ln = self.state.lines[p["key"]]
        st, qty = p["stage"], p["qty"]
        saved = status == "saved"
        before = ln.done(st) - (qty if saved else 0)
        self.card(
            "update", "Saved" if saved else "Check and say “confirm”", "green" if saved else "blue",
            id=p["card"], subtitle=ln.name, status=status,
            metrics=[{"label": "Stage", "value": st.capitalize()},
                     {"label": "Pieces today", "value": f"{qty:,}"},
                     {"label": f"Total {E._past(st)}", "value": f"{before + qty:,}", "sub": f"of {ln.order_qty:,}"}],
            buttons=[] if saved else [{"do": "confirm", "label": "Confirm"}, {"do": "cancel", "label": "Cancel"}],
        )

    # The three calls below are how the server tells the session what has happened in the conversation
    # since an entry was staged. confirm_update refuses to save until the manager has answered.
    def agent_spoke(self) -> None:
        if self.pending:
            self.pending["read_back"] = True

    def agent_turn_ended(self, interrupted: bool = False) -> None:
        """The agent finished (or was cut off while) reading the entry back: the next word is the manager's."""
        if self.pending and self.pending["read_back"]:
            self.pending["answered"] = True

    def user_replied(self) -> None:
        """The manager typed or tapped something after the entry was staged."""
        if self.pending:
            self.pending["answered"] = True

    def cancel_update(self) -> dict:
        if not self.pending:
            return {"status": "nothing_pending"}
        self.card("update", "Cancelled", "grey", id=self.pending["card"], status="cancelled",
                  subtitle=self.state.lines[self.pending["key"]].name)
        self.pending = None
        return {"status": "cancelled", "message": "Nothing was saved."}

    def confirm_update(self, by_button: bool = False) -> dict:
        if not self.pending:
            return {"status": "nothing_pending", "message": "There is no entry waiting. Ask for the update again."}
        if not (by_button or self.pending["answered"]):
            self.act("check", "Save held back: the manager has not confirmed yet")
            return {"status": "not_confirmed_yet", "message": "Not saved. The manager has not answered yet. Read the "
                    "entry back in one line, ask them to confirm, then stop and wait for their reply."}
        p = self.pending
        ln, st, qty = self.state.lines[p["key"]], p["stage"], p["qty"]
        problem = E.validate(self.state, ln, st, qty)
        if problem:
            self.pending = None
            return {"status": "rejected", "message": problem}
        seq = E.sequence_check(self.state, ln, st)
        E.apply_update(self.state, ln, st, qty)
        self._update_card("saved")
        self.pending = None
        self.act("save", f"Saved: {ln.name}, {st} {qty:,} pcs")
        out = {"status": "saved", "order": ln.name, "stage": st, "quantity": qty}

        if st in E.ADVISED_STAGES:
            pc = E.pace(self.state, st)
            out["pace"] = {"done_today": pc["today"], "fixed_target": pc["target"], "gap": pc["gap"],
                           "catch_up_pace_per_day": pc["catch_up"], "days_left_in_month": pc["days_left"]}
            self.card(
                "pace", f"{st.capitalize()} pace today", "green" if pc["met"] else "amber",
                metrics=[{"label": "Done today", "value": f"{pc['today']:,}", "tone": "green" if pc["met"] else "amber",
                          "sub": ("on target" if pc["gap"] == 0 else f"{abs(pc['gap']):,} {'above' if pc['gap'] > 0 else 'short'}")},
                         {"label": "Fixed target", "value": f"{pc['target']:,}", "sub": "set by management"},
                         {"label": "Catch-up pace", "value": f"{pc['catch_up']:,}",
                          "sub": f"a day for {pc['days_left']} days"}],
                pointer={"tab": "performance", "label": "Month so far is in Performance"})

            nxt = E.queue(self.state, st)
            if seq["followed"]:
                out["sequence"] = {"followed": True}
                self.card("sequence", "Sequence followed", "green", subtitle=f"{ln.name} was the right one to {st[:3]}.",
                          pointer={"tab": "sequence", "sub": st, "label": "Full order is in Sequence"})
            else:
                first = seq["ahead"][0]
                out["sequence"] = {"followed": False, "should_have_come_first": first.name,
                                   "why": E.reason(first, st)}
                self.card("sequence", "Out of sequence", "amber",
                          subtitle=f"{first.name} should have gone first.", note=E.reason(first, st).capitalize(),
                          pointer={"tab": "sequence", "sub": st, "focus": first.key, "label": "Full order is in Sequence"})
                self.act("sequence", f"Out of sequence: {first.name} was ahead of {ln.name} for {st}")
            if nxt:
                out["next"] = {"order": nxt[0].name, "why": E.reason(nxt[0], st)}

        moves = self._sync_brand()
        if moves:
            out["delivery_dates_moved"] = [{k: m[k] for k in ("order", "was", "now", "change")} for m in moves[:3]]
            self._moves_card(moves)
        self.push_state()
        return out

    def _moves_card(self, moves: list[dict]) -> None:
        later = any((m["days"] or 0) > 0 for m in moves)
        self.card("brand", "Brand planning updated", "amber" if later else "green",
                  subtitle="Delivery dates recalculated from work actually done.",
                  rows=[{"main": m["order"], "sub": f"was {m['was']}, {m['change']}", "value": m["now"],
                         "tone": "amber" if (m["days"] or 0) > 0 else "green"} for m in moves[:3]],
                  note=f"And {len(moves) - 3} more." if len(moves) > 3 else None,
                  pointer={"tab": "brand", "label": "All dates are in Brand view"})

    # ------------------------------------------------------------- queries

    def get_next_up(self, stage: str = "both") -> dict:
        stages = [s for s in E.ADVISED_STAGES if stage in (s, "both")] or list(E.ADVISED_STAGES)
        out = {}
        for st in stages:
            q = E.queue(self.state, st)
            out[st] = [{"rank": i, "order": ln.name, "pieces_available": ln.available(st), "why": E.reason(ln, st)}
                       for i, ln in enumerate(q[:TOP], start=1)]
            self.card(
                "queue", f"{'Cut' if st == 'cutting' else 'Sew'} next", "blue",
                rows=[{"rank": i, "main": ln.name, "sub": E.reason(ln, st).capitalize(),
                       "value": f"{ln.available(st):,}", "tone": "red" if ln.cover_days < 5 else ""}
                      for i, ln in enumerate(q[:TOP], start=1)],
                note=("Waiting: " + "; ".join(f"{ln.name} ({why})" for ln, why in E.waiting(self.state, st)[:2]))
                if E.waiting(self.state, st) else None,
                pointer={"tab": "sequence", "sub": st, "label": "Full order is in Sequence"})
        return {"status": "ok", "next_up": out, "message": "Say the first one and its reason. Offer the rest only if asked."}

    def get_order_status(self, po_number: str = "", style: str = "", colour: str = "") -> dict:
        s = self.state
        if not (po_number or style or colour):
            totals = {"fabric_in_house_to_cut": sum(ln.fabric_to_cut for ln in s.lines.values()),
                      "cut_panels_ready": sum(ln.panels_ready for ln in s.lines.values()),
                      "sewn_waiting_to_pack": sum(ln.available("packing") for ln in s.lines.values()),
                      "packed_waiting_to_dispatch": sum(ln.available("dispatch") for ln in s.lines.values())}
            in_cut = [ln.name for ln in E.queue(s, "cutting") if 0 < ln.cut < ln.order_qty][:3]
            self.card("pipeline", "Pipeline now", "blue",
                      metrics=[{"label": "Fabric to cut", "value": f"{totals['fabric_in_house_to_cut']:,}", "sub": "pcs in-house"},
                               {"label": "Cut panels ready", "value": f"{totals['cut_panels_ready']:,}", "sub": "pcs for sewing"},
                               {"label": "Sewn, to pack", "value": f"{totals['sewn_waiting_to_pack']:,}"},
                               {"label": "Packed, to dispatch", "value": f"{totals['packed_waiting_to_dispatch']:,}"}],
                      pointer={"tab": "pipeline", "label": "Every order is in Pipeline"})
            return {"status": "ok", "orders": len(s.lines), "pieces": totals, "being_cut": in_cut,
                    "cut_next": E.queue(s, "cutting")[0].name if E.queue(s, "cutting") else None,
                    "sew_next": E.queue(s, "sewing")[0].name if E.queue(s, "sewing") else None}
        m = E.match_line(s, po_number, style, colour)
        if m["status"] == "not_found":
            return {"status": "not_found", "orders_on_floor": m["known_pos"]}
        found = [m["line"]] if m["status"] == "ok" else m["options"]
        proj = E.project(s)
        rows = []
        for ln in found[:4]:
            p = proj[ln.key]
            rows.append({"order": ln.name, "order_qty": ln.order_qty, "cut": ln.cut, "sewn": ln.sewn,
                         "packed": ln.packed, "dispatched": ln.dispatched, "cut_panels_ready": ln.panels_ready,
                         "fabric_to_cut": ln.fabric_to_cut, "promised": E.fmt_date(ln.committed),
                         "projected_delivery": E.fmt_date(p["delivery"]), "days_late": max(0, p["slip_days"] or 0)})
            self.card("order", ln.name, "amber" if p["late"] else "green",
                      metrics=[{"label": "Cut", "value": f"{ln.cut:,}", "sub": f"of {ln.order_qty:,}"},
                               {"label": "Sewn", "value": f"{ln.sewn:,}", "sub": f"{ln.panels_ready:,} panels ready"},
                               {"label": "Packed", "value": f"{ln.packed:,}", "sub": f"{ln.dispatched:,} dispatched"},
                               {"label": "Delivery", "value": E.fmt_date(p["delivery"]),
                                "sub": f"promised {E.fmt_date(ln.committed)}", "tone": "amber" if p["late"] else "green"}],
                      pointer={"tab": "pipeline", "focus": ln.key, "label": "See this order in Pipeline"})
        return {"status": "ok", "orders": rows}

    def get_performance(self) -> dict:
        perf = E.performance(self.state)
        for st, v in perf.items():
            self.card("performance", f"{st.capitalize()} this month", "green" if v["pace_pct"] >= 100 else "amber",
                      metrics=[{"label": "Pace", "value": f"{v['pace_pct']}%", "sub": f"{v['avg_per_day']:,} a day vs {v['target_per_day']:,}",
                                "tone": "green" if v["pace_pct"] >= 100 else "amber"},
                               {"label": "Sequence followed", "value": f"{v['sequence_pct']}%", "sub": "of pieces",
                                "tone": "green" if v["sequence_pct"] >= 85 else "amber"},
                               {"label": "Days on target", "value": f"{v['days_on_target']}", "sub": f"of {v['days']}"}],
                      pointer={"tab": "performance", "label": "Day by day is in Performance"})
        return {"status": "ok", "month_to_date": {
            st: {"pace_percent_of_target": v["pace_pct"], "average_per_day": v["avg_per_day"],
                 "fixed_target_per_day": v["target_per_day"], "sequence_followed_percent": v["sequence_pct"],
                 "days_on_target": v["days_on_target"], "days_logged": v["days"],
                 "catch_up_pace_per_day": E.pace(self.state, st)["catch_up"]} for st, v in perf.items()}}

    def outlook_rows(self) -> list[dict]:
        rows = []
        for key, p in E.project(self.state).items():
            ln = self.state.lines[key]
            to_delivery = (p["delivery"] - self.state.today).days if p["delivery"] else None
            gap = None if to_delivery is None else max(0, round(to_delivery - ln.cover_days))
            rows.append({"key": key, "name": ln.name, "promised": E.fmt_date(ln.committed),
                         "projected": E.fmt_date(p["delivery"]), "slip_days": p["slip_days"], "late": p["late"],
                         "cover_days": round(ln.cover_days), "stockout_days": gap,
                         "demand_shift_pct": ln.demand_shift_pct})
        return rows

    def get_delivery_outlook(self) -> dict:
        rows = self.outlook_rows()
        late = [r for r in rows if r["late"]]
        risk = sorted([r for r in rows if r["stockout_days"]], key=lambda r: -r["stockout_days"])
        self.card("brand", "Delivery outlook", "amber" if late else "green",
                  metrics=[{"label": "Order lines", "value": str(len(rows))},
                           {"label": "Later than promised", "value": str(len(late)), "tone": "amber" if late else "green"},
                           {"label": "Stock runs out first", "value": str(len(risk)), "tone": "red" if risk else "green",
                            "sub": "before delivery"}],
                  rows=[{"main": r["name"], "sub": f"promised {r['promised']}", "value": r["projected"],
                         "tone": "amber"} for r in late[:3]],
                  pointer={"tab": "brand", "label": "All dates are in Brand view"})
        return {"status": "ok", "order_lines": len(rows),
                "later_than_promised": [{"order": r["name"], "promised": r["promised"], "projected": r["projected"],
                                         "days_late": r["slip_days"]} for r in late],
                "stock_runs_out_before_delivery": [{"order": r["name"], "days_out_of_stock": r["stockout_days"]}
                                                   for r in risk[:3]]}

    # -------------------------------------------------------------- issues

    def log_issue(self, po_number: str, issue_type: str, detail: str = "", affected_pieces: int = 0,
                  resolve_date: str = "", style: str = "", colour: str = "") -> dict:
        m = E.match_line(self.state, po_number, style, colour)
        if m["status"] == "not_found":
            return {"status": "not_found", "orders_on_floor": m["known_pos"]}
        if m["status"] == "ambiguous":
            return {"status": "ask", "message": "Ask which one they mean.", "options": [ln.name for ln in m["options"]][:3]}
        ln: E.Line = m["line"]
        when = _parse_day(resolve_date, self.state.today)
        if when is None:
            return {"status": "ask", "message": "Ask by which date it will be fixed. Nothing logged yet."}
        kind = (issue_type or "other").lower().replace(" ", "_")
        label, blocks = {"fabric_rejection": ("Fabric rejection", None),
                         "material_shortage": ("Material shortage", "sewing"),
                         "inspection_failed": ("Failed inspection", "dispatch"),
                         "machine_breakdown": ("Machine breakdown", None)}.get(kind, ("Issue", None))
        pcs = max(0, int(affected_pieces or 0))
        if kind == "fabric_rejection":
            if pcs:
                ln.fabric_ok = max(ln.cut, ln.fabric_ok - pcs)
                ln.fabric_eta = max(filter(None, [ln.fabric_eta, when]))
            else:
                blocks = "cutting"
        issue = E.Issue(next(self._ids), ln.key, label, detail or label, pcs, when, blocks)
        self.state.issues.append(issue)
        self.act("issue", f"Issue logged: {label}, {ln.name}" + (f", {pcs:,} pcs" if pcs else "") + f", fixed by {E.fmt_date(when)}")
        self.card("issue", label, "amber", subtitle=ln.name,
                  metrics=[{"label": "Pieces affected", "value": f"{pcs:,}" if pcs else "all"},
                           {"label": "Fixed by", "value": E.fmt_date(when)},
                           {"label": "Holds up", "value": (blocks or ("cutting" if kind == "fabric_rejection" else "nothing")).capitalize()}],
                  note=detail or None, pointer={"tab": "issues", "label": "Open issues are in Issues"})
        moves = self._sync_brand()
        out = {"status": "logged", "order": ln.name, "issue": label, "fixed_by": E.fmt_date(when)}
        if moves:
            out["delivery_dates_moved"] = [{k: mv[k] for k in ("order", "was", "now", "change")} for mv in moves[:3]]
            self._moves_card(moves)
        new = E.project(self.state)[ln.key]["delivery"]
        if new and new > ln.committed:
            ap = E.Approval(next(self._ids), ln.key, f"Move the promised date for {ln.name}", ln.committed, new)
            self.state.approvals.append(ap)
            self.act("approval", f"Sent to merchandiser: move {ln.name} from {E.fmt_date(ln.committed)} to {E.fmt_date(new)}")
            self._approval_card(ap)
            out["needs_approval"] = (f"Promised date change from {E.fmt_date(ln.committed)} to {E.fmt_date(new)} "
                                     "is with the merchandiser. It is not changed until they approve.")
        self.push_state()
        return out

    def _approval_card(self, ap: E.Approval) -> None:
        tone = {"pending": "amber", "approved": "green", "rejected": "red"}[ap.status]
        title = {"pending": "Waiting for the merchandiser", "approved": "Approved by the merchandiser",
                 "rejected": "Rejected by the merchandiser"}[ap.status]
        self.card("approval", title, tone, id=f"ap{ap.id}", subtitle=ap.text, status=ap.status,
                  metrics=[{"label": "Promised now", "value": E.fmt_date(ap.old_date)},
                           {"label": "Proposed", "value": E.fmt_date(ap.new_date)}],
                  buttons=[{"do": f"approve:{ap.id}", "label": "Approve"}, {"do": f"reject:{ap.id}", "label": "Reject"}]
                  if ap.status == "pending" else [],
                  note="A person decides this, not the agent." if ap.status == "pending" else None)

    def decide(self, approval_id: int, approve: bool) -> dict:
        for ap in self.state.approvals:
            if ap.id == approval_id and ap.status == "pending":
                ln = self.state.lines[ap.key]
                ap.status = "approved" if approve else "rejected"
                if approve:
                    ln.committed = ap.new_date
                    self.act("approval", f"Merchandiser approved: {ln.name} promised date is now {E.fmt_date(ap.new_date)}")
                else:
                    self.act("approval", f"Merchandiser rejected the date change for {ln.name}: stays {E.fmt_date(ap.old_date)}")
                self._approval_card(ap)
                self.push_state()
                return {"status": ap.status, "order": ln.name}
        return {"status": "not_found"}

    # ------------------------------------------------------------ snapshot

    def snapshot(self) -> dict:
        s = self.state
        proj = {r["key"]: r for r in self.outlook_rows()}
        ranks = {st: {ln.key: i for i, ln in enumerate(E.queue(s, st), start=1)} for st in E.ADVISED_STAGES}
        lines = []
        for ln in sorted(s.lines.values(), key=E.priority):
            lines.append({**self._line_dict(ln), "order_qty": ln.order_qty, "fabric_ok": min(ln.fabric_ok, ln.order_qty),
                          "fabric_to_cut": ln.fabric_to_cut, "fabric_eta": E.fmt_date(ln.fabric_eta) if ln.fabric_eta else None,
                          "cut": ln.cut, "panels_ready": ln.panels_ready, "sewn": ln.sewn, "packed": ln.packed,
                          "dispatched": ln.dispatched, "cover_days": round(ln.cover_days),
                          "demand_shift_pct": ln.demand_shift_pct, "m0_rank": ln.m0_rank,
                          "cut_rank": ranks["cutting"].get(ln.key), "sew_rank": ranks["sewing"].get(ln.key),
                          "outlook": proj[ln.key]})
        queues = {st: [{**self._line_dict(ln), "rank": i, "available": ln.available(st), "why": E.reason(ln, st),
                        "cover_days": round(ln.cover_days), "m0_rank": ln.m0_rank}
                       for i, ln in enumerate(E.queue(s, st), start=1)] for st in E.ADVISED_STAGES}
        wait = {st: [{"name": ln.name, "why": why} for ln, why in E.waiting(s, st)] for st in E.ADVISED_STAGES}
        days = {st: [{"day": E.fmt_date(h.day), "qty": h.qty, "seq_pct": round(100 * h.in_sequence_qty / h.qty) if h.qty else 0}
                     for h in sorted(E.month_days(s, st), key=lambda h: h.day)] for st in E.ADVISED_STAGES}
        for st in E.ADVISED_STAGES:
            now = [e for e in s.entries if e.day == s.today and e.stage == st]
            if now:
                q = sum(e.qty for e in now)
                days[st].append({"day": "Today", "qty": q,
                                 "seq_pct": round(100 * sum(e.qty for e in now if e.followed) / q)})
        return {
            "today": s.today.strftime("%a %d %b %Y"), "factory": s.factory, "manager": s.floor_manager,
            "sewing_lines": SEWING_LINES, "targets": s.targets, "lines": lines, "queues": queues, "waiting": wait,
            "pace": {st: E.pace(s, st) for st in E.ADVISED_STAGES}, "performance": E.performance(s), "days": days,
            "issues": [{"id": i.id, "order": s.lines[i.key].name, "kind": i.kind, "detail": i.detail,
                        "pcs": i.affected_pcs, "fixed_by": E.fmt_date(i.resolve_on), "holds": i.blocks, "status": i.status}
                       for i in s.issues],
            "approvals": [{"id": a.id, "text": a.text, "old": E.fmt_date(a.old_date), "new": E.fmt_date(a.new_date),
                           "status": a.status} for a in s.approvals],
            "actions": self.actions[-60:],
        }


def _parse_day(text: str, today: date) -> date | None:
    """Accepts 2026-12-16, 16 Dec, 16/12, 'tomorrow' or a number of days."""
    t = (text or "").strip().lower()
    if not t:
        return None
    if t in ("today", "aaj"):
        return today
    if t in ("tomorrow", "kal"):
        return today + timedelta(days=1)
    if t.isdigit() and int(t) < 60:
        return today + timedelta(days=int(t))
    for fmt in ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    for fmt in ("%d %b", "%d %B", "%d/%m", "%b %d", "%B %d"):
        try:
            d = datetime.strptime(t, fmt).date().replace(year=today.year)
            return d if d >= today else d.replace(year=today.year + 1)
        except ValueError:
            pass
    return None
