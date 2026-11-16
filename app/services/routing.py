from dataclasses import dataclass
from math import asin, cos, radians, sin, sqrt, ceil
from typing import Any
from datetime import datetime
import httpx
from app.core.config import get_settings


@dataclass
class RouteEstimate:
    mode: str
    distance_km: float
    duration_minutes: int
    estimated_cost_per_person_gbp: float
    source: str
    confidence: str
    note: str


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * radius * asin(sqrt(a))


class Router:
    def __init__(self):
        self.settings = get_settings()

    def estimate(self, origin: dict[str, Any], destination: dict[str, Any], mode: str, group_size: int,
                 departure_at: datetime | None = None) -> RouteEstimate:
        if mode not in {"walking", "bus", "taxi"}:
            raise ValueError("Unsupported transport mode")
        if self.settings.google_routes_api_key:
            try:
                return self._google_routes(origin, destination, mode, group_size, departure_at)
            except (httpx.HTTPError, KeyError, ValueError, TypeError):
                # A failed live provider must not stop itinerary generation; visibly fall back.
                pass
        return self._heuristic(origin, destination, mode, group_size)

    def _google_routes(self, origin: dict, destination: dict, mode: str, group_size: int,
                       departure_at: datetime | None = None) -> RouteEstimate:
        travel_mode = {"walking": "WALK", "bus": "TRANSIT", "taxi": "DRIVE"}[mode]
        body = {
            "origin": {"location": {"latLng": {"latitude": origin["latitude"], "longitude": origin["longitude"]}}},
            "destination": {"location": {"latLng": {"latitude": destination["latitude"], "longitude": destination["longitude"]}}},
            "travelMode": travel_mode,
        }
        if travel_mode == "DRIVE":
            body["routingPreference"] = "TRAFFIC_AWARE"
        elif travel_mode == "TRANSIT":
            body["transitPreferences"] = {"allowedTravelModes": ["BUS"], "routingPreference": "FEWER_TRANSFERS"}
        if departure_at is not None and travel_mode in {"DRIVE", "TRANSIT"}:
            from zoneinfo import ZoneInfo
            local_departure = departure_at.replace(tzinfo=ZoneInfo("Europe/London")) if departure_at.tzinfo is None else departure_at.astimezone(ZoneInfo("Europe/London"))
            body["departureTime"] = local_departure.isoformat()
        headers = {
            "X-Goog-Api-Key": self.settings.google_routes_api_key,
            "X-Goog-FieldMask": "routes.duration,routes.distanceMeters",
            "Content-Type": "application/json",
        }
        with httpx.Client(timeout=8.0) as client:
            response = client.post(self.settings.google_routes_endpoint, json=body, headers=headers)
            response.raise_for_status()
            data = response.json()
        route = data["routes"][0]
        distance = float(route["distanceMeters"]) / 1000
        duration_seconds = int(str(route["duration"]).removesuffix("s"))
        cost = self._cost_per_person(mode, group_size)
        return RouteEstimate(mode, round(distance, 2), max(1, ceil(duration_seconds / 60)), cost,
                             "Google Routes API", "route_provider", "Route duration/distance from the configured provider; fare is a local estimate.")

    def _cost_per_person(self, mode: str, group_size: int) -> float:
        if mode == "walking":
            return 0.0
        if mode == "bus":
            return float(self.settings.bus_fare_per_person_gbp)
        vehicles = ceil(group_size / 4)  # assume up to four passengers per taxi for estimates
        return round(float(self.settings.taxi_fare_per_vehicle_gbp) * vehicles / group_size, 2)

    def _heuristic(self, origin: dict, destination: dict, mode: str, group_size: int) -> RouteEstimate:
        straight_line = haversine_km(origin["latitude"], origin["longitude"], destination["latitude"], destination["longitude"])
        distance = straight_line * (1.25 if mode == "walking" else 1.30)
        if mode == "walking":
            minutes = distance / 4.2 * 60
            note = "Straight-line distance adjusted by 1.25 and walking speed 4.2 km/h; not turn-by-turn navigation."
        elif mode == "bus":
            minutes = distance / 16 * 60 + 10  # includes an assumed wait/transfer allowance
            note = "Approximation at 16 km/h plus a 10-minute wait allowance; not a live bus timetable."
        else:
            minutes = distance / 22 * 60 + 5
            note = "Approximation at 22 km/h plus a 5-minute pickup allowance; not a taxi quote."
        return RouteEstimate(mode, round(distance, 2), max(1, ceil(minutes)), self._cost_per_person(mode, group_size),
                             "local heuristic", "low", note)


router = Router()
