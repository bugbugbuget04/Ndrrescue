"""Per-brand settings (G2, added Dec 26).

Each brand can change three things without a code change, by editing
app/brands.json (or the file named in BRANDS_PATH):
- the brand name the customer sees in the greeting (the NDR's brand),
- allow_prepaid: whether the agent may offer to switch to online payment,
- reminder_after_min: minutes of silence before the one reminder
  (null means the app-wide REMINDER_AFTER_MIN).
"""
import json
import os
from pathlib import Path

DEFAULT_PATH = Path(__file__).parent / "brands.json"


def load(path: str | None = None) -> dict:
    p = Path(path or os.getenv("BRANDS_PATH") or DEFAULT_PATH)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"default": {}, "brands": {}}  # a broken file must not stop the agent


CONFIG = load()


def settings(brand: str | None, config: dict | None = None) -> dict:
    cfg = config or CONFIG
    merged = {"allow_prepaid": True, "reminder_after_min": None}
    merged.update(cfg.get("default") or {})
    merged.update((cfg.get("brands") or {}).get(brand or "", {}))
    merged["name"] = brand or ""
    return merged
