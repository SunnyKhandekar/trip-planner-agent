import json
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA_FILE = Path(__file__).resolve().parents[1] / "data" / "edinburgh_places.json"


@lru_cache(maxsize=1)
def load_places() -> list[dict[str, Any]]:
    payload = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return payload["places"]


def get_place(place_id: str) -> dict[str, Any] | None:
    return next((p for p in load_places() if p["id"] == place_id), None)


def search_places(query: str = "", category: str | None = None, limit: int = 15) -> list[dict[str, Any]]:
    words = [w for w in query.lower().split() if w]
    results = []
    for p in load_places():
        if category and p["category"] != category.lower():
            continue
        haystack = " ".join([p["name"], p["category"], p["neighborhood"], *p["tags"]]).lower()
        if all(word in haystack for word in words):
            results.append(p)
    return results[: max(1, min(limit, 50))]


def access_compatibility(place: dict[str, Any], profiles: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    """Conservative group check: unknown venue facts do not count as accessible."""
    reasons: list[str] = []
    access = place.get("accessibility", {})
    for profile in profiles:
        label = profile.get("traveller_id", "traveller")
        if profile.get("step_free_required") and access.get("step_free_access") is not True:
            reasons.append(f"{label}: step-free access is not verified")
        if profile.get("wheelchair_access_required") and access.get("wheelchair_access") is not True:
            reasons.append(f"{label}: wheelchair access is not verified")
        if profile.get("avoid_stairs") and access.get("stairs_avoidable") is not True:
            reasons.append(f"{label}: stair-free access is not verified")
        if profile.get("hearing_loop_required") and access.get("hearing_loop") is not True:
            reasons.append(f"{label}: hearing-loop availability is not verified")
        if profile.get("visual_support_required") and access.get("visual_support") is not True:
            reasons.append(f"{label}: requested visual support is not verified")
        if profile.get("quiet_space_required") and access.get("quiet_space") is not True:
            reasons.append(f"{label}: quiet-space availability is not verified")
    return not reasons, reasons
