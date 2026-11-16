# Edinburgh Group Trip Planner (FastAPI + Python)

A constraint-aware trip-planning MVP for **Edinburgh**, designed for groups of **1–10 travellers**. It builds a day-by-day itinerary, uses place and route tools, protects fixed commitments, estimates a daily budget, stores plan versions in SQLite, and supports re-planning and undo.

The AI is an interpreter/orchestrator—not the authority for safety-critical scheduling. The deterministic scheduler owns the final itinerary and protects hard constraints.

## What is included

| Requirement | Implementation |
|---|---|
| A. AI agent and tools | OpenAI Responses API function-calling agent; place search, place details, route estimates, structured change and undo tools |
| B. Scheduling and routes | Constraint-first daily scheduler; walking, transit/bus and taxi estimates; fixed-event buffers; budget-aware place selection |
| C. Versions and undo | SQLite `trips` and `trip_versions` tables; append-only snapshots; restore previous snapshot as a new version |
| D. Security and reliability | Optional Bearer API key, request limits, CORS allow-list, bounded input, structured logs, generic server errors and SQLAlchemy handling |
| E. Evaluation | 39 pytest cases plus a 10-scenario synthetic comparison against a naive fixed-slot baseline |
| Dataset | 49 curated Edinburgh places in `app/data/edinburgh_places.json` |
| Delivery | FastAPI app, Dockerfile, Compose file, `.env.example`, tests, evaluation script and this README |

## Important operating rules

1. **Group size is capped at 10.** Accessibility needs are collected per traveller. The planner applies the most restrictive applicable group constraint.
2. **Accessibility fails closed.** If a traveller needs step-free access, a venue is included only when the catalogue explicitly marks it as verified step-free. `null`/unknown is not treated as accessible. This is intentionally conservative.
3. **Dinner is a protected recurring time slot.** The supplied venue/time is reserved in every trip day when `recurring_each_day=true`. This application does not create or verify a restaurant reservation. A booking reference and `confirmed=true` are user-supplied facts; use `confirmed_dates` or `booking_references_by_date` to record night-by-night confirmations when they are separate reservations.
4. **Train times are locked.** Train fixed events have a default 45-minute protected buffer before departure and 15 minutes after; other fixed events default to 10 minutes before and 5 minutes after. The scheduler will not place visits inside that protected interval. It also estimates the final transfer to a recognised station (Edinburgh Waverley, Haymarket or the airport), or to a custom destination when coordinates are supplied. Unknown destinations are flagged instead of treated as routed. It does not buy tickets or query live rail disruption data.
5. **Opening hours are not fabricated.** The starter catalogue has an official base schedule for the National Museum of Scotland. Other venues are marked `unverified`; the scheduler can place them provisionally only when `allow_unverified_opening_hours=true`, and adds a warning. Set this to `false` to schedule only places with catalogue hours.
6. **Travel and fares are labelled.** Without `GOOGLE_ROUTES_API_KEY`, durations use a distance/speed heuristic—not turn-by-turn navigation, live traffic or a live bus timetable. With a key, Google Routes supplies route distance/duration; the bus option requests `TRANSIT` with `BUS` as the allowed mode, but the provider may still return other transit modes depending on availability. Fare figures remain estimates.
7. **Budget completeness is explicit.** It is a per-person daily GBP cap, multiplied by group size for the group cap. The calculation currently covers known attraction entry estimates, local transport estimates and the fixed dinner amount. Unknown ticket or dinner prices are not counted as free; the plan marks budget status incomplete. Lodging, intercity rail tickets, non-fixed meals and personal purchases are out of scope.

These rules make the MVP safe to inspect and extend, but do not make every recommendation fully verified. The `summary.global_warnings` and each day's `warnings` must be shown to end users.

## Architecture

```text
Client / API consumer
        |
        v
FastAPI routes + auth/rate-limit middleware
        |
        +--------------------------+
        |                          |
        v                          v
OpenAI Responses agent         TripService
        |                          |
        v                          v
Curated tools                 SQLite versions
  - search_places                  |
  - get_place_details              v
  - estimate_travel           Deterministic scheduler
  - apply_trip_change              |
  - undo_last_change               +--> accessibility filter
                                  +--> hours check / warning
                                  +--> travel-time estimate
                                  +--> time-window allocation
                                  +--> budget calculation
```

### Project structure

```text
app/
  main.py                     FastAPI app, middleware and exception handling
  api/routes.py               HTTP endpoints
  agent/openai_agent.py       Responses API agent loop
  agent/tools.py              Tool schemas and safe local tool execution
  core/config.py              Environment-backed settings
  data/edinburgh_places.json  49-place starter dataset
  db/models.py                SQLAlchemy trip/version models
  db/session.py               SQLite engine and session dependency
  schemas/trips.py            Validated API models
  services/place_catalog.py   Search and accessibility compatibility
  services/routing.py         Google Routes adapter + labelled fallback
  services/scheduler.py       Deterministic constraint-aware scheduler
  services/trip_service.py    Create/change/version/undo workflows
tests/                        Pytest suite
scripts/evaluate.py           Synthetic baseline comparison
evaluation_results.json       Output from the evaluation run
```

## Run locally (Windows PowerShell or macOS/Linux)

Python 3.11+ is required. Python 3.12 is used in the Docker image.

```bash
# 1. Open the project directory
cd edinburgh-trip-planner

# 2. Create and activate a virtual environment
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

# 3. Install packages
python -m pip install --upgrade pip
pip install -r requirements.txt

# 4. Create environment configuration
# Windows PowerShell:
Copy-Item .env.example .env
# macOS/Linux:
# cp .env.example .env

# 5. Start the API
uvicorn app.main:app --reload
```

Open the interactive API documentation at `http://127.0.0.1:8000/docs` and health check at `http://127.0.0.1:8000/api/v1/health`.

The SQLite database is created at `trip_planner.db` in the working directory by default.

### Enable the AI agent

Add your API key to `.env`:

```dotenv
OPENAI_API_KEY=your_key_here
OPENAI_MODEL=gpt-4.1-mini
```

The `/chat` endpoint uses the OpenAI Responses API and the five application tools defined in `app/agent/tools.py`. If no key is configured, deterministic planning and structured change endpoints remain available; natural-language chat returns a clear configuration message.

### Enable provider-based route duration

Add a Google Routes API key to `.env` and enable the Routes API for that key:

```dotenv
GOOGLE_ROUTES_API_KEY=your_google_routes_api_key
```

The code requests route distance and duration for `WALK`, `TRANSIT` and `DRIVE`. It does not retrieve a taxi quote. Fare inputs in `.env` are estimates and can be adjusted for evaluation. If the provider errors or is unavailable, the system falls back to a visibly labelled local heuristic.

## Run with Docker

Create `.env` from `.env.example`, then:

```bash
docker compose up --build
```

The SQLite file is persisted in the named `trip_data` volume. The container listens on port `8000`.

## API quick start

All routes are prefixed with `/api/v1`.

### 1. Create a trip and generate its plan

`POST /api/v1/trips`

Example request:

```json
{
  "city": "Edinburgh",
  "start_date": "2027-05-10",
  "end_date": "2027-05-12",
  "group_size": 4,
  "daily_budget_per_person_gbp": 85,
  "interests": ["history", "culture", "art", "nature"],
  "pace": "balanced",
  "preferred_transport_modes": ["walking", "bus", "taxi"],
  "accessibility_profiles": [
    {
      "traveller_id": "traveller-2",
      "step_free_required": true,
      "avoid_stairs": true,
      "max_walking_km_per_day": 2.5,
      "needs_seating_breaks": true
    }
  ],
  "dinner_booking": {
    "venue_name": "Restaurant name supplied by the group",
    "location": "Old Town, Edinburgh",
    "start_time": "19:00:00",
    "duration_minutes": 90,
    "price_per_person_gbp": 25,
    "booking_reference": "BOOKING-REFERENCE",
    "confirmed": true,
    "recurring_each_day": true
  },
  "fixed_events": [
    {
      "title": "Train departure to Glasgow",
      "event_type": "train",
      "start_at": "2027-05-12T14:00:00",
      "end_at": "2027-05-12T14:30:00",
      "location": "Edinburgh Waverley",
      "buffer_before_minutes": 45,
      "buffer_after_minutes": 15
    }
  ],
  "allow_unverified_opening_hours": true
}
```

The response includes `trip_id`, `version` and the itinerary. The daily budgets are per person and group totals. Each event exposes its travel mode, source and confidence where relevant.

### 2. Retrieve the saved trip

`GET /api/v1/trips/{trip_id}`

### 3. Change the trip

`POST /api/v1/trips/{trip_id}/changes`

```json
{
  "change_summary": "Make the plan more relaxed, add Dynamic Earth and remove the castle",
  "include_place_ids": ["dynamic-earth"],
  "exclude_place_ids": ["edinburgh-castle"],
  "add_interests": ["gardens"],
  "remove_interests": ["hiking"],
  "pace": "relaxed",
  "preferred_transport_modes": ["bus", "taxi", "walking"],
  "daily_budget_per_person_gbp": 95
}
```

The server regenerates the plan as a new version. The supplied dinner slot and train commitments are retained from the previous version and remain locked.

### 4. Undo

`POST /api/v1/trips/{trip_id}/undo`

Undo does not delete history. It appends a new version whose content is restored from the previous version.

### 5. Chat with the agent

`POST /api/v1/trips/{trip_id}/chat`

```json
{"message": "Can you make this more relaxed, avoid steep walks and remove Edinburgh Castle?"}
```

The model can call local tools to inspect places, estimate routes, apply a structured change, and undo. The deterministic scheduler still validates the resulting plan. User-visible change confirmation should rely on the returned saved version, not on the model's narrative alone.

### 6. Search the catalogue

`GET /api/v1/places?q=history&limit=10`

Optional query parameters: `category`, `limit`.

## Extending the catalogue and adding cities later

To add more Edinburgh places, add records to `app/data/edinburgh_places.json` using the existing field schema and unique IDs. Keep unknown opening hours and access features as `null`, add a source URL for each record, and only mark a fact as verified when it has been checked against the venue's current official information.

The first release intentionally supports only Edinburgh. A second city should be added through a city registry rather than by scattering conditionals: give each city its own catalogue, timezone, centre point, transport hubs, routing configuration and venue-hours/accessibility sources; then replace the current `Literal["Edinburgh"]` API field with a registered city identifier. Keep the scheduling engine city-agnostic and pass city-specific settings into it.

## Data and provenance

The catalogue is a curated seed set of 49 Edinburgh attractions, museums, parks, historic locations and neighbourhoods. Coordinates are approximate map pins for initial route estimates. Entry costs are starter estimates or known free-entry values, not ticket quotes. Each place has a source URL and explicit opening/access metadata status.

Places were assembled using public visitor information such as:

- [Forever Edinburgh — top attractions](https://edinburgh.org/things-to-do/top-attractions/)
- [Forever Edinburgh — museums](https://edinburgh.org/things-to-do/museums/)
- [Edinburgh accessible highlights guide](https://edinburgh.org/accessiblehighlights/)
- [VisitScotland — Edinburgh](https://www.visitscotland.com/places-to-go/edinburgh)
- [National Museum of Scotland — visitor information](https://www.nms.ac.uk/national-museum-of-scotland/plan-your-visit)
- [National Museum of Scotland — accessibility](https://www.nms.ac.uk/national-museum-of-scotland/plan-your-visit/accessibility)
- [National Galleries of Scotland — accessibility](https://www.nationalgalleries.org/visit/accessibility)
- [Edinburgh Castle — opening times](https://www.edinburghcastle.scot/plan-your-visit/opening-times/)
- [Edinburgh Castle — access guide](https://www.edinburghcastle.scot/plan-your-visit/access-guide/)
- [Traveline developer area](https://www.traveline.info/developer-area)

This is not an official complete Edinburgh tourism dataset. Opening hours, seasonal changes, temporary closures, access features and ticket prices must be refreshed from the venue before a real visit. The dataset records the source link and leaves unverified facts as `null` rather than guessing.

## Tests and evaluation

Run:

```bash
pytest
python scripts/evaluate.py
```

The test suite currently contains 39 cases. The evaluation script runs 10 synthetic scenarios and compares the scheduler to a naive baseline that fills fixed time slots without protecting fixed events, accessibility or budgets. The generated output is stored in `evaluation_results.json`.

This is a **logic regression benchmark**, not a claim that the system is more accurate than a production LLM or that its travel times match real journeys. It measures whether the specific hard constraints implemented here are respected in the synthetic scenarios. Review `evaluation_results.json` for the raw results.

## Security notes

- Set `APP_API_KEY` to enable Bearer-token authentication for all routes except `/health`.
- Set `CORS_ORIGINS` to exact frontend origins; do not use `*` with credentials.
- Do not commit `.env` or API keys.
- Current rate limiting is in-memory and per IP, suitable only for a single-process prototype. Use Redis or an API gateway in a multi-worker deployment.
- SQLite is appropriate for a local/small prototype; move to PostgreSQL for multiple concurrent workers and higher write concurrency.
- Accessibility profiles can contain sensitive information. This MVP stores only functional requirements rather than diagnoses, but production deployment still needs a privacy notice, retention controls, encryption, audit policy and deletion endpoints.
- Never expose the raw database or agent tool executor to the client.

## Known gaps before production

1. Add a live venue-hours provider and scheduled refresh/cache. Only one venue currently has a verified baseline timetable in the seed file.
2. Add a source-backed accessibility review workflow with a date and evidence link per access attribute; unknown must remain unknown.
3. Add Traveline Scotland or a validated transit-routing feed for bus-only timetable/departure constraints. Google `TRANSIT` is not a strict bus-only guarantee.
4. Add train timetable/ticket and disruption integration; currently train times are protected only when supplied by the user.
5. Replace static fare estimates with operator fares and taxi quotes, including group vehicle capacity and accessibility needs.
6. Add per-date dinner booking records and a reservation provider. Current recurring dinner is a protected scheduling slot, not a sequence of actual reservations.
7. Add more formal optimization (OR-Tools / CP-SAT) for larger itineraries, richer time windows, venue capacity and multiple fixed events.
8. Add PostgreSQL, Redis, migrations (Alembic), authentication users/ownership, observability and load tests before public launch.

## License

Prototype code provided for learning and extension. Verify the licensing/attribution terms for any third-party data or APIs you add.
