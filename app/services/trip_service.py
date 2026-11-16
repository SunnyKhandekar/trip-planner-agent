import json
import secrets
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.db.models import TripRecord, TripVersion
from app.schemas.trips import TripCreate, TripChange
from app.services.scheduler import build_plan


class TripNotFoundError(Exception):
    pass


class NoPreviousVersionError(Exception):
    pass


def _generate_ticket_id(db: Session, city: str = "Edinburgh") -> str:
    """Generate a unique, readable ticket ID such as EDIN-2611-K4M9."""
    prefix = (city.strip()[:4] or "TRIP").upper()
    date_part = datetime.now(timezone.utc).strftime("%y%m")
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # Excludes confusing 0/O and 1/I

    for _ in range(10):
        code = "".join(secrets.choice(alphabet) for _ in range(4))
        candidate = f"{prefix}-{date_part}-{code}"
        exists = db.scalar(select(TripRecord.id).where(TripRecord.id == candidate))
        if not exists:
            return candidate

    code = "".join(secrets.choice(alphabet) for _ in range(6))
    return f"{prefix}-{date_part}-{code}"


def _snapshot(request: TripCreate, plan: dict) -> dict:
    return {"request": request.model_dump(mode="json"), "plan": plan}


def _versions(db: Session, trip_id: str) -> list[TripVersion]:
    return list(
        db.scalars(
            select(TripVersion)
            .where(TripVersion.trip_id == trip_id)
            .order_by(TripVersion.version_number)
        ).all()
    )


def create_trip(db: Session, request: TripCreate) -> tuple[str, int, dict]:
    trip_id = _generate_ticket_id(db, request.city)
    plan = build_plan(request)
    record = TripRecord(id=trip_id, city=request.city)
    version = TripVersion(
        trip_id=trip_id,
        version_number=1,
        payload_json=json.dumps(_snapshot(request, plan)),
        restored_from_version=None,
    )
    db.add(record)
    db.add(version)
    db.commit()
    return trip_id, 1, plan


def get_current(db: Session, trip_id: str) -> tuple[int, dict]:
    versions = _versions(db, trip_id)
    if not versions:
        raise TripNotFoundError(trip_id)
    current = versions[-1]
    return current.version_number, json.loads(current.payload_json)


def list_versions(db: Session, trip_id: str) -> list[dict]:
    versions = _versions(db, trip_id)
    if not versions:
        raise TripNotFoundError(trip_id)
    results = []
    for v in versions:
        payload = json.loads(v.payload_json)
        results.append({
            "version": v.version_number,
            "created_at": v.created_at.isoformat(),
            "restored_from_version": v.restored_from_version,
            "last_change_summary": payload.get("last_change_summary") or "Initial itinerary",
        })
    return results


def _append_version(db: Session, trip_id: str, payload: dict, restored_from: int | None = None) -> tuple[int, dict]:
    versions = _versions(db, trip_id)
    if not versions:
        raise TripNotFoundError(trip_id)
    number = versions[-1].version_number + 1
    version = TripVersion(
        trip_id=trip_id,
        version_number=number,
        payload_json=json.dumps(payload),
        restored_from_version=restored_from,
    )
    db.add(version)
    db.commit()
    return number, payload


def apply_change(db: Session, trip_id: str, change: TripChange) -> tuple[int, dict]:
    _, payload = get_current(db, trip_id)
    request_data = payload["request"]
    interests = list(request_data.get("interests", []))
    for item in change.remove_interests:
        interests = [value for value in interests if value.lower() != item.lower()]
    for item in change.add_interests:
        if item.lower() not in [value.lower() for value in interests]:
            interests.append(item.lower())
    request_data["interests"] = interests
    if change.pace is not None:
        request_data["pace"] = change.pace
    if change.preferred_transport_modes is not None:
        request_data["preferred_transport_modes"] = change.preferred_transport_modes
    if change.daily_budget_per_person_gbp is not None:
        request_data["daily_budget_per_person_gbp"] = change.daily_budget_per_person_gbp
    if change.dinner_booking is not None:
        request_data["dinner_booking"] = change.dinner_booking.model_dump(mode="json")

    blocked = set(request_data.get("excluded_place_ids", []))
    blocked.update(change.exclude_place_ids)
    required = set(request_data.get("required_place_ids", []))
    required.update(change.include_place_ids)
    blocked.difference_update(change.include_place_ids)
    required.difference_update(blocked)
    request_data["excluded_place_ids"] = sorted(blocked)
    request_data["required_place_ids"] = sorted(required)

    request = TripCreate.model_validate(
        {k: v for k, v in request_data.items() if k not in {"excluded_place_ids", "required_place_ids"}}
    )
    plan = build_plan_with_exclusions(request, blocked, required)
    new_payload = {"request": request_data, "plan": plan, "last_change_summary": change.change_summary}
    return _append_version(db, trip_id, new_payload)


def build_plan_with_exclusions(request: TripCreate, blocked: set[str], required: set[str] | None = None) -> dict:
    from app.services.scheduler import build_plan
    return build_plan(request, exclude_place_ids=blocked, required_place_ids=required or set())


def undo_change(db: Session, trip_id: str) -> tuple[int, dict, int]:
    versions = _versions(db, trip_id)
    if len(versions) < 2:
        raise NoPreviousVersionError(trip_id)
    previous = versions[-2]
    payload = json.loads(previous.payload_json)
    new_number, restored = _append_version(db, trip_id, payload, restored_from=previous.version_number)
    return new_number, restored, previous.version_number