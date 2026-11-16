from datetime import date, time
import pytest
from pydantic import ValidationError
from app.schemas.trips import TripCreate, AccessibilityProfile
from app.services.scheduler import build_plan, _hours_status
from app.services.place_catalog import get_place, access_compatibility
from app.services.routing import router, haversine_km


def visit_events(plan):
    return [e for day in plan["days"] for e in day["events"] if e["kind"] == "visit"]


def test_catalog_has_at_least_40_places():
    from app.services.place_catalog import load_places
    assert len(load_places()) >= 40


def test_group_size_ten_is_accepted(sample_trip):
    payload = sample_trip.model_dump()
    payload["group_size"] = 10
    assert TripCreate.model_validate(payload).group_size == 10


def test_group_size_eleven_is_rejected(sample_trip):
    payload = sample_trip.model_dump()
    payload["group_size"] = 11
    with pytest.raises(ValidationError):
        TripCreate.model_validate(payload)


def test_accessibility_profiles_cannot_exceed_group(sample_trip):
    payload = sample_trip.model_dump()
    payload["accessibility_profiles"] = [
        {"traveller_id": f"p{i}", "step_free_required": True} for i in range(5)
    ]
    with pytest.raises(ValidationError):
        TripCreate.model_validate(payload)


def test_recurring_dinner_slot_exists_each_day(sample_trip):
    plan = build_plan(sample_trip)
    dinners = [e for d in plan["days"] for e in d["events"] if e["kind"] == "fixed_dinner"]
    assert len(dinners) == 2
    assert all(e["locked"] for e in dinners)
    assert {e["start_time"] for e in dinners} == {"19:00"}


def test_train_and_protection_buffer_are_preserved(sample_trip):
    plan = build_plan(sample_trip)
    day = plan["days"][1]
    train = next(e for e in day["events"] if e.get("event_type") == "train")
    assert train["start_time"] == "14:00"
    assert train["protected_start_time"] == "13:15"
    assert train["protected_end_time"] == "14:45"
    for event in visit_events({"days": [day]}):
        start, end = int(event["start_time"][:2]) * 60 + int(event["start_time"][3:]), int(event["end_time"][:2]) * 60 + int(event["end_time"][3:])
        assert end <= 13 * 60 + 15 or start >= 14 * 60 + 45


def test_access_needs_filter_out_unknown_and_inaccessible_places(sample_trip):
    payload = sample_trip.model_dump()
    payload["accessibility_profiles"] = [{"traveller_id": "wheelchair-user", "step_free_required": True}]
    trip = TripCreate.model_validate(payload)
    plan = build_plan(trip)
    for event in visit_events(plan):
        assert event["accessibility"]["step_free_access"] is True


def test_castle_is_not_marked_step_free():
    castle = get_place("edinburgh-castle")
    assert castle["accessibility"]["step_free_access"] is False


def test_national_museum_access_facts_are_grounded():
    museum = get_place("national-museum-scotland")
    assert museum["accessibility"]["step_free_access"] is True
    assert museum["opening_hours_status"] == "official_base_schedule"


def test_unknown_accessibility_is_not_treated_as_compatible():
    place = get_place("arthurs-seat")
    ok, reasons = access_compatibility(place, [{"traveller_id": "p1", "step_free_required": True}])
    assert ok is False
    assert reasons


def test_hours_checker_flags_unverified_place():
    place = get_place("royal-yacht-britannia")
    status, needs_check = _hours_status(place, date(2027, 5, 10), time(11, 0), time(12, 0))
    assert status == "unverified"
    assert needs_check is True


def test_allow_unverified_hours_can_be_disabled(sample_trip):
    payload = sample_trip.model_dump()
    payload["allow_unverified_opening_hours"] = False
    trip = TripCreate.model_validate(payload)
    plan = build_plan(trip)
    assert all(not e["opening_hours_needs_verification"] for e in visit_events(plan))


def test_known_costs_do_not_exceed_budget(sample_trip):
    payload = sample_trip.model_dump()
    payload["daily_budget_per_person_gbp"] = 25
    trip = TripCreate.model_validate(payload)
    plan = build_plan(trip)
    for day in plan["days"]:
        assert day["budget"]["known_estimated_cost_per_person"] <= 25


def test_group_daily_budget_is_per_person_times_group(sample_trip):
    plan = build_plan(sample_trip)
    assert plan["group_daily_budget_gbp"] == 320


def test_route_estimates_support_all_requested_modes():
    a, b = get_place("national-museum-scotland"), get_place("edinburgh-castle")
    for mode in ("walking", "bus", "taxi"):
        route = router.estimate(a, b, mode, 5)
        assert route.mode == mode
        assert route.duration_minutes > 0
        assert route.distance_km > 0


def test_haversine_same_point_is_zero():
    assert haversine_km(55.95, -3.19, 55.95, -3.19) == 0


def test_trip_dates_are_validated(sample_trip):
    payload = sample_trip.model_dump()
    payload["end_date"] = date(2027, 5, 9)
    with pytest.raises(ValidationError):
        TripCreate.model_validate(payload)


def test_trip_maximum_duration_is_14_days(sample_trip):
    payload = sample_trip.model_dump()
    payload["end_date"] = date(2027, 5, 25)
    with pytest.raises(ValidationError):
        TripCreate.model_validate(payload)


def test_no_duplicate_place_is_scheduled(sample_trip):
    plan = build_plan(sample_trip)
    ids = [e["place_id"] for e in visit_events(plan)]
    assert len(ids) == len(set(ids))


def test_fixed_dinner_not_confirmed_is_flagged(sample_trip):
    payload = sample_trip.model_dump()
    payload["dinner_booking"]["confirmed"] = False
    payload["dinner_booking"]["booking_reference"] = None
    plan = build_plan(TripCreate.model_validate(payload))
    assert any("not confirmed for" in w for w in plan["summary"]["global_warnings"])


def test_fixed_train_is_counted_as_locked_commitment(sample_trip):
    plan = build_plan(sample_trip)
    assert plan["summary"]["locked_commitments"] >= 3  # 2 dinners + train



def test_conflicting_train_buffer_and_other_booking_is_rejected(sample_trip):
    payload = sample_trip.model_dump()
    payload["fixed_events"].append({
        "title": "Timed museum entry", "event_type": "ticket",
        "start_at": "2027-05-11T14:30:00", "end_at": "2027-05-11T15:30:00",
        "location": "Edinburgh", "buffer_before_minutes": 0, "buffer_after_minutes": 0
    })
    with pytest.raises(ValidationError):
        TripCreate.model_validate(payload)


def test_dinner_date_specific_confirmation_is_respected(sample_trip):
    payload = sample_trip.model_dump()
    payload["dinner_booking"]["confirmed"] = False
    payload["dinner_booking"]["booking_reference"] = None
    payload["dinner_booking"]["confirmed_dates"] = [date(2027, 5, 10)]
    plan = build_plan(TripCreate.model_validate(payload))
    dinners = [e for d in plan["days"] for e in d["events"] if e["kind"] == "fixed_dinner"]
    assert dinners[0]["booking_confirmed"] is True
    assert dinners[1]["booking_confirmed"] is False


def test_seating_breaks_are_reported_and_accommodated(sample_trip):
    payload = sample_trip.model_dump()
    payload["accessibility_profiles"] = [{"traveller_id": "p1", "needs_seating_breaks": True}]
    plan = build_plan(TripCreate.model_validate(payload))
    assert any("25-minute minimum breaks" in w for w in plan["summary"]["global_warnings"])


def test_free_text_access_needs_are_flagged_for_manual_review(sample_trip):
    payload = sample_trip.model_dump()
    payload["accessibility_profiles"] = [{"traveller_id": "p1", "other_requirements": ["needs a specific type of assistance"]}]
    plan = build_plan(TripCreate.model_validate(payload))
    assert any("manual venue review" in w for w in plan["summary"]["global_warnings"])


def test_train_transfer_to_waverley_is_estimated_when_station_is_known(sample_trip):
    plan = build_plan(sample_trip)
    train_day = plan["days"][1]
    transfer_events = [e for e in visit_events({"days": [train_day]}) if e.get("travel_to_next_commitment")]
    assert transfer_events
    transfer = transfer_events[-1]["travel_to_next_commitment"]
    assert transfer["target"] == "Train to Glasgow"
    train = next(e for e in train_day["events"] if e.get("event_type") == "train")
    protected_start = int(train["protected_start_time"][:2]) * 60 + int(train["protected_start_time"][3:])
    visit_end = int(transfer_events[-1]["end_time"][:2]) * 60 + int(transfer_events[-1]["end_time"][3:])
    assert visit_end + transfer["duration_minutes"] <= protected_start


def test_custom_train_station_coordinates_are_supported(sample_trip):
    payload = sample_trip.model_dump()
    payload["fixed_events"][0]["location"] = "Small local station"
    payload["fixed_events"][0]["location_latitude"] = 55.95
    payload["fixed_events"][0]["location_longitude"] = -3.19
    plan = build_plan(TripCreate.model_validate(payload))
    train_day = plan["days"][1]
    assert any(e.get("travel_to_next_commitment", {}).get("target") == "Train to Glasgow" for e in visit_events({"days": [train_day]}))


def test_unknown_train_station_is_flagged(sample_trip):
    payload = sample_trip.model_dump()
    payload["fixed_events"][0]["location"] = "Unknown station"
    plan = build_plan(TripCreate.model_validate(payload))
    assert any("final transfer journey cannot be checked" in w for w in plan["days"][1]["warnings"])


def test_dinner_transfer_is_checked_when_coordinates_are_supplied(sample_trip):
    payload = sample_trip.model_dump()
    payload["dinner_booking"]["latitude"] = 55.95
    payload["dinner_booking"]["longitude"] = -3.19
    plan = build_plan(TripCreate.model_validate(payload))
    dinner_day = plan["days"][0]
    visits = visit_events({"days": [dinner_day]})
    assert visits
    assert visits[-1].get("travel_to_next_commitment", {}).get("target", "").startswith("Dinner")
    assert not any("route to the restaurant is not checked" in w for w in dinner_day["warnings"])


def test_awared_train_datetime_is_converted_to_edinburgh_local(sample_trip):
    payload = sample_trip.model_dump()
    payload["fixed_events"][0]["start_at"] = "2027-05-11T13:00:00+00:00"
    payload["fixed_events"][0]["end_at"] = "2027-05-11T13:30:00+00:00"
    trip = TripCreate.model_validate(payload)
    plan = build_plan(trip)
    train = next(e for e in plan["days"][1]["events"] if e.get("event_type") == "train")
    assert train["start_time"] == "14:00"  # British Summer Time


def test_non_train_fixed_event_gets_a_smaller_default_buffer():
    from app.schemas.trips import FixedEvent
    event = FixedEvent(title="Timed tour", event_type="booking",
                       start_at="2027-05-10T12:00:00", end_at="2027-05-10T13:00:00")
    assert event.buffer_before_minutes == 10
    assert event.buffer_after_minutes == 5


def test_same_place_cannot_be_included_and_excluded_in_one_change():
    from app.schemas.trips import TripChange
    with pytest.raises(ValidationError):
        TripChange(change_summary="Contradictory request", include_place_ids=["edinburgh-castle"],
                   exclude_place_ids=["edinburgh-castle"])
