from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.schemas.trips import TripCreate, TripChange, AgentChatRequest
from app.services.trip_service import (
    create_trip,
    get_current,
    list_versions,
    apply_change,
    undo_change,
    TripNotFoundError,
    NoPreviousVersionError,
)
from app.services.place_catalog import load_places, get_place, search_places
from app.agent.openai_agent import TripAgent

router = APIRouter()


@router.get("/health")
def health():
    return {"status": "ok", "service": "edinburgh-trip-planner"}


@router.get("/places")
def places(
    q: str = Query(default="", max_length=100),
    category: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=20, ge=1, le=50),
):
    results = search_places(q, category, limit)
    return {"count": len(results), "catalog_count": len(load_places()), "results": results}


@router.get("/places/{place_id}")
def place_details(place_id: str):
    place = get_place(place_id)
    if not place:
        raise HTTPException(status_code=404, detail="Place not found")
    return place


@router.post("/trips", status_code=201)
def create_new_trip(request: TripCreate, db: Session = Depends(get_db)):
    trip_id, version, plan = create_trip(db, request)
    return {"trip_id": trip_id, "version": version, "plan": plan}


@router.post("/trips/chat")
def create_trip_from_chat(body: AgentChatRequest, db: Session = Depends(get_db)):
    return TripAgent(db, trip_id=None).create_from_prompt(body.message)


@router.get("/trips/{trip_id}")
def get_trip(trip_id: str, db: Session = Depends(get_db)):
    try:
        version, payload = get_current(db, trip_id)
    except TripNotFoundError:
        raise HTTPException(status_code=404, detail="Trip not found")
    return {"trip_id": trip_id, "version": version, **payload}


@router.get("/trips/{trip_id}/versions")
def get_trip_versions(trip_id: str, db: Session = Depends(get_db)):
    try:
        return {"trip_id": trip_id, "versions": list_versions(db, trip_id)}
    except TripNotFoundError:
        raise HTTPException(status_code=404, detail="Trip not found")


@router.post("/trips/{trip_id}/changes")
def change_trip(trip_id: str, change: TripChange, db: Session = Depends(get_db)):
    try:
        version, payload = apply_change(db, trip_id, change)
    except TripNotFoundError:
        raise HTTPException(status_code=404, detail="Trip not found")
    return {"trip_id": trip_id, "version": version, **payload}


@router.post("/trips/{trip_id}/undo")
def undo_trip(trip_id: str, db: Session = Depends(get_db)):
    try:
        version, payload, restored_from = undo_change(db, trip_id)
    except TripNotFoundError:
        raise HTTPException(status_code=404, detail="Trip not found")
    except NoPreviousVersionError:
        raise HTTPException(status_code=409, detail="There is no earlier version to restore")
    return {"trip_id": trip_id, "version": version, "restored_from_version": restored_from, **payload}


@router.post("/trips/{trip_id}/chat")
def chat_with_agent(trip_id: str, body: AgentChatRequest, db: Session = Depends(get_db)):
    try:
        get_current(db, trip_id)
        return {"trip_id": trip_id, **TripAgent(db, trip_id).chat(body.message)}
    except TripNotFoundError:
        raise HTTPException(status_code=404, detail="Trip not found")