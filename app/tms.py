"""Client for Dellivery's TMS (transport management system) sandbox.

What this file handles (brief requirement M2):
- Retries with backoff: the TMS randomly returns 5xx errors, so we try again,
  waiting a bit longer each time (0.5s, 1s, 2s, ...).
- Rate limiting: the TMS allows 30 requests per minute per key. We space our
  own calls out, and if it still says 429 we wait for its Retry-After header.
- Pagination: GET /v1/ndr returns pages; we keep asking until next_page is null.
- Idempotent writes: every write sends an Idempotency-Key header. If the TMS
  did the write but the response got lost, retrying with the SAME key cannot
  reschedule twice. The key is built from the shipment + action + payload, so
  the same decision always produces the same key.
"""
import hashlib
import json
import time
import threading

import httpx


class TMSError(Exception):
    pass


class RateLimiter:
    """Allows at most `per_minute` calls in any 60-second window."""

    def __init__(self, per_minute: int = 30):
        self.per_minute = per_minute
        self.calls: list[float] = []
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            self.calls = [t for t in self.calls if now - t < 60]
            if len(self.calls) >= self.per_minute:
                time.sleep(60 - (now - self.calls[0]) + 0.05)
            self.calls.append(time.monotonic())


def idempotency_key(awb: str, action: str, payload: dict) -> str:
    raw = f"{awb}|{action}|{json.dumps(payload, sort_keys=True)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


class TMSClient:
    def __init__(self, base_url: str, api_key: str, max_retries: int = 5,
                 http: httpx.Client | None = None, limiter: RateLimiter | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.max_retries = max_retries
        self.http = http or httpx.Client(timeout=15)
        self.limiter = limiter or RateLimiter(30)

    # ---- low level -------------------------------------------------------
    def _request(self, method: str, path: str, *, json_body=None, params=None,
                 idem_key: str | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if idem_key:
            headers["Idempotency-Key"] = idem_key
        delay = 0.5
        last_error = None
        for attempt in range(self.max_retries):
            self.limiter.wait()
            try:
                r = self.http.request(method, self.base_url + path, headers=headers,
                                      json=json_body, params=params)
            except httpx.TransportError as e:  # timeout / dropped connection
                last_error = e
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 429:
                time.sleep(float(r.headers.get("Retry-After", delay)))
                continue
            if r.status_code >= 500:
                last_error = TMSError(f"{r.status_code} on {path}")
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code >= 400:
                raise TMSError(f"{r.status_code} on {path}: {r.text[:200]}")
            return r.json() if r.content else {}
        raise TMSError(f"gave up after {self.max_retries} tries on {path}: {last_error}")

    def _write(self, awb: str, action: str, payload: dict) -> dict:
        key = idempotency_key(awb, action, payload)
        return self._request("POST", f"/v1/shipments/{awb}/{action}",
                             json_body=payload, idem_key=key)

    # ---- reads -----------------------------------------------------------
    def list_ndr(self, status: str = "open", per_page: int = 50):
        """Yields every NDR event across all pages."""
        page = 1
        while page:
            data = self._request("GET", "/v1/ndr",
                                 params={"status": status, "page": page, "per_page": per_page})
            yield from data.get("items", data.get("data", []))
            page = data.get("next_page")

    def get_ndr(self, awb: str) -> dict | None:
        data = self._request("GET", "/v1/ndr", params={"awb": awb})
        items = data.get("items", data.get("data", []))
        return items[0] if items else None

    def get_shipment(self, awb: str) -> dict:
        return self._request("GET", f"/v1/shipments/{awb}")

    def pincode(self, pincode: str) -> dict:
        return self._request("GET", f"/v1/pincodes/{pincode}")

    # ---- writes (all idempotent) ----------------------------------------
    def reattempt(self, awb: str, date: str, slot: str, note: str = ""):
        return self._write(awb, "reattempt", {"date": date, "slot": slot, "note": note})

    def update_address(self, awb: str, line1: str, landmark: str, city: str, pincode: str):
        return self._write(awb, "address", {"line1": line1, "landmark": landmark,
                                            "city": city, "pincode": pincode})

    def switch_to_prepaid(self, awb: str):
        return self._write(awb, "payment-mode", {"mode": "prepaid"})

    def confirm_rto(self, awb: str, reason: str):
        return self._write(awb, "rto", {"reason": reason})

    def opt_out(self, awb: str):
        return self._write(awb, "opt-out", {})
