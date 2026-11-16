"""Small synthetic comparison: constraint-aware scheduler vs a naive prompt-only baseline.
This is not an LLM benchmark; the baseline deliberately models a common unguarded itinerary failure mode.
"""
import json
import sys
import os

# Adds the project root directory to sys.path so 'app' can always be imported
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from datetime import date, datetime, time, timedelta
from pathlib import Path
from app.schemas.trips import TripCreate, DinnerBooking, FixedEvent, AccessibilityProfile
from app.services.scheduler import build_plan
from app.services.place_catalog import get_place


def overlaps(a_start, a_end, b_start, b_end):
    return a_start < b_end and b_start < a_end


def minutes(value):
    h, m = map(int, value.split(":"))
    return h * 60 + m


def baseline_plan(trip: TripCreate):
    # Naive response-style planner: fills fixed time blocks with popular places,
    # does not consult access metadata, prices, live hours or protect commitments.
    ids = ["edinburgh-castle", "arthurs-seat", "national-museum-scotland", "scott-monument", "camera-obscura"]
    output = []
    slots = [(9*60, 10*60+30), (10*60+45, 12*60+15), (12*60+30, 14*60),
             (14*60+15, 15*60+45), (16*60, 17*60+30)]
    for day_number in range((trip.end_date - trip.start_date).days + 1):
        day = trip.start_date + timedelta(days=day_number)
        events = []
        for i, (start, end) in enumerate(slots):
            place = get_place(ids[i])
            events.append({"place_id": place["id"], "start": start, "end": end,
                           "access": place["accessibility"], "entry": place["entry_cost_per_person_gbp"]})
        output.append({"date": day.isoformat(), "events": events})
    return output


def evaluate_one(trip: TripCreate):
    candidate = build_plan(trip)
    baseline = baseline_plan(trip)
    base_train_violations = 0
    base_missing_train_transfers = 0
    base_access_violations = 0
    base_budget_overruns = 0
    base_missing_dinners = 0
    for d in baseline:
        for event in d["events"]:
            for fixed in trip.fixed_events:
                if fixed.start_at.date().isoformat() == d["date"]:
                    protected_start = minutes(fixed.start_at.strftime("%H:%M")) - fixed.buffer_before_minutes
                    protected_end = minutes(fixed.end_at.strftime("%H:%M")) + fixed.buffer_after_minutes
                    if overlaps(event["start"], event["end"], protected_start, protected_end):
                        base_train_violations += 1
            if any(p.step_free_required for p in trip.accessibility_profiles):
                if event["access"].get("step_free_access") is not True:
                    base_access_violations += 1
        if any(f.event_type == "train" for f in trip.fixed_events):
            base_missing_train_transfers += 1  # baseline never routes the final attraction to the station
        if not trip.dinner_booking.recurring_each_day:
            base_missing_dinners += 1
        else:
            # Baseline emits no dinner event even though a booking slot must be protected.
            base_missing_dinners += 1
        known_cost = sum((e["entry"] or 0.0) for e in d["events"])
        if known_cost + (trip.dinner_booking.price_per_person_gbp or 0.0) > trip.daily_budget_per_person_gbp:
            base_budget_overruns += 1

    planner_train_violations = 0
    planner_train_transfer_violations = 0
    planner_access_violations = 0
    planner_budget_overruns = 0
    planner_missing_dinners = 0
    for day in candidate["days"]:
        events = day["events"]
        dinners = [e for e in events if e["kind"] == "fixed_dinner"]
        if trip.dinner_booking.recurring_each_day and not dinners:
            planner_missing_dinners += 1
        for event in events:
            if event["kind"] == "visit":
                for fixed in trip.fixed_events:
                    if fixed.start_at.date().isoformat() == day["date"]:
                        ps = minutes(fixed.start_at.strftime("%H:%M")) - (fixed.buffer_before_minutes if fixed.event_type == "train" else 0)
                        pe = minutes(fixed.end_at.strftime("%H:%M")) + (fixed.buffer_after_minutes if fixed.event_type == "train" else 0)
                        if overlaps(minutes(event["start_time"]), minutes(event["end_time"]), ps, pe):
                            planner_train_violations += 1
                        transfer = event.get("travel_to_next_commitment")
                        if fixed.event_type == "train" and transfer and transfer.get("target") == fixed.title:
                            if minutes(event["end_time"]) + transfer["duration_minutes"] > ps:
                                planner_train_transfer_violations += 1
                if any(p.step_free_required for p in trip.accessibility_profiles) and event["accessibility"].get("step_free_access") is not True:
                    planner_access_violations += 1
        if day["budget"]["within_budget"] is False:
            planner_budget_overruns += 1

    return {
        "baseline": {"train_buffer_conflicts": base_train_violations, "unverified_train_transfers": base_missing_train_transfers,
                     "accessibility_violations": base_access_violations, "budget_overrun_days": base_budget_overruns,
                     "missing_dinner_slots": base_missing_dinners},
        "constraint_aware": {"train_buffer_conflicts": planner_train_violations, "unverified_train_transfers": planner_train_transfer_violations,
                             "accessibility_violations": planner_access_violations, "budget_overrun_days": planner_budget_overruns,
                             "missing_dinner_slots": planner_missing_dinners},
        "planner_visit_count": candidate["summary"]["scheduled_visits"],
        "planner_unknown_opening_hours_flags": sum(1 for day in candidate["days"] for e in day["events"] if e.get("opening_hours_needs_verification")),
    }


def main():
    scenarios = []
    for i in range(10):
        day = date(2027, 6, 1) + timedelta(days=i)
        train_start = datetime.combine(day, time(13 + (i % 2), 0))
        trip = TripCreate(
            start_date=day, end_date=day, group_size=(i % 10) + 1,
            daily_budget_per_person_gbp=35 + i * 5,
            interests=["history", "art", "culture", "nature"],
            pace=["relaxed", "balanced", "packed"][i % 3],
            preferred_transport_modes=["walking", "bus", "taxi"],
            accessibility_profiles=[AccessibilityProfile(traveller_id="access-1", step_free_required=True)] if i % 2 == 0 else [],
            dinner_booking=DinnerBooking(venue_name="Fixed dinner", start_time=time(19, 0),
                                         duration_minutes=90, price_per_person_gbp=18, confirmed=True,
                                         booking_reference=f"REF-{i}"),
            fixed_events=[FixedEvent(title="Train departure", event_type="train", start_at=train_start,
                                     end_at=train_start + timedelta(minutes=30), location="Edinburgh Waverley",
                                     buffer_before_minutes=45, buffer_after_minutes=15)],
        )
        scenarios.append(evaluate_one(trip))

    keys = ["train_buffer_conflicts", "unverified_train_transfers", "accessibility_violations", "budget_overrun_days", "missing_dinner_slots"]
    report = {"benchmark": "synthetic_10_scenario_comparison", "baseline_description": "Naive fixed-block itinerary that does not enforce constraints",
              "constraint_aware_description": "Deterministic scheduler with access filters, budget checks and locked event buffers",
              "scenarios": scenarios, "aggregate": {}}
    for key in keys:
        report["aggregate"][key] = {
            "baseline_total": sum(s["baseline"][key] for s in scenarios),
            "constraint_aware_total": sum(s["constraint_aware"][key] for s in scenarios),
        }
    out = Path(__file__).resolve().parents[1] / "evaluation_results.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report["aggregate"], indent=2))
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
