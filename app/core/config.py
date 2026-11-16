from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Edinburgh Group Trip Planner"
    environment: str = "development"
    database_url: str = "sqlite:///./trip_planner.db"
    app_api_key: str | None = None
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.groq.com/openai/v1"
    openai_model: str = "llama-3.3-70b-versatile"
    google_routes_api_key: str | None = None
    google_routes_endpoint: str = "https://routes.googleapis.com/directions/v2:computeRoutes"
    bus_fare_per_person_gbp: float = 2.0  # planning estimate; replace with a live fare source
    taxi_fare_per_vehicle_gbp: float = 14.0  # planning estimate, not a quote
    max_trip_days: int = 14
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def allowed_origins(self) -> list[str]:
        return [x.strip() for x in self.cors_origins.split(",") if x.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
