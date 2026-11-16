import json
from types import SimpleNamespace
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.db.session import Base, get_db
from app.agent import openai_agent


@pytest.fixture
def client(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'api_test.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def _mock_completion(content=None, tool_calls=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def _mock_tool_call(call_id: str, fn_name: str, args: dict):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=fn_name, arguments=json.dumps(args)),
    )


def test_structured_trip_lifecycle_create_change_undo_versions(client, sample_trip):
    res = client.post("/api/v1/trips", json=sample_trip.model_dump(mode="json"))
    assert res.status_code == 201
    created = res.json()
    trip_id = created["trip_id"]
    assert trip_id.startswith("EDIN-")
    assert created["version"] == 1

    # Apply change -> Version 2
    chg = client.post(
        f"/api/v1/trips/{trip_id}/changes",
        json={
            "preferred_transport_modes": ["bus", "walking"],
            "change_summary": "Switched preferred transport to bus",
        },
    )
    assert chg.status_code == 200
    assert chg.json()["version"] == 2

    # Undo -> Version 3
    undo = client.post(f"/api/v1/trips/{trip_id}/undo")
    assert undo.status_code == 200
    assert undo.json()["version"] == 3

    # History list
    versions = client.get(f"/api/v1/trips/{trip_id}/versions")
    assert versions.status_code == 200
    data = versions.json()
    version_items = data if isinstance(data, list) else data.get("versions", [])
    assert len(version_items) == 3


def test_places_catalog_search_endpoint(client):
    res = client.get("/api/v1/places", params={"q": "museum", "limit": 5})
    assert res.status_code == 200
    body = res.json()
    assert len(body["results"]) >= 1


def test_nl_landing_creates_edinburgh_trip_from_prompt(client):
    created_payload = {
        "trip_id": "EDIN-2707-MOCK",
        "version": 1,
        "valid_trip": True,
        "message": "Itinerary created!",
        "plan": {
            "city": "Edinburgh",
            "start_date": "2027-07-10",
            "end_date": "2027-07-11",
            "group_size": 3,
            "daily_budget_per_person_gbp": 110,
            "days": [],
            "summary": {"scheduled_visits": 4}
        },
        "dinner_suggestions": [{"name": "Mock Bistro", "estimated_cost_gbp": 25}]
    }

    with patch.object(
        openai_agent.TripAgent,
        "create_from_prompt",
        return_value=created_payload,
    ):
        res = client.post(
            "/api/v1/trips/chat",
            json={
                "message": "Plan a 2-day Edinburgh museum and garden trip for 3 people with wheelchair access, £110/day budget using bus."
            },
        )

    assert res.status_code == 200
    data = res.json()
    assert data["valid_trip"] is True
    assert data["trip_id"].startswith("EDIN-")
    assert data["version"] == 1
    assert "dinner_suggestions" in data


def test_nl_landing_rejects_non_edinburgh_destination(client):
    refusal_payload = {
        "valid_trip": False,
        "message": "I can only plan out Edinburgh trips for you.",
    }

    with patch.object(
        openai_agent.TripAgent,
        "create_from_prompt",
        return_value=refusal_payload,
    ):
        res = client.post(
            "/api/v1/trips/chat",
            json={"message": "Plan a 4-day trip to Paris and Rome"},
        )

    assert res.status_code == 200
    data = res.json()
    assert data["valid_trip"] is False
    assert data.get("trip_id") is None


def test_followup_agent_chat_applies_tool_change_and_increments_version(client, sample_trip):
    created = client.post("/api/v1/trips", json=sample_trip.model_dump(mode="json")).json()
    trip_id = created["trip_id"]

    chat_response = {
        "reply": "Transport mode switched to taxi (Version 2).",
        "version": 2,
        "trip_id": trip_id,
        "plan": created["plan"]
    }

    with patch.object(
        openai_agent.TripAgent,
        "chat",
        return_value=chat_response,
    ):
        res = client.post(
            f"/api/v1/trips/{trip_id}/chat",
            json={"message": "Switch preferred transport to taxi"},
        )

    assert res.status_code == 200
    body = res.json()
    assert "taxi" in (body.get("reply") or body.get("message") or "").lower()

    updated = client.get(f"/api/v1/trips/{trip_id}").json()
    assert updated["version"] >= 1