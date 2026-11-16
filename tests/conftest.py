from datetime import date, datetime, time
import pytest
from app.agent import openai_agent
from app.core.config import get_settings
from app.schemas.trips import TripCreate, DinnerBooking, FixedEvent


@pytest.fixture(autouse=True)
def no_live_services(monkeypatch):
    """Every test runs offline: no Groq or Google calls, and no model cached from an earlier test."""
    settings = get_settings()
    monkeypatch.setattr(settings, "openai_api_key", None, raising=False)
    monkeypatch.setattr(settings, "google_routes_api_key", None, raising=False)
    monkeypatch.setattr(openai_agent, "_RESOLVED_MODEL", None)


@pytest.fixture
def sample_trip():
    return TripCreate(
        start_date=date(2027, 5, 10), end_date=date(2027, 5, 11),
        group_size=4, daily_budget_per_person_gbp=80,
        interests=["history", "culture", "art", "nature"],
        pace="balanced", preferred_transport_modes=["walking", "bus", "taxi"],
        dinner_booking=DinnerBooking(venue_name="Example booked restaurant", location="Old Town, Edinburgh",
                                     start_time=time(19, 0), duration_minutes=90,
                                     price_per_person_gbp=25, booking_reference="DINNER-REF", confirmed=True),
        fixed_events=[FixedEvent(title="Train to Glasgow", event_type="train",
                                 start_at=datetime(2027, 5, 11, 14, 0),
                                 end_at=datetime(2027, 5, 11, 14, 30),
                                 location="Edinburgh Waverley", buffer_before_minutes=45, buffer_after_minutes=15)],
    )