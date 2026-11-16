from __future__ import annotations
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo
from app.schemas.trips import TripCreate
from app.services.place_catalog import load_places, access_compatibility
from app.services.routing import RouteEstimate, router

CITY_CENTRE = {"id": "city-centre", "name": "Edinburgh city centre", "latitude": 55.9500, "longitude": -3.1900}
DAY_START = time(9, 0)
DAY_END = time(17, 30)
UK_TZ = ZoneInfo("Europe/London")

KNOWN_LOCATIONS = {
    "edinburgh waverley": {"id": "edinburgh-waverley", "name": "Edinburgh Waverley", "latitude": 55.9522, "longitude": -3.1890},
    "waverley": {"id": "edinburgh-waverley", "name": "Edinburgh Waverley", "latitude": 55.9522, "longitude": -3.1890},
    "edinburgh waverley station": {"id": "edinburgh-waverley", "name": "Edinburgh Waverley", "latitude": 55.9522, "longitude": -3.1890},
    "haymarket": {"id": "haymarket-station", "name": "Haymarket Station", "latitude": 55.9459, "longitude": -3.2186},
    "haymarket station": {"id": "haymarket-station", "name": "Haymarket Station", "latitude": 55.9459, "longitude": -3.2186},
    "edinburgh airport": {"id": "edinburgh-airport", "name": "Edinburgh Airport", "latitude": 55.9500, "longitude": -3.3725},
}


def _edinburgh_local(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(UK_TZ).replace(tzinfo=None)


def _to_minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def _from_minutes(value: int) -> time:
    value = max(0, min(24 * 60 - 1, value))
    return time(value // 60, value % 60)


def _pace_duration(base: int, pace: str) -> int:
    factor = {"relaxed": 1.2, "balanced": 1.0, "packed": 0.85}[pace]
    return max(25, int(base * factor / 5) * 5)


def _hours_status(place: dict, day: date, start: time, end: time) -> tuple[str, bool]:
    hours = place.get("opening_hours")
    if not hours:
        return "unverified", True
    day_name = day.strftime("%A").lower()
    window = hours.get(day_name)
    if not window:
        return "closed_or_not_listed", False
    try:
        opens = time.fromisoformat(window[0])
        closes = time.fromisoformat(window[1])
        return ("open", False) if _to_minutes(start) >= _to_minutes(opens) and _to_minutes(end) <= _to_minutes(closes) else ("outside_opening_hours", False)
    except (ValueError, TypeError, IndexError):
        return "unverified", True


def _subtract_busy(start: int, end: int, busy: list[tuple[int, int]]) -> list[tuple[int, int]]:
    free = [(start, end)]
    for b_start, b_end in sorted(busy):
        updated = []
        for left, right in free:
            if b_end <= left or b_start >= right:
                updated.append((left, right))
            else:
                if left < b_start:
                    updated.append((left, b_start))
                if b_end < right:
                    updated.append((b_end, right))
        free = updated
    return [(a, b) for a, b in free if b > a]


def _min_walk_limit(profiles: list[dict]) -> float | None:
    limits = [p["max_walking_km_per_day"] for p in profiles if p.get("max_walking_km_per_day") is not None]
    return min(limits) if limits else None


def _point_for_location(name: str | None, latitude: float | None = None, longitude: float | None = None) -> dict | None:
    if latitude is not None and longitude is not None:
        return {"id": "fixed-destination", "name": name or "Fixed destination", "latitude": latitude, "longitude": longitude}
    normalized = (name or "").strip().lower()
    if normalized in KNOWN_LOCATIONS:
        return KNOWN_LOCATIONS[normalized]
    for place in load_places():
        if normalized and normalized == place["name"].lower():
            return place
    return None


def _choose_route(origin: dict, destination: dict, modes: list[str], group_size: int,
                  walked_today: float, max_walk: float | None, current_day: date, cursor_minutes: int) -> RouteEstimate | None:
    estimates = []
    departure_at = datetime.combine(current_day, _from_minutes(cursor_minutes)).replace(tzinfo=UK_TZ)
    for mode in modes:
        estimate = router.estimate(origin, destination, mode, group_size, departure_at=departure_at)
        if mode == "walking" and max_walk is not None and walked_today + estimate.distance_km > max_walk:
            continue
        estimates.append(estimate)
    if not estimates:
        return None
    return estimates[0]


def _fastest_route(origin: dict, destination: dict, modes: list[str], group_size: int,
                   walked_today: float, max_walk: float | None, current_day: date,
                   departure_minute: int) -> RouteEstimate | None:
    estimates = []
    departure_at = datetime.combine(current_day, _from_minutes(departure_minute)).replace(tzinfo=UK_TZ)
    for order, mode in enumerate(modes):
        estimate = router.estimate(origin, destination, mode, group_size, departure_at=departure_at)
        if mode == "walking" and max_walk is not None and walked_today + estimate.distance_km > max_walk:
            continue
        estimates.append((estimate.duration_minutes, order, estimate))
    if not estimates:
        return None
    estimates.sort(key=lambda item: (item[0], item[1]))
    return estimates[0][2]


def _route_payload(route: RouteEstimate, target_title: str) -> dict:
    return {
        "target": target_title, "mode": route.mode, "duration_minutes": route.duration_minutes,
        "distance_km": route.distance_km, "estimated_cost_per_person_gbp": route.estimated_cost_per_person_gbp,
        "source": route.source, "confidence": route.confidence, "note": route.note,
    }


def build_plan(trip: TripCreate, exclude_place_ids: set[str] | None = None, required_place_ids: set[str] | None = None) -> dict[str, Any]:
    blocked = exclude_place_ids or set()
    required_ids = required_place_ids or set()
    places = [p for p in load_places() if p["id"] not in blocked]
    profiles = [p.model_dump() for p in trip.accessibility_profiles]
    max_walk = _min_walk_limit(profiles)
    budget_cap = round(trip.daily_budget_per_person_gbp, 2)
    total_group_budget = round(budget_cap * trip.group_size, 2)
    all_days: list[dict[str, Any]] = []
    global_warnings: list[str] = []
    scheduled_ids: set[str] = set()
    scheduled_count = 0
    locked_count = 0
    excluded_access: dict[str, list[str]] = {}

    day_count = (trip.end_date - trip.start_date).days + 1
    for day_index in range(day_count):
        current_day = trip.start_date + timedelta(days=day_index)
        day_events: list[dict[str, Any]] = []
        busy: list[tuple[int, int]] = []
        day_warnings: list[str] = []
        unknown_cost_items = 0
        known_cost_per_person = 0.0
        walked_km = 0.0
        commitments: list[dict] = []

        for fixed in trip.fixed_events:
            fixed_start = _edinburgh_local(fixed.start_at)
            fixed_end = _edinburgh_local(fixed.end_at)
            if fixed_start.date() != current_day:
                continue
            start_m = _to_minutes(fixed_start.time())
            end_m = _to_minutes(fixed_end.time())
            protected_start = max(0, start_m - fixed.buffer_before_minutes)
            protected_end = min(24 * 60, end_m + fixed.buffer_after_minutes)
            point = _point_for_location(fixed.location, fixed.location_latitude, fixed.location_longitude)
            busy.append((protected_start, protected_end))
            commitments.append({"title": fixed.title, "actual_start": start_m, "deadline": protected_start,
                                "protected_end": protected_end, "point": point, "kind": fixed.event_type,
                                "buffer_before": fixed.buffer_before_minutes})
            day_events.append({
                "kind": "fixed_commitment", "title": fixed.title, "event_type": fixed.event_type,
                "start_time": fixed_start.strftime("%H:%M"), "end_time": fixed_end.strftime("%H:%M"),
                "location": fixed.location, "locked": True,
                "protected_start_time": _from_minutes(protected_start).strftime("%H:%M"),
                "protected_end_time": _from_minutes(protected_end).strftime("%H:%M"),
                "buffer_before_minutes": fixed.buffer_before_minutes,
                "buffer_after_minutes": fixed.buffer_after_minutes,
                "budget_cost_per_person_gbp": 0.0,
            })
            locked_count += 1
            if fixed.event_type == "train" and point is None:
                day_warnings.append(f"Train station '{fixed.location or 'not supplied'}' is not mapped. Its time/buffer is locked, but the final transfer journey cannot be checked; provide coordinates.")
            elif fixed.event_type in {"booking", "ticket"} and point is None:
                day_warnings.append(f"Transfer time to fixed booking '{fixed.title}' is not checked; provide destination coordinates.")

        dinner = trip.dinner_booking
        if dinner is not None and dinner.recurring_each_day:
            dinner_start = _to_minutes(dinner.start_time)
            dinner_end = min(24 * 60, dinner_start + dinner.duration_minutes)
            dinner_point = _point_for_location(dinner.location or dinner.venue_name, dinner.latitude, dinner.longitude)
            busy.append((dinner_start, dinner_end))
            commitments.append({"title": f"Dinner — {dinner.venue_name}", "actual_start": dinner_start,
                                "deadline": max(0, dinner_start - 15), "protected_end": dinner_end,
                                "point": dinner_point, "kind": "dinner", "buffer_before": 15})
            date_key = current_day.isoformat()
            date_reference = dinner.booking_references_by_date.get(date_key)
            booking_confirmed = bool(dinner.confirmed and dinner.booking_reference) or current_day in dinner.confirmed_dates or bool(date_reference)
            day_events.append({
                "kind": "fixed_dinner", "title": f"Dinner — {dinner.venue_name}",
                "start_time": dinner.start_time.strftime("%H:%M"),
                "end_time": _from_minutes(dinner_end).strftime("%H:%M"),
                "location": dinner.location, "locked": True,
                "booking_confirmed": booking_confirmed,
                "booking_reference_present": bool(date_reference or dinner.booking_reference),
                "booking_reference": date_reference or dinner.booking_reference,
                "budget_cost_per_person_gbp": dinner.price_per_person_gbp,
            })
            locked_count += 1
            if dinner.price_per_person_gbp is None:
                unknown_cost_items += 1
                day_warnings.append("Dinner price is unknown; the daily budget cannot be fully verified.")
            else:
                known_cost_per_person += dinner.price_per_person_gbp
            if not booking_confirmed:
                day_warnings.append(f"Dinner slot is protected, but the reservation at {dinner.venue_name} is not confirmed for {date_key}.")
            if not date_reference and not dinner.booking_reference:
                day_warnings.append("Add a booking reference or date-specific confirmation before relying on this dinner slot.")
            if dinner_point is None:
                day_warnings.append("Dinner time is locked, but the route to the restaurant is not checked; add its latitude/longitude.")

        day_start_m, day_end_m = _to_minutes(DAY_START), _to_minutes(DAY_END)
        free_intervals = _subtract_busy(day_start_m, day_end_m, busy)
        compatible: list[dict] = []
        for place in places:
            if place["id"] in scheduled_ids:
                continue
            okay, reasons = access_compatibility(place, profiles)
            if not okay:
                excluded_access[place["id"]] = reasons
                continue
            compatible.append(place)

        commitments.sort(key=lambda item: item["deadline"])
        for interval_start, interval_end in free_intervals:
            cursor = interval_start
            preceding = [c for c in commitments if c["protected_end"] <= interval_start]
            preceding.sort(key=lambda item: item["protected_end"])
            current_location = preceding[-1]["point"] if preceding and preceding[-1]["point"] else CITY_CENTRE
            break_minutes = {"relaxed": 20, "balanced": 15, "packed": 10}[trip.pace]
            if any(profile.get("needs_seating_breaks") for profile in profiles):
                break_minutes = max(break_minutes, 25)
            last_visit_event = None
            provisional_transfer: RouteEstimate | None = None
            provisional_target: str | None = None

            while cursor + 45 <= interval_end:
                choices = []
                for place in compatible:
                    if place["id"] in scheduled_ids:
                        continue
                    overlap = len(set(place["tags"]) & set(trip.interests))
                    if not overlap and trip.interests and place["id"] not in required_ids:
                        continue
                    route = _choose_route(current_location, place, trip.preferred_transport_modes,
                                          trip.group_size, walked_km, max_walk, current_day, cursor)
                    if route is None:
                        continue
                    visit_minutes = _pace_duration(place["visit_duration_minutes"], trip.pace)
                    arrival = cursor + route.duration_minutes
                    finish = arrival + visit_minutes
                    if finish > interval_end:
                        continue
                    status, unverified_hours = _hours_status(place, current_day, _from_minutes(arrival), _from_minutes(finish))
                    if status in {"outside_opening_hours", "closed_or_not_listed"}:
                        continue
                    if unverified_hours and not trip.allow_unverified_opening_hours:
                        continue

                    next_commitment = next((c for c in commitments if c["deadline"] >= finish), None)
                    onward_route = None
                    onward_cost = 0.0
                    onward_target = None
                    walking_used = walked_km + (route.distance_km if route.mode == "walking" else 0.0)
                    if next_commitment and next_commitment["point"]:
                        onward_route = _fastest_route(place, next_commitment["point"], trip.preferred_transport_modes,
                                                      trip.group_size, walking_used, max_walk, current_day, finish)
                        if onward_route is None or finish + onward_route.duration_minutes > next_commitment["deadline"]:
                            continue
                        onward_cost = onward_route.estimated_cost_per_person_gbp
                        onward_target = next_commitment["title"]

                    entry_cost = place.get("entry_cost_per_person_gbp")
                    visit_cost = (entry_cost if entry_cost is not None else 0.0) + route.estimated_cost_per_person_gbp
                    total_candidate_cost = visit_cost + onward_cost
                    if known_cost_per_person + total_candidate_cost > budget_cap:
                        continue
                    score = overlap * 100 - route.duration_minutes * 0.8 - total_candidate_cost * 1.2
                    if onward_route:
                        score -= onward_route.duration_minutes * 0.6
                    if place["category"] == "park" and "nature" in trip.interests:
                        score += 8
                    if place["id"] in required_ids:
                        score += 1000
                    choices.append((score, place, route, visit_minutes, arrival, finish, status,
                                    unverified_hours, visit_cost, onward_route, onward_target, onward_cost))

                if not choices:
                    break
                choices.sort(key=lambda item: item[0], reverse=True)
                (_, place, route, visit_minutes, arrival, finish, hours_status, hours_unverified,
                 visit_cost, onward_route, onward_target, onward_cost) = choices[0]

                if last_visit_event is not None:
                    last_visit_event.pop("travel_to_next_commitment", None)
                    last_visit_event["budget_cost_per_person_gbp"] = last_visit_event["visit_and_arrival_travel_cost_per_person_gbp"]

                entry_cost = place.get("entry_cost_per_person_gbp")
                if entry_cost is None:
                    unknown_cost_items += 1
                    day_warnings.append(f"Entry price is unknown for {place['name']}; confirm before travel.")
                else:
                    known_cost_per_person += entry_cost
                known_cost_per_person += route.estimated_cost_per_person_gbp
                if route.mode == "walking":
                    walked_km += route.distance_km

                visit_event = {
                    "kind": "visit", "place_id": place["id"], "title": place["name"],
                    "category": place["category"], "neighborhood": place["neighborhood"],
                    "start_time": _from_minutes(arrival).strftime("%H:%M"),
                    "end_time": _from_minutes(finish).strftime("%H:%M"),
                    "locked": False,
                    "travel_before": {
                        "mode": route.mode, "duration_minutes": route.duration_minutes,
                        "distance_km": route.distance_km,
                        "estimated_cost_per_person_gbp": route.estimated_cost_per_person_gbp,
                        "source": route.source, "confidence": route.confidence, "note": route.note,
                    },
                    "entry_cost_per_person_gbp": entry_cost,
                    "visit_and_arrival_travel_cost_per_person_gbp": round(visit_cost, 2),
                    "budget_cost_per_person_gbp": round(visit_cost, 2),
                    "opening_hours_status": hours_status,
                    "opening_hours_needs_verification": hours_unverified,
                    "accessibility": place["accessibility"],
                    "source_url": place["source_url"],
                }
                if onward_route and onward_target:
                    visit_event["travel_to_next_commitment"] = _route_payload(onward_route, onward_target)
                day_events.append(visit_event)
                last_visit_event = visit_event
                provisional_transfer = onward_route
                provisional_target = onward_target
                if hours_unverified:
                    day_warnings.append(f"Opening hours for {place['name']} are not verified for {current_day.isoformat()}.")
                if route.confidence == "low":
                    day_warnings.append(f"Travel time to {place['name']} is an estimate, not a live route.")
                scheduled_ids.add(place["id"])
                compatible = [p for p in compatible if p["id"] != place["id"]]
                scheduled_count += 1
                current_location = place
                cursor = finish + break_minutes

            if last_visit_event is not None and provisional_transfer is not None:
                known_cost_per_person += provisional_transfer.estimated_cost_per_person_gbp
                last_visit_event["budget_cost_per_person_gbp"] = round(
                    last_visit_event["visit_and_arrival_travel_cost_per_person_gbp"] + provisional_transfer.estimated_cost_per_person_gbp, 2)
                if provisional_transfer.mode == "walking":
                    walked_km += provisional_transfer.distance_km
                if provisional_transfer.confidence == "low":
                    day_warnings.append(f"Transfer from {last_visit_event['title']} to {provisional_target} is estimated, not a live route.")

        day_events.sort(key=lambda e: e["start_time"])
        budget_known_group = round(known_cost_per_person * trip.group_size, 2)
        within_budget = False if known_cost_per_person > budget_cap else (None if unknown_cost_items else True)
        if within_budget is False:
            day_warnings.append("Known estimated costs exceed the per-person daily budget.")
        elif within_budget is None:
            day_warnings.append("Budget status is incomplete because at least one cost is unknown.")
        if max_walk is not None and walked_km > max_walk:
            day_warnings.append("Estimated walking exceeds the most restrictive traveller walking limit, including final transfers.")
        if not any(e["kind"] == "visit" for e in day_events):
            day_warnings.append("No tourist visits fit the available time and current constraints; loosen preferences or add verified access/opening data.")

        all_days.append({
            "date": current_day.isoformat(), "events": day_events,
            "budget": {
                "currency": "GBP", "per_person_daily_cap": budget_cap,
                "group_daily_cap": total_group_budget,
                "known_estimated_cost_per_person": round(known_cost_per_person, 2),
                "known_estimated_group_cost": budget_known_group,
                "unknown_cost_items": unknown_cost_items,
                "within_budget": within_budget,
                "walking_distance_km": round(walked_km, 2),
                "walking_limit_km": max_walk,
            },
            "warnings": list(dict.fromkeys(day_warnings)),
        })
        global_warnings.extend(day_warnings)

    has_recurring_dinner = bool(trip.dinner_booking and trip.dinner_booking.recurring_each_day)
    if not has_recurring_dinner:
        global_warnings.append("No recurring dinner slot was requested; dinner is not protected by this plan.")
    if not trip.fixed_events:
        global_warnings.append("No train or other fixed commitments were supplied. Add exact train times and stations to protect them.")
    if not profiles:
        global_warnings.append("No traveller accessibility profiles were supplied; the planner cannot apply individual access requirements.")
    if any(profile.get("other_requirements") for profile in profiles):
        global_warnings.append("One or more free-text accessibility requirements need manual venue review; they are stored but not automatically enforced by this MVP.")
    if any(profile.get("needs_seating_breaks") for profile in profiles):
        global_warnings.append("Additional 25-minute minimum breaks are inserted between scheduled visits for travellers requesting seating breaks.")
    missing_required = sorted(required_ids - scheduled_ids)
    if missing_required:
        global_warnings.append("Some requested places could not be scheduled because of time, opening-hours, accessibility or budget constraints: " + ", ".join(missing_required))
    global_warnings.append("The starter catalog contains 49 curated Edinburgh places. Venue opening hours and most access fields still need live or manual verification.")
    global_warnings.append("Budget totals exclude lodging, intercity rail tickets, meals other than the fixed dinner, and personal purchases.")

    return {
        "city": "Edinburgh", "currency": "GBP", "group_size": trip.group_size,
        "start_date": trip.start_date.isoformat(), "end_date": trip.end_date.isoformat(),
        "daily_budget_per_person_gbp": budget_cap,
        "group_daily_budget_gbp": total_group_budget,
        "days": all_days,
        "summary": {
            "scheduled_visits": scheduled_count, "locked_commitments": locked_count,
            "catalog_places": len(load_places()), "distinct_places_scheduled": len(scheduled_ids),
            "requested_place_ids": sorted(required_ids), "unfulfilled_requested_place_ids": missing_required,
            "global_warnings": list(dict.fromkeys(global_warnings)),
            "accessibility_exclusions": excluded_access,
        },
        "guardrails": {
            "fixed_events_are_locked": True,
            "recurring_dinner_slot_is_locked": has_recurring_dinner,
            "train_buffer_minutes_default": 45,
            "fixed_destination_transfer_is_checked_when_coordinates_are_known": True,
            "unknown_accessibility_is_not_assumed_accessible": True,
            "unknown_opening_hours_are_flagged": True,
            "unknown_costs_are_not_counted_as_free": True,
        },
    }