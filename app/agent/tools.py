import logging
from typing import Any
from sqlalchemy.orm import Session
from app.schemas.trips import TripChange
from app.services.place_catalog import search_places, get_place
from app.services.routing import router
from app.services.trip_service import get_current, apply_change, undo_change

logger = logging.getLogger(__name__)

TOOL_DEFINITIONS = [
    {"type": "function", "name": "search_places", "description": "Search the curated Edinburgh attractions catalog by topic, name, neighbourhood or category.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "category": {"type": ["string", "null"]}, "limit": {"type": "integer", "minimum": 1, "maximum": 15}}, "required": ["query", "category", "limit"], "additionalProperties": False}},
    {"type": "function", "name": "get_place_details", "description": "Get a place's opening-hours verification status, access metadata, estimated entry price and official source link.",
     "parameters": {"type": "object", "properties": {"place_id": {"type": "string"}}, "required": ["place_id"], "additionalProperties": False}},
    {"type": "function", "name": "estimate_travel", "description": "Estimate walking, bus or taxi travel time between two catalog places.",
     "parameters": {"type": "object", "properties": {"origin_place_id": {"type": "string"}, "destination_place_id": {"type": "string"}, "mode": {"type": "string", "enum": ["walking", "bus", "taxi"]}}, "required": ["origin_place_id", "destination_place_id", "mode"], "additionalProperties": False}},
    {"type": "function", "name": "apply_trip_change", "description": "Apply a structured change to trip preferences, transport, pace, budget, or dinner_booking and regenerate the itinerary. Fixed train times remain locked.",
     "parameters": {"type": "object", "properties": {
        "change_summary": {"type": "string"},
        "include_place_ids": {"type": "array", "items": {"type": "string"}},
        "exclude_place_ids": {"type": "array", "items": {"type": "string"}},
        "add_interests": {"type": "array", "items": {"type": "string"}},
        "remove_interests": {"type": "array", "items": {"type": "string"}},
        "pace": {"type": ["string", "null"], "enum": ["relaxed", "balanced", "packed", None]},
        "preferred_transport_modes": {"type": ["array", "null"], "items": {"type": "string", "enum": ["walking", "bus", "taxi"]}},
        "daily_budget_per_person_gbp": {"type": ["number", "null"]},
        "dinner_venue_name": {"type": ["string", "null"]},
        "dinner_start_time": {"type": ["string", "null"], "description": "HH:MM (24-hour), e.g. 19:30"},
        "dinner_price_per_person_gbp": {"type": ["number", "null"]},
        "dinner_recurring_each_day": {"type": ["boolean", "null"]}
     },
        "required": ["change_summary", "include_place_ids", "exclude_place_ids", "add_interests", "remove_interests", "pace", "preferred_transport_modes", "daily_budget_per_person_gbp"], "additionalProperties": False}},
    {"type": "function", "name": "undo_last_change", "description": "Restore the previous saved itinerary as a new version. Does not delete version history.",
     "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}},
]


class ToolExecutor:
    def __init__(self, db: Session, trip_id: str):
        self.db = db
        self.trip_id = trip_id

    def execute(self, name: str, args: dict[str, Any]) -> dict:
        logger.info("agent_tool_call", extra={"tool_name": name, "trip_id": self.trip_id})
        if name == "search_places":
            found = search_places(args.get("query", ""), args.get("category"), args.get("limit", 10))
            return {"results": [{"id": p["id"], "name": p["name"], "category": p["category"],
                                 "neighborhood": p["neighborhood"], "tags": p["tags"]} for p in found]}
        if name == "get_place_details":
            place = get_place(args["place_id"])
            if not place:
                return {"error": "Place not found"}
            return {k: place.get(k) for k in ["id", "name", "category", "neighborhood", "entry_cost_per_person_gbp", "opening_hours", "opening_hours_status", "accessibility", "source_url"]}
        if name == "estimate_travel":
            origin = get_place(args["origin_place_id"])
            destination = get_place(args["destination_place_id"])
            if not origin or not destination:
                return {"error": "Both place IDs must exist in the Edinburgh catalog"}
            _, payload = get_current(self.db, self.trip_id)
            group_size = payload["request"]["group_size"]
            route = router.estimate(origin, destination, args["mode"], group_size)
            return route.__dict__
        if name == "apply_trip_change":
            clean_args = dict(args)
            dinner_venue = clean_args.pop("dinner_venue_name", None)
            dinner_time = clean_args.pop("dinner_start_time", None)
            dinner_price = clean_args.pop("dinner_price_per_person_gbp", None)
            dinner_recurring = clean_args.pop("dinner_recurring_each_day", True)
            if dinner_venue:
                _, current = get_current(self.db, self.trip_id)
                start_date = current["request"]["start_date"]
                t_str = dinner_time or "19:30"
                if len(t_str) == 5:
                    t_str = f"{t_str}:00"
                clean_args["dinner_booking"] = {
                    "venue_name": dinner_venue,
                    "location": "Edinburgh",
                    "start_time": t_str,
                    "duration_minutes": 90,
                    "price_per_person_gbp": dinner_price if dinner_price is not None else 30.0,
                    "booking_reference": "EDIN-CHAT-01",
                    "confirmed": True,
                    "confirmed_dates": [start_date],
                    "booking_references_by_date": {start_date: "EDIN-CHAT-01"},
                    "recurring_each_day": True if dinner_recurring is None else bool(dinner_recurring),
                }
            change = TripChange.model_validate(clean_args)
            version, payload = apply_change(self.db, self.trip_id, change)
            return {"version": version, "plan": payload["plan"], "change_summary": change.change_summary}
        if name == "undo_last_change":
            version, payload, restored_from = undo_change(self.db, self.trip_id)
            return {"version": version, "restored_from_version": restored_from, "plan": payload["plan"]}
        return {"error": f"Unknown tool: {name}"}