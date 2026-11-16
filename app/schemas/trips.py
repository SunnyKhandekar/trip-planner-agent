from datetime import date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class AccessibilityProfile(BaseModel):
    traveller_id: str = Field(min_length=1, max_length=40)
    step_free_required: bool = False
    wheelchair_access_required: bool = False
    avoid_stairs: bool = False
    max_walking_km_per_day: float | None = Field(default=None, ge=0.1, le=30)
    needs_seating_breaks: bool = False
    hearing_loop_required: bool = False
    visual_support_required: bool = False
    quiet_space_required: bool = False
    other_requirements: list[str] = Field(default_factory=list, max_length=10)


class DinnerBooking(BaseModel):
    venue_name: str = Field(min_length=1, max_length=120)
    location: str | None = Field(default=None, max_length=250)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    start_time: time
    duration_minutes: int = Field(default=90, ge=30, le=240)
    price_per_person_gbp: float | None = Field(default=None, ge=0, le=1000)
    booking_reference: str | None = Field(default=None, max_length=100)
    confirmed: bool = False
    confirmed_dates: list[date] = Field(default_factory=list, max_length=14)
    booking_references_by_date: dict[str, str] = Field(default_factory=dict)
    recurring_each_day: bool = True

    @model_validator(mode="after")
    def validate_coordinates(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Dinner venue latitude and longitude must be supplied together")
        return self


class FixedEvent(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    event_type: Literal["train", "ticket", "booking", "other"] = "other"
    start_at: datetime
    end_at: datetime
    location: str | None = Field(default=None, max_length=250)
    location_latitude: float | None = Field(default=None, ge=-90, le=90)
    location_longitude: float | None = Field(default=None, ge=-180, le=180)
    buffer_before_minutes: int | None = Field(default=None, ge=0, le=240)
    buffer_after_minutes: int | None = Field(default=None, ge=0, le=240)

    @model_validator(mode="after")
    def validate_times(self):
        tz = ZoneInfo("Europe/London")
        start = self.start_at.astimezone(tz) if self.start_at.tzinfo else self.start_at
        end = self.end_at.astimezone(tz) if self.end_at.tzinfo else self.end_at
        if end <= start:
            raise ValueError("end_at must be later than start_at")
        if end.date() != start.date():
            raise ValueError("Fixed events must start and end on the same Edinburgh local date")
        if (self.location_latitude is None) != (self.location_longitude is None):
            raise ValueError("Fixed-event latitude and longitude must be supplied together")
        if self.buffer_before_minutes is None:
            self.buffer_before_minutes = 45 if self.event_type == "train" else 10
        if self.buffer_after_minutes is None:
            self.buffer_after_minutes = 15 if self.event_type == "train" else 5
        return self


class TripCreate(BaseModel):
    model_config = ConfigDict(use_enum_values=True)
    city: Literal["Edinburgh"] = "Edinburgh"
    start_date: date
    end_date: date
    group_size: int = Field(ge=1, le=10)
    daily_budget_per_person_gbp: float = Field(gt=0, le=5000)
    interests: list[str] = Field(default_factory=lambda: ["history", "culture", "scenery"], max_length=15)
    pace: Literal["relaxed", "balanced", "packed"] = "balanced"
    preferred_transport_modes: list[Literal["walking", "bus", "taxi"]] = Field(
        default_factory=lambda: ["walking", "bus", "taxi"], min_length=1
    )
    accessibility_profiles: list[AccessibilityProfile] = Field(default_factory=list, max_length=10)
    dinner_booking: DinnerBooking | None = None
    fixed_events: list[FixedEvent] = Field(default_factory=list, max_length=30)
    allow_unverified_opening_hours: bool = True

    @field_validator("interests")
    @classmethod
    def normalize_interests(cls, values):
        return list(dict.fromkeys(v.strip().lower() for v in values if v.strip()))

    @model_validator(mode="after")
    def validate_trip(self):
        if self.end_date < self.start_date:
            raise ValueError("end_date must be on or after start_date")
        if (self.end_date - self.start_date).days + 1 > 14:
            raise ValueError("Trips are limited to 14 calendar days in this MVP")
        if len(self.accessibility_profiles) > self.group_size:
            raise ValueError("There cannot be more accessibility profiles than travellers")
        ids = [p.traveller_id for p in self.accessibility_profiles]
        if len(ids) != len(set(ids)):
            raise ValueError("traveller_id values must be unique")

        local_events = []
        tz = ZoneInfo("Europe/London")
        for event in self.fixed_events:
            start = event.start_at.astimezone(tz) if event.start_at.tzinfo else event.start_at
            end = event.end_at.astimezone(tz) if event.end_at.tzinfo else event.end_at
            if start.date() < self.start_date or end.date() > self.end_date:
                raise ValueError("Fixed events must fall within the trip date range")
            local_events.append((event, start, end))

        dinner = self.dinner_booking
        if dinner is not None:
            if any(day < self.start_date or day > self.end_date for day in dinner.confirmed_dates):
                raise ValueError("Dinner confirmed_dates must fall within the trip date range")
            for day_key in dinner.booking_references_by_date:
                try:
                    parsed_day = date.fromisoformat(day_key)
                except ValueError as exc:
                    raise ValueError("Dinner booking reference keys must use YYYY-MM-DD dates") from exc
                if parsed_day < self.start_date or parsed_day > self.end_date:
                    raise ValueError("Dinner booking reference dates must fall within the trip")

        def protected_window(event, start_dt, end_dt):
            start = start_dt.hour * 60 + start_dt.minute
            end = end_dt.hour * 60 + end_dt.minute
            if event.event_type == "train":
                start -= event.buffer_before_minutes
                end += event.buffer_after_minutes
            return max(0, start), min(24 * 60, end)

        for index, (event, local_start, local_end) in enumerate(local_events):
            a_start, a_end = protected_window(event, local_start, local_end)
            for other, other_start, other_end in local_events[index + 1:]:
                if local_start.date() == other_start.date():
                    b_start, b_end = protected_window(other, other_start, other_end)
                    if a_start < b_end and b_start < a_end:
                        raise ValueError(f"Fixed commitments or train buffers conflict: {event.title} / {other.title}")
            if dinner is not None and dinner.recurring_each_day:
                dinner_start = dinner.start_time.hour * 60 + dinner.start_time.minute
                dinner_end = dinner_start + dinner.duration_minutes
                if a_start < dinner_end and dinner_start < a_end:
                    raise ValueError(f"Fixed commitment or train buffer conflicts with dinner: {event.title}")
        return self


class TripChange(BaseModel):
    change_summary: str = Field(min_length=3, max_length=500)
    include_place_ids: list[str] = Field(default_factory=list, max_length=40)
    exclude_place_ids: list[str] = Field(default_factory=list, max_length=40)
    add_interests: list[str] = Field(default_factory=list, max_length=10)
    remove_interests: list[str] = Field(default_factory=list, max_length=10)
    pace: Literal["relaxed", "balanced", "packed"] | None = None
    preferred_transport_modes: list[Literal["walking", "bus", "taxi"]] | None = None
    daily_budget_per_person_gbp: float | None = Field(default=None, gt=0, le=5000)
    dinner_booking: DinnerBooking | None = None

    @model_validator(mode="after")
    def validate_place_changes(self):
        if set(self.include_place_ids) & set(self.exclude_place_ids):
            raise ValueError("A place cannot be both included and excluded in the same change")
        return self


class AgentChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class TripResponse(BaseModel):
    trip_id: str
    version: int
    plan: dict