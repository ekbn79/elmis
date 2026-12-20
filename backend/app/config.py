"""Runtime configuration, read from environment variables."""
import os


class Settings:
    app_name: str = "OpenHealth eLMIS"
    version: str = "0.1.0"
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./openhealth.db")
    jwt_secret: str = os.getenv("JWT_SECRET", "dev-only-secret-change-me-in-production-0123456789")
    jwt_algorithm: str = "HS256"
    jwt_expiry_minutes: int = int(os.getenv("JWT_EXPIRY_MINUTES", "480"))
    # Salt used to hash patient identifiers before they go on the health chain
    chain_salt: str = os.getenv("CHAIN_SALT", "change-this-salt")
    # Optional URL to push MedicationDispense resources back to an EMR / OpenHIM channel
    emr_subscriber_url: str | None = os.getenv("EMR_SUBSCRIBER_URL")
    cors_origins: list[str] = os.getenv("CORS_ORIGINS", "*").split(",")
    # Default supply-planning parameters (months)
    default_lead_time_months: float = float(os.getenv("LEAD_TIME_MONTHS", "1"))
    default_review_period_months: float = float(os.getenv("REVIEW_PERIOD_MONTHS", "1"))
    default_safety_months: float = float(os.getenv("SAFETY_MONTHS", "1"))


settings = Settings()
