from datetime import date

import pytest

from app import engine as E
from app.session import DemoSession

TODAY = date(2026, 12, 13)


@pytest.fixture
def s():
    return DemoSession(TODAY)


def confirm(s):
    """The manager answers, then the agent saves."""
    s.user_replied()
    return s.confirm_update()


def kinds(s):
    return [e["kind"] for e in s.events if e["type"] == "card"]


def test_sequence_is_by_stock_cover_and_needs_material(s):
    cut = [ln.key for ln in E.queue(s.state, "cutting")]
    sew = [ln.key for ln in E.queue(s.state, "sewing")]
    assert cut[0] == sew[0] == "4471-black"          # 3 days of stock left
    assert "4540-white" not in cut                    # no fabric in-house yet
    assert "4533-black" not in sew                    # nothing cut yet
    assert cut.index("4533-black") < cut.index("4471-navy")  # differs from the original plan order


def test_nothing_saved_without_confirm(s):
    r = s.propose_update("4471", "sewing", 1200, colour="navy")
    assert r["status"] == "needs_confirmation"
    assert s.state.lines["4471-navy"].sewn == 6240
    assert confirm(s)["status"] == "saved"
    assert s.state.lines["4471-navy"].sewn == 7440
    assert confirm(s)["status"] == "nothing_pending"


def test_save_is_refused_until_the_manager_has_answered(s):
    s.propose_update("4471", "sewing", 1020, colour="navy")
    assert s.confirm_update()["status"] == "not_confirmed_yet"      # same turn as the proposal
    s.agent_turn_ended()                                              # a turn boundary before any read-back
    assert s.confirm_update()["status"] == "not_confirmed_yet"
    assert s.state.lines["4471-navy"].sewn == 6240
    s.agent_spoke(); s.agent_turn_ended()                             # read back, then the manager's turn
    assert s.confirm_update()["status"] == "saved"
    s.propose_update("4471", "sewing", 100, colour="navy")           # a correction needs its own answer
    assert s.confirm_update()["status"] == "not_confirmed_yet"
    assert s.confirm_update(by_button=True)["status"] == "saved"      # the Confirm button is the manager's own tap


def test_spoken_correction_replaces_the_pending_entry(s):
    s.propose_update("4471", "sewing", 1200, colour="navy")
    s.propose_update("4471", "sewing", 1020, colour="navy")
    r = confirm(s)
    assert r["quantity"] == 1020 and s.state.lines["4471-navy"].sewn == 7260
    assert r["pace"]["gap"] == 1020 - 1600
    assert r["pace"]["catch_up_pace_per_day"] > 1600
    assert r["sequence"]["followed"] is False
    assert "Jet Black" in r["sequence"]["should_have_come_first"]
    assert kinds(s).count("update") == 3  # one card, redrawn: pending, pending, saved
    assert len({e["id"] for e in s.events if e.get("kind") == "update"}) == 1


def test_following_the_sequence_is_recognised(s):
    s.propose_update("4471", "sewing", 1400, colour="jet black")
    r = confirm(s)
    assert r["sequence"]["followed"] is True
    s.propose_update("4502", "sewing", 400, colour="wine")
    assert confirm(s)["sequence"]["followed"] is True  # the line ahead was worked today


def test_exceptions_are_caught_not_saved(s):
    assert s.propose_update("4480", "cutting", 500)["status"] == "not_found"
    assert s.propose_update("4471", "cutting", 500)["status"] == "ask"            # two colours on this order
    assert s.propose_update("", "cutting", 500, colour="jet black")["status"] == "ask"  # two orders have it
    before = len(s.events)
    assert s.propose_update("", "cutting", 500)["status"] == "ask"                    # no order named at all
    assert len(s.events) == before                                                      # asks, with no long card
    r = s.propose_update("4471", "sewing", 1500, colour="jet black")                # only 1,400 panels ready
    assert r["status"] == "rejected" and "1,400" in r["message"]
    assert s.propose_update("4540", "cutting", 300)["status"] == "rejected"          # fabric not in yet
    assert s.pending is None and not s.state.entries


def test_out_of_sequence_work_moves_the_brand_date(s):
    before = E.project(s.state)["4471-black"]["delivery"]
    s.propose_update("4471", "sewing", 1020, colour="navy")
    r = confirm(s)
    after = E.project(s.state)["4471-black"]["delivery"]
    assert after > before
    assert any("Jet Black" in m["order"] for m in r["delivery_dates_moved"])
    assert any(a["kind"] == "brand" for a in s.actions)


def test_fabric_rejection_requeues_and_asks_a_person(s):
    line = s.state.lines["4502-red"]
    promised = line.committed
    r = s.log_issue("4502", "fabric_rejection", "shade variation", 2500, "2026-12-22", colour="wine red")
    assert r["status"] == "logged" and "needs_approval" in r
    assert "4502-red" not in [ln.key for ln in E.queue(s.state, "cutting")]
    assert line.committed == promised                       # unchanged until a person approves
    ap = s.state.approvals[0]
    assert s.decide(ap.id, True)["status"] == "approved"
    assert line.committed == ap.new_date
    assert s.log_issue("4502", "fabric_rejection", colour="wine")["status"] == "ask"  # no fix date given


def test_performance_and_snapshot(s):
    p = s.get_performance()["month_to_date"]
    assert 80 <= p["sewing"]["pace_percent_of_target"] <= 105
    assert 50 <= p["sewing"]["sequence_followed_percent"] <= 100
    snap = s.snapshot()
    assert len(snap["lines"]) == 8 and snap["queues"]["sewing"][0]["key"] == "4471-black"
    assert s.get_next_up("cutting")["next_up"]["cutting"][0]["order"].startswith("PO 4471")
    assert s.get_order_status()["pieces"]["cut_panels_ready"] == 8160
    assert s.get_delivery_outlook()["order_lines"] == 8
