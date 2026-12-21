"""Shows the TMS client survives a 500 and re-sends the SAME Idempotency-Key,
so a lost response can never cause a double reschedule."""
import httpx
import respx

from app.tms import TMSClient, RateLimiter

BASE = "https://tms.test"


def test_retry_keeps_same_idempotency_key(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    with respx.mock(base_url=BASE) as m:
        route = m.post("/v1/shipments/AWB1/reattempt").mock(
            side_effect=[httpx.Response(500), httpx.Response(200, json={"ok": True})])
        c = TMSClient(BASE, "k", http=httpx.Client(trust_env=False), limiter=RateLimiter(1000))
        assert c.reattempt("AWB1", "2026-12-23", "morning") == {"ok": True}
        keys = [call.request.headers["Idempotency-Key"] for call in route.calls]
        assert len(keys) == 2 and keys[0] == keys[1]


def test_pagination_reads_all_pages():
    with respx.mock(base_url=BASE) as m:
        m.get("/v1/ndr", params__contains={"page": "1"}).mock(
            return_value=httpx.Response(200, json={"items": [{"awb": "A"}], "next_page": 2}))
        m.get("/v1/ndr", params__contains={"page": "2"}).mock(
            return_value=httpx.Response(200, json={"items": [{"awb": "B"}], "next_page": None}))
        c = TMSClient(BASE, "k", http=httpx.Client(trust_env=False), limiter=RateLimiter(1000))
        assert [e["awb"] for e in c.list_ndr()] == ["A", "B"]
