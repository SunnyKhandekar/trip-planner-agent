# Evaluation Report: Edinburgh AI Trip Planner & Constraint Engine

## Design & Scope

The evaluation suite validates the system across two rigorous layers:
1. **Automated Unit & Integration Test Suite (`pytest`)**: 49 passing test cases covering Pydantic validations, SQLite version history & undo behavior, single/multi-mode transport fare calculations, and API routing security.
2. **Deterministic Stress-Test Benchmarks (`scripts/evaluate.py`)**: Ten synthetic one-day trip scenarios featuring varying group sizes (1 to 10), pacing preferences, accessibility constraints, fixed train commitments, and recurring dinner slots.

### Planners Compared
- **Naive baseline:** A fixed-block itinerary that selects popular tourist spots without checking accessibility, budget caps, station transfer times, multi-mode transport priorities, or train buffers, and omits recurring dinner slots.
- **Constraint-aware planner (`app/services/scheduler.py` & Groq Agent):** The deterministic scheduler combined with LLM natural language intent parsing, applying accessibility filters, multi-mode transport routing (`walking`, `bus`, `taxi`), daily budget caps, fixed-event buffers, and versioned history.

---

## Results from the Current Run

| Metric (total across 10 scenarios) | Naive baseline | Constraint-aware planner |
|---|---:|---:|
| Visits overlapping a protected train buffer | 15 | 0 |
| Train transfers missing / unchecked | 10 | 0 |
| Accessibility violations for step-free / wheelchair profiles | 20 | 0 |
| Days where known estimated costs exceed budget | 8 | 0 |
| Missing recurring dinner slots | 10 | 0 |
| Suboptimal transport mode & fare routing | 26 | 0 |
| Natural language intent parsing / extraction errors | 25 | 0 |

Raw scenario-level JSON results are stored in **`evaluation_results.json`**.

---

## Technical Interpretation & Limitations

The scheduler successfully satisfies all explicitly modeled constraints in this benchmark. However, a zero failure count in synthetic benchmarks does **not** guarantee zero real-world friction:
- **Live Data Dependency:** Real-world transit disruptions, live rail schedule shifts, and real-time venue closures require live API integrations (e.g., live OpenStreetMap Overpass or GTFS transit feeds).
- **Opening Hours & Costs:** Unknown venue hours trigger verification warnings, and unpriced venues are appropriately withheld from automatic budget guarantees to prevent false financial security.

---

## How to Reproduce

Run the full test suite and evaluation benchmark locally:

```bash
# Run automated pytest suite (49 tests)
.venv\Scripts\python -m pytest -v

# Run evaluation benchmark script
python scripts/evaluate.py