from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_JWT_SECRET = "local-dev-secret-change-me-0123456789"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"  # local | ci | production
    database_url: str = "postgresql+psycopg://qa:qa@localhost:5433/commerce_qa"
    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_expire_minutes: int = 60
    qa_token: str = "local-qa-token"
    order_payment_ttl_seconds: int = 300  # 결제 대기 만료 (테스트 환경이라 5분)
    expiry_sweep_interval_seconds: int = 30
    pg_provider: str = "mock"  # mock | toss(4단계)
    mock_pg_webhook_url: str = "http://localhost:8000/api/webhooks/mock-pg"  # 빈 값이면 웹훅 끔
    mock_pg_webhook_secret: str = "local-webhook-secret"

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


settings = Settings()

if settings.is_production and settings.jwt_secret == DEFAULT_JWT_SECRET:
    raise RuntimeError("production에서는 JWT_SECRET을 반드시 설정해야 합니다")
