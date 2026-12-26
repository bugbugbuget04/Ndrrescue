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
    """status is the HTTP status the TMS sent (None if it never answered)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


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


def read_serviceability(data) -> dict | None:
    """Reads the pincode answer. The sandbox docs only say "serviceability",
    so this accepts the common field names. Check one real answer (see
    "Check the pincode endpoint" in the README) and trim this to the real
    field once we know it."""
    if not isinstance(data, dict):
        return None
    d = data.get("data") if isinstance(data.get("data"), dict) else data
    serviceable = None
    for key in ("serviceable", "is_serviceable", "servicable", "deliverable", "cod_available"):
        if key in d:
            serviceable = bool(d[key])
            break
    if serviceable is None:
        status = str(d.get("status", "")).lower()
        if status in ("serviceable", "active", "ok", "yes"):
            serviceable = True
        elif status in ("not_serviceable", "unserviceable", "non_serviceable", "inactive", "no"):
            serviceable = False
    if serviceable is None:
        return None
    city = d.get("city") or d.get("district") or ""
    return {"serviceable": serviceable, "city": str(city)}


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
                last_error = TMSError(f"{r.status_code} on {path}", r.status_code)
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code >= 400:
                raise TMSError(f"{r.status_code} on {path}: {r.text[:200]}", r.status_code)
            return r.json() if r.content else {}
        status = last_error.status if isinstance(last_error, TMSError) else None
        raise TMSError(f"gave up after {self.max_retries} tries on {path}: {last_error}", status)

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

    def check_pincode(self, pincode: str) -> dict | None:
        """Asks the TMS if it delivers to this pincode (added Dec 23).

        Returns {"serviceable": True/False, "city": "..."}, or None when we
        can't tell (TMS down, or an answer we don't understand). A 404 means
        the TMS doesn't know the pincode, so we treat it as not serviceable.
        """
        try:
            data = self._request("GET", f"/v1/pincodes/{pincode}")
        except TMSError as e:
            if e.status == 404:
                return {"serviceable": False, "city": ""}
            return None
        return read_serviceability(data)

    def create_sandbox_ndr(self, reason_code: str, language: str, customer_name: str) -> dict:
        """Sandbox only: makes a fresh test NDR (used by the demo chat page)."""
        return self._request("POST", "/v1/sandbox/ndr", json_body={
            "reason_code": reason_code, "language": language, "customer_name": customer_name})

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
