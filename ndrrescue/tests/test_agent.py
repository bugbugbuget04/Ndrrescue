from app import agent


def conv(reason, state="started", outcome=None):
    return {"reason": reason, "state": state, "outcome": outcome or {}}


def test_stop_opts_out():
    _, state, _, action = agent.step(conv("CUSTOMER_REFUSED"), "STOP")
    assert state == "closed" and action == "opt_out"


def test_reschedule_then_confirm():
    replies, state, outcome, action = agent.step(conv("CUSTOMER_NOT_REACHABLE"), "kal shaam")
    assert state == "confirming" and outcome["slot"] == "evening" and action is None
    _, state, _, action = agent.step(conv("CUSTOMER_NOT_REACHABLE", state, outcome), "haan")
    assert state == "resolved" and action == "reattempt"


def test_address_needs_pincode():
    _, state, _, _ = agent.step(conv("ADDRESS_ISSUE"), "near the temple")
    assert state == "collecting"
