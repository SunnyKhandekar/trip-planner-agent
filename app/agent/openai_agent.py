import json
import logging
from datetime import date, datetime, timedelta
from openai import OpenAI, NotFoundError
from sqlalchemy.orm import Session
from app.core.config import get_settings
from app.agent.tools import TOOL_DEFINITIONS, ToolExecutor
from app.schemas.trips import TripCreate
from app.services.trip_service import get_current, create_trip
from app.services.place_catalog import load_places

logger = logging.getLogger(__name__)

REFUSAL_MESSAGE = "I can only plan out Edinburgh trips for you."

INSTRUCTIONS = """You are a specialized Edinburgh group trip-planning assistant.

SCOPE & GUARDRAILS:
- You ONLY assist with Edinburgh trip planning, itinerary creation/editing, local Edinburgh venues, accessibility, budgets, walking/routing constraints, and trip version management.
- Strictly refuse any off-topic or general-knowledge questions (such as celebrities, sports, coding, politics, or unrelated cities). If asked an off-topic question, respond with: "I can only plan out Edinburgh trips for you."
- Use tools to search the supplied Edinburgh catalog and inspect route/access/opening data. Never invent live opening hours, accessibility, ticket prices, bus schedules, taxi quotes, bookings, or train times. Clearly label estimates and unknowns.
- The trip supports at most 10 travellers. When a user requests a change, use apply_trip_change with concrete structured changes, including specific place IDs when the user asks to add a place; do not modify locked train commitments.
- If a change conflicts with a fixed commitment, explain that it cannot be moved without an explicit change to that commitment. Do not claim a restaurant booking is made: this application only protects supplied dinner booking time slots.
- Before suggesting an accessible venue, inspect its access metadata; unknown means unverified, not accessible.
- Keep answers concise and mention the latest saved version after changes."""

CREATE_TRIP_INSTRUCTIONS = """You are a specialized Edinburgh group trip-planning assistant.
Your ONLY job right now is to extract trip parameters from the user's Edinburgh trip request and call the `create_edinburgh_trip` tool.

STRICT GUARDRAIL:
- If the user's message is NOT a valid request to plan a trip in Edinburgh (for example: general trivia, coding, sports, celebrities, greetings with no trip intent, or another city like London/Paris), do NOT call any tool. Instead, reply with the exact sentence:
I can only plan out Edinburgh trips for you.

EXTRACTION RULES FOR VALID EDINBURGH TRIP PROMPTS:
- Today's date is {today}. If the user gives a duration like "3-day trip" without dates, start tomorrow ({tomorrow}) for that number of days (e.g. 3 days = start_date to start_date + 2 days).
- Default group_size to 2 if unspecified (max 10). Default daily_budget_per_person_gbp to 120 if unspecified.
- If wheelchair or step-free access is mentioned, set `wheelchair_access_required=true` and `step_free_required=true`.
- Valid interest tags in our catalog: museum, art, history, garden, castle, food, architecture, park, viewpoint, whisky, literature, shopping, nature, family. Map user interests to these tags (default to ["museum", "history", "art"]).
- ONLY set `has_dinner_booking=true` if the user explicitly mentions a dinner booking or restaurant reservation. Otherwise set `has_dinner_booking=false` (dinner is optional!).
- If the user mentions a train arrival (e.g., Waverley Station), include it in `fixed_events`."""

CREATE_TRIP_TOOL = [
    {
        "type": "function",
        "function": {
            "name": "create_edinburgh_trip",
            "description": "Create and schedule a new multi-day Edinburgh group trip from extracted user requirements.",
            "parameters": {
                "type": "object",
                "properties": {
                    "start_date": {"type": "string", "description": "YYYY-MM-DD"},
                    "end_date": {"type": "string", "description": "YYYY-MM-DD"},
                    "group_size": {"type": "integer", "minimum": 1, "maximum": 10},
                    "daily_budget_per_person_gbp": {"type": "number", "minimum": 10},
                    "interests": {"type": "array", "items": {"type": "string"}},
                    "pace": {"type": "string", "enum": ["relaxed", "balanced", "packed"]},
                    "preferred_transport_modes": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["walking", "bus", "taxi"]},
                    },
                    "wheelchair_access_required": {"type": "boolean"},
                    "step_free_required": {"type": "boolean"},
                    "needs_seating_breaks": {"type": "boolean"},
                    "max_walking_km_per_day": {"type": "number"},
                    "has_dinner_booking": {"type": "boolean"},
                    "dinner_venue_name": {"type": "string"},
                    "dinner_start_time": {"type": "string", "description": "HH:MM (24-hour)"},
                    "dinner_price_per_person_gbp": {"type": "number"},
                    "dinner_recurring_each_day": {"type": "boolean"},
                    "include_waverley_arrival": {"type": "boolean"},
                    "train_arrival_time": {"type": "string", "description": "HH:MM (24-hour) on start_date if mentioned"},
                },
                "required": ["start_date", "end_date", "group_size", "daily_budget_per_person_gbp"],
            },
        },
    }
]

PREFERRED_GROQ_MODELS = [
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "llama-3.1-8b-instant",
    "qwen/qwen3-32b",
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
]

_RESOLVED_MODEL: str | None = None


def get_catalog_dinner_options(wheelchair_only: bool = False, limit: int = 5) -> list[dict]:
    """Return dinner/food venues directly from the supplied Edinburgh place catalog."""
    places = load_places()
    food_keywords = {"food", "restaurant", "dining", "cafe", "pub", "bistro", "whisky", "tea"}
    matches = []
    for p in places:
        cat = str(p.get("category", "")).lower()
        tags = {str(t).lower() for t in p.get("tags", [])}
        if cat in food_keywords or (tags & food_keywords):
            access = p.get("accessibility", {})
            if wheelchair_only and not access.get("wheelchair_access"):
                continue
            matches.append({
                "id": p.get("id"),
                "name": p.get("name"),
                "neighborhood": p.get("neighborhood", "Edinburgh"),
                "estimated_cost_gbp": p.get("estimated_cost_gbp", 25.0),
                "wheelchair_access": bool(access.get("wheelchair_access")),
            })
    return matches[:limit]


def _to_chat_tools(definitions: list[dict]) -> list[dict]:
    chat_tools = []
    for tool in definitions:
        if "function" in tool:
            chat_tools.append(tool)
        elif tool.get("type") == "function":
            chat_tools.append({
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "parameters": tool.get("parameters", {"type": "object", "properties": {}}),
                },
            })
    return chat_tools


def _resolve_available_model(client: OpenAI, configured_model: str) -> str:
    try:
        available = [m.id for m in client.models.list().data]
        if configured_model in available:
            return configured_model
        for candidate in PREFERRED_GROQ_MODELS:
            if candidate in available:
                logger.info("Using enabled Groq model: %s", candidate)
                return candidate
        for model_id in available:
            lower = model_id.lower()
            if not any(skip in lower for skip in ("whisper", "guard", "tts", "embed")):
                return model_id
    except Exception as exc:
        logger.warning("Could not list provider models: %s", exc)
    return configured_model


class TripAgent:
    def __init__(self, db: Session, trip_id: str | None = None):
        self.db = db
        self.trip_id = trip_id
        self.settings = get_settings()

    def _call_completion(self, client: OpenAI, messages: list[dict], tools: list[dict]):
        global _RESOLVED_MODEL
        active_model = _RESOLVED_MODEL or self.settings.openai_model
        try:
            response = client.chat.completions.create(
                model=active_model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                max_tokens=1200,
            )
            _RESOLVED_MODEL = active_model
            return response, active_model
        except NotFoundError:
            fallback = _resolve_available_model(client, active_model)
            if fallback == active_model:
                raise
            active_model = fallback
            _RESOLVED_MODEL = active_model
            response = client.chat.completions.create(
                model=active_model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                max_tokens=1200,
            )
            return response, active_model

    def create_from_prompt(self, message: str) -> dict:
        if not self.settings.openai_api_key:
            return {
                "valid_trip": False,
                "message": "AI chat is not configured. Add OPENAI_API_KEY to .env or use the Via Form button.",
                "ai_enabled": False,
            }

        client = OpenAI(
            api_key=self.settings.openai_api_key,
            base_url=self.settings.openai_base_url,
        )
        today = date.today()
        tomorrow = today + timedelta(days=1)
        sys_prompt = CREATE_TRIP_INSTRUCTIONS.format(
            today=today.isoformat(),
            tomorrow=tomorrow.isoformat(),
        )
        messages = [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": message},
        ]

        response, active_model = self._call_completion(client, messages, CREATE_TRIP_TOOL)
        assistant_msg = response.choices[0].message

        if not assistant_msg.tool_calls:
            return {
                "valid_trip": False,
                "message": REFUSAL_MESSAGE,
                "model_used": active_model,
                "ai_enabled": True,
            }

        call = assistant_msg.tool_calls[0]
        args = json.loads(call.function.arguments or "{}")

        start_str = args.get("start_date", tomorrow.isoformat())
        end_str = args.get("end_date", (date.fromisoformat(start_str) + timedelta(days=2)).isoformat())
        wheelchair = bool(args.get("wheelchair_access_required", False))
        step_free = wheelchair or bool(args.get("step_free_required", False))

        dinner_booking = None
        if args.get("has_dinner_booking"):
            dinner_time = args.get("dinner_start_time", "19:30")
            if len(dinner_time) == 5:
                dinner_time = f"{dinner_time}:00"
            dinner_booking = {
                "venue_name": args.get("dinner_venue_name") or "Reserved Edinburgh Dinner",
                "location": "The Royal Mile, Edinburgh",
                "latitude": 55.9488,
                "longitude": -3.1956,
                "start_time": dinner_time,
                "duration_minutes": 90,
                "price_per_person_gbp": args.get("dinner_price_per_person_gbp", 35.0),
                "booking_reference": "EDIN-NL-01",
                "confirmed": True,
                "confirmed_dates": [start_str],
                "booking_references_by_date": {start_str: "EDIN-NL-01"},
                "recurring_each_day": args.get("dinner_recurring_each_day", True),
            }

        fixed_events = []
        if args.get("include_waverley_arrival") or args.get("train_arrival_time"):
            arr_t = args.get("train_arrival_time", "10:00")
            if len(arr_t) == 5:
                arr_t = f"{arr_t}:00"
            arr_dt = datetime.fromisoformat(f"{start_str}T{arr_t}")
            end_dt = arr_dt + timedelta(minutes=30)
            fixed_events.append({
                "title": "Arrival at Edinburgh Waverley Station",
                "event_type": "train",
                "start_at": arr_dt.isoformat(),
                "end_at": end_dt.isoformat(),
                "location": "Edinburgh Waverley",
                "location_latitude": 55.9522,
                "location_longitude": -3.1890,
            })

        trip_payload = {
            "city": "Edinburgh",
            "start_date": start_str,
            "end_date": end_str,
            "group_size": min(10, max(1, int(args.get("group_size", 2)))),
            "daily_budget_per_person_gbp": float(args.get("daily_budget_per_person_gbp", 120)),
            "interests": args.get("interests") or ["museum", "history", "art"],
            "pace": args.get("pace", "balanced"),
            "preferred_transport_modes": args.get("preferred_transport_modes") or ["walking", "bus", "taxi"],
            "accessibility_profiles": [
                {
                    "traveller_id": "traveller-1",
                    "wheelchair_access_required": wheelchair,
                    "step_free_required": step_free,
                    "avoid_stairs": step_free,
                    "max_walking_km_per_day": args.get("max_walking_km_per_day", 5.0),
                    "needs_seating_breaks": bool(args.get("needs_seating_breaks", wheelchair)),
                }
            ],
            "dinner_booking": dinner_booking,
            "fixed_events": fixed_events,
            "allow_unverified_opening_hours": True,
        }

        trip_create = TripCreate.model_validate(trip_payload)
        new_trip_id, version, plan = create_trip(self.db, trip_create)
        _, current = get_current(self.db, new_trip_id)

        summary = plan.get("summary", {})
        dinner_suggestions = []
        reply = (
            f"Created your Edinburgh itinerary ({new_trip_id}, Version {version}) for "
            f"{trip_create.group_size} traveller(s) from {start_str} to {end_str} "
            f"with {summary.get('scheduled_visits', 0)} scheduled visits."
        )

        if dinner_booking is None:
            dinner_suggestions = get_catalog_dinner_options(wheelchair_only=wheelchair, limit=5)
            if dinner_suggestions:
                lines = "\n".join(
                    f"• {d['name']} ({d['neighborhood']}, ~£{d['estimated_cost_gbp']}/pp)"
                    for d in dinner_suggestions
                )
                reply += (
                    "\n\n🍽️ You didn't include a dinner booking yet—would you like to add one? "
                    "Here are dinner spots from our Edinburgh dataset:\n" + lines
                )
            else:
                reply += "\n\n🍽️ Would you like to add a dinner booking? Let me know the restaurant name and time."

        return {
            "valid_trip": True,
            "trip_id": new_trip_id,
            "version": version,
            "plan": plan,
            "request": current["request"],
            "dinner_suggestions": dinner_suggestions,
            "message": reply,
            "model_used": active_model,
            "ai_enabled": True,
        }

    def chat(self, message: str) -> dict:
        if not self.trip_id:
            return self.create_from_prompt(message)

        if not self.settings.openai_api_key:
            return {
                "message": "AI chat is not configured. Add OPENAI_API_KEY to .env to enable natural-language tool calling.",
                "ai_enabled": False,
            }

        _, current = get_current(self.db, self.trip_id)

        client = OpenAI(
            api_key=self.settings.openai_api_key,
            base_url=self.settings.openai_base_url,
        )
        executor = ToolExecutor(self.db, self.trip_id)
        chat_tools = _to_chat_tools(TOOL_DEFINITIONS)

        compact_summary = {
            k: v for k, v in current["plan"].get("summary", {}).items()
            if k != "accessibility_exclusions"
        }
        prompt = (
            f"Current trip request: {json.dumps(current['request'], ensure_ascii=False)}\n"
            f"Current itinerary summary: {json.dumps(compact_summary, ensure_ascii=False)}\n"
            f"User message: {message}"
        )

        messages = [
            {"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": prompt},
        ]

        for _ in range(6):
            response, active_model = self._call_completion(client, messages, chat_tools)
            assistant_msg = response.choices[0].message

            if not assistant_msg.tool_calls:
                return {
                    "message": assistant_msg.content or "I could not produce a response.",
                    "model_used": active_model,
                    "ai_enabled": True,
                }

            messages.append({
                "role": "assistant",
                "content": assistant_msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in assistant_msg.tool_calls
                ],
            })

            for call in assistant_msg.tool_calls:
                try:
                    args = json.loads(call.function.arguments or "{}")
                    result = executor.execute(call.function.name, args)
                except Exception as exc:
                    logger.exception("agent_tool_error", extra={"tool_name": call.function.name})
                    result = {"error": "Tool execution failed", "detail": str(exc)[:300]}

                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, ensure_ascii=False),
                })

        return {
            "message": "I reached the maximum tool-call limit for this turn. The trip itself has not been changed unless a tool call completed.",
            "ai_enabled": True,
        }