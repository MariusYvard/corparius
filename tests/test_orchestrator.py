"""A simulated day must run every enabled agent, record its work, and hold the
money-moving tool at the human gate until it is approved."""

from corparius.config.settings import Settings
from corparius.kernel.records import AgentRole
from corparius.orchestrator import Runtime, due_roles
from corparius.roster import ROSTER
from corparius.store import Store


def _cfg() -> dict:
    return {
        "slug": "t",
        "name": "T",
        # A payment link, because finance is gated on one now and these two tests are about the
        # human gate rather than about the roster. A company that cannot be paid has no use for a
        # finance turn, which is the point of the gate — so the company under test is one that can.
        "offer": {"product": "p", "payment_link": "https://buy.example/x"},
        "agents": {
            "ceo": True,
            "social": True,
            "finance": True,
            "outreach": True,
            "support": True,
            "strategy": True,
            "competitor": True,
            "ads": False,
            "coder": False,
        },
        "budgets": {"session_tokens": 100000, "tokens_per_minute": 100000},
        "hitl_tools": ["send_financial_transaction", "publish_production_code"],
    }


def _settings(tmp) -> Settings:
    s = Settings()
    s.llm_mock = True
    s.data_path = str(tmp)
    return s


def test_cadences_are_staggered():
    """**The promise the arithmetic could not keep.** The roster has always said the cadences are
    staggered so a company does not spend its whole budget in one burst, and `tick % cadence == 0`
    put *every* role on hour 0 — and on every multiple of 24 after it. The README's cadence figure
    shows it: a column of dots straight down the 00h line.

    An offset per role is what makes the sentence true. Asserted as the property rather than as two
    named roles, because the previous version of this test passed on the day of the stampede.
    """
    enabled = {r.value: True for r in AgentRole}
    by_hour = {hour: {s.role for s in due_roles(hour, enabled)} for hour in range(24)}
    scheduled = sum(1 for r, s in ROSTER.items() if s.cadence_hours is not None)

    busiest = max(len(roles) for roles in by_hour.values())
    assert busiest < scheduled, (
        f"{busiest} of {scheduled} roles share an hour: that is the burst the offsets exist to stop"
    )
    # The CEO opens the day on its own. Everything else is arranged around its reviews.
    assert by_hour[0] == {AgentRole.CEO}
    # And no hour is wasted: over a day every scheduled role runs at least once.
    assert {role for roles in by_hour.values() for role in roles} == {
        r for r, s in ROSTER.items() if s.cadence_hours is not None
    }


def test_day_runs_and_records_actions(tmp_path):
    s = _settings(tmp_path)
    store = Store(s.data_path)
    store.save_state("t", {"tick": 0})
    result = Runtime(s, store).run(_cfg(), ticks=6, loop=False)
    assert result["ticks_run"] == 6
    assert result["end_reason"] == "completed"
    assert result["model_modes"] == ["mock"]
    assert result["tokens_used"] == result["budget_used"] > 0
    status = store.status("t")
    assert status["actions"] > 0
    assert status["tokens"] > 0
    # Finance tries to pay an invoice: that tool is gated, so one approval waits.
    assert status["pending_approvals"] >= 1


def test_money_tool_waits_then_executes_after_approval(tmp_path):
    s = _settings(tmp_path)
    store = Store(s.data_path)
    store.save_state("t", {"tick": 0})
    Runtime(s, store).run(_cfg(), ticks=6)
    pending = store.list_approvals("t", "pending")
    assert pending, "the money transfer should be held for approval"
    store.set_approval_status(pending[0]["id"], "approved")
    Runtime(s, store).run(_cfg(), ticks=6)  # next day
    assert store.find_approval("t", "send_financial_transaction", {}, "approved")


def test_circuit_breaker_freezes_the_session(tmp_path):
    s = _settings(tmp_path)
    store = Store(s.data_path)
    store.save_state("t", {"tick": 0})
    cfg = _cfg()
    cfg["budgets"]["tokens_per_minute"] = 1  # trips on the first draft call
    result = Runtime(s, store).run(cfg, ticks=6)
    assert result["frozen"] is True
    assert result["end_reason"] == "circuit_breaker"
    # It froze inside the first tick, so most of the roster never ran. Counted
    # against the roster rather than against a literal: the threshold was 10,
    # which quietly encoded how many tools the CEO happened to have. Its
    # playbook went from five to eleven and the test failed for a reason that
    # had nothing to do with the circuit breaker.
    from corparius.roster import ROSTER

    ceiling = sum(len(spec.playbook) for spec in ROSTER.values())
    assert store.status("t")["actions"] < ceiling, "the whole roster ran despite the freeze"


def test_dead_llm_stops_the_run_cleanly(tmp_path, monkeypatch):
    """An unreachable LLM must leave a system action in the store and stop the
    run instead of crashing without a trace."""
    import requests as _requests

    from corparius.orchestrator import Runtime

    s = _settings(tmp_path)
    s.llm_mock = False
    store = Store(s.data_path)
    rt = Runtime(s, store)

    def _boom(*a, **k):
        raise _requests.exceptions.ConnectionError("ollama down")

    monkeypatch.setattr(rt.router, "generate", _boom)
    result = rt.run(_cfg(), ticks=2)
    assert result["frozen"] is True
    assert result["end_reason"] == "model_unreachable"
    assert result["model_modes"] == ["configured"]
    rows = store.db.execute(
        "SELECT tool, output FROM actions WHERE company='t' AND tool='llm_unreachable'"
    ).fetchall()
    assert len(rows) == 1
    assert "doctor" in rows[0]["output"]
