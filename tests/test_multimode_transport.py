from datetime import date, time
import pytest
from app.schemas.trips import TripCreate, DinnerBooking
from app.services.scheduler import build_plan
from app.services.place_catalog import get_place
from app.services.routing import router


def visit_events(plan):
    return [e for day in plan["days"] for e in day["events"] if e["kind"] == "visit"]


def test_router_fare_and_duration_ordering_across_modes():
    origin = get_place("national-museum-scotland")
    dest = get_place("royal-botanic-garden")

    walk = router.estimate(origin, dest, "walking", group_size=4)
    bus = router.estimate(origin, dest, "bus", group_size=4)
    taxi = router.estimate(origin, dest, "taxi", group_size=4)

    assert walk.mode == "walking"
    assert bus.mode == "bus"
    assert taxi.mode == "taxi"

    assert walk.estimated_cost_per_person_gbp == 0
    assert bus.estimated_cost_per_person_gbp > 0
    assert taxi.estimated_cost_per_person_gbp > 0
    assert taxi.duration_minutes <= bus.duration_minutes <= walk.duration_minutes


def test_preferred_transport_priority_bus_first(sample_trip):
    payload = sample_trip.model_dump()
    payload["preferred_transport_modes"] = ["bus", "taxi", "walking"]
    plan = build_plan(TripCreate.model_validate(payload))

    legs = [e["travel_before"] for e in visit_events(plan) if e.get("travel_before")]
    assert legs, "Expected at least one inter-venue travel leg"
    assert any(leg["mode"] == "bus" for leg in legs)
    assert all(leg["mode"] in {"bus", "taxi", "walking"} for leg in legs)


def test_preferred_transport_priority_taxi_first(sample_trip):
    payload = sample_trip.model_dump()
    payload["preferred_transport_modes"] = ["taxi", "bus", "walking"]
    plan = build_plan(TripCreate.model_validate(payload))

    legs = [e["travel_before"] for e in visit_events(plan) if e.get("travel_before")]
    assert legs, "Expected at least one inter-venue travel leg"
    assert any(leg["mode"] == "taxi" for leg in legs)


def test_walking_only_respects_daily_walking_cap():
    trip = TripCreate(
        start_date=date(2027, 6, 1),
        end_date=date(2027, 6, 2),
        group_size=2,
        daily_budget_per_person_gbp=100,
        interests=["museum", "art", "history", "garden"],
        pace="balanced",
        preferred_transport_modes=["walking"],
        accessibility_profiles=[
            {
                "traveller_id": "p1",
                "max_walking_km_per_day": 1.5,
            }
        ],
    )
    plan = build_plan(trip)
    for day in plan["days"]:
        assert day["budget"]["walking_distance_km"] <= 1.5
        for ev in day["events"]:
            if ev.get("travel_before"):
                assert ev["travel_before"]["mode"] == "walking"
                assert ev["travel_before"]["estimated_cost_per_person_gbp"] == 0


def test_bus_and_taxi_fares_stay_within_daily_budget():
    trip = TripCreate(
        start_date=date(2027, 6, 10),
        end_date=date(2027, 6, 11),
        group_size=2,
        daily_budget_per_person_gbp=35,
        interests=["museum", "art", "garden", "park"],
        pace="packed",
        preferred_transport_modes=["taxi", "bus"],
        dinner_booking=DinnerBooking(
            venue_name="Old Town Bistro",
            location="Old Town, Edinburgh",
            start_time=time(19, 30),
            duration_minutes=90,
            price_per_person_gbp=15,
            confirmed=True,
        ),
    )
    plan = build_plan(trip)
    for day in plan["days"]:
        assert day["budget"]["known_estimated_cost_per_person"] <= 35