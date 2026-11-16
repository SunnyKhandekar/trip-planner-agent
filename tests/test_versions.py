import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db.session import Base
from app.schemas.trips import TripChange
from app.services.trip_service import create_trip, get_current, apply_change, undo_change, NoPreviousVersionError


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = Session()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def test_create_trip_persists_version_one(db_session, sample_trip):
    trip_id, version, plan = create_trip(db_session, sample_trip)
    assert version == 1
    assert get_current(db_session, trip_id)[0] == 1
    assert plan["city"] == "Edinburgh"


def test_changes_create_new_version(db_session, sample_trip):
    trip_id, _, _ = create_trip(db_session, sample_trip)
    version, payload = apply_change(db_session, trip_id, TripChange(change_summary="A slower trip", pace="relaxed"))
    assert version == 2
    assert payload["request"]["pace"] == "relaxed"


def test_undo_restores_previous_plan_as_new_version(db_session, sample_trip):
    trip_id, _, _ = create_trip(db_session, sample_trip)
    apply_change(db_session, trip_id, TripChange(change_summary="Switch to packed", pace="packed"))
    version, restored, from_version = undo_change(db_session, trip_id)
    assert version == 3
    assert from_version == 1
    assert restored["request"]["pace"] == "balanced"


def test_undo_without_history_returns_conflict(db_session, sample_trip):
    trip_id, _, _ = create_trip(db_session, sample_trip)
    with pytest.raises(NoPreviousVersionError):
        undo_change(db_session, trip_id)


def test_excluded_place_is_not_in_new_plan(db_session, sample_trip):
    trip_id, _, _ = create_trip(db_session, sample_trip)
    version, payload = apply_change(db_session, trip_id, TripChange(
        change_summary="Remove the National Museum", exclude_place_ids=["national-museum-scotland"]))
    scheduled = {e["place_id"] for d in payload["plan"]["days"] for e in d["events"] if e["kind"] == "visit"}
    assert "national-museum-scotland" not in scheduled


def test_requested_place_is_prioritized_and_added_to_plan(db_session, sample_trip):
    trip_id, _, _ = create_trip(db_session, sample_trip)
    version, payload = apply_change(db_session, trip_id, TripChange(
        change_summary="Please include Edinburgh Castle", include_place_ids=["edinburgh-castle"]))
    scheduled = {e["place_id"] for day in payload["plan"]["days"] for e in day["events"] if e["kind"] == "visit"}
    assert version == 2
    assert "edinburgh-castle" in scheduled
    assert "edinburgh-castle" not in payload["plan"]["summary"]["unfulfilled_requested_place_ids"]


def test_including_previously_excluded_place_removes_the_block(db_session, sample_trip):
    trip_id, _, _ = create_trip(db_session, sample_trip)
    apply_change(db_session, trip_id, TripChange(change_summary="Exclude castle", exclude_place_ids=["edinburgh-castle"]))
    _, payload = apply_change(db_session, trip_id, TripChange(change_summary="Bring back castle", include_place_ids=["edinburgh-castle"]))
    scheduled = {e["place_id"] for day in payload["plan"]["days"] for e in day["events"] if e["kind"] == "visit"}
    assert "edinburgh-castle" in scheduled
