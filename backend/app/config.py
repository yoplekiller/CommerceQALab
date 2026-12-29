from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 로컬 개발 기본값. production에서 이 값이면 기동을 거부한다(아래) → Bandit B105 검토 완료
DEFAULT_JWT_SECRET = "local-dev-secret-change-me-0123456789"  # nosec B105


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"  # local | ci | production
    database_url: str = "postgresql+psycopg://qa:qa@localhost:5433/commerce_qa"
    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_expire_minutes: int = 60
    qa_token: str = "local-qa-token"
    order_payment_ttl_seconds: int = 300  # 결제 대기 만료 (테스트 환경이라 5분)
    # 외부 결제창(토스)을 열 때 결제 기한 연장: 카드사 앱 인증이 5분을 넘길 수 있다 (토스는 인증 후 10분 안 승인).
    # 반복 호출로 재고를 무한히 묶지 못하게 주문 생성 시점 기준 상한을 둔다.
    payment_window_seconds: int = 900  # 결제창을 연 시점부터 15분
    payment_window_max_seconds: int = 1200  # 주문 생성부터 최대 20분
    expiry_sweep_interval_seconds: int = 30
    pg_provider: str = "mock"  # 화면의 기본 결제 방식: mock | toss (4단계). 기존 결제는 결제키로 PG를 고른다
    # 토스페이먼츠 테스트 키 (개발자센터 'API 개별 연동 키'). 비어 있으면 토스 결제 버튼이 꺼진다
    toss_client_key: str = ""  # 브라우저 결제창용 — 공개되는 키
    toss_secret_key: str = ""  # 서버 전용 — 로그·응답에 넣지 않는다
    toss_security_key: str = ""  # 웹훅 서명 검증용 '보안 키'
    toss_api_base: str = "https://api.tosspayments.com"
    mock_pg_webhook_url: str = "http://localhost:8000/api/webhooks/mock-pg"  # 빈 값이면 웹훅 끔
    mock_pg_webhook_secret: str = "local-webhook-secret"
    log_hmac_key: str = ""  # 로그의 이메일·결제 키 가명 처리용(32자 이상). 비우면 실행할 때마다 무작위 키
    login_max_failures: int = 5  # 연속 실패 N회 → 잠금 (AUTH-06)
    login_lock_seconds: int = 300

    @field_validator("mock_pg_webhook_url")
    @classmethod
    def _http_only(cls, v: str) -> str:
        # urlopen은 file:// 등도 열 수 있다 → http(s)만 허용 (Bandit B310)
        if v and not v.startswith(("http://", "https://")):
            raise ValueError("mock_pg_webhook_url은 http(s)만 허용")
        return v

    @field_validator("toss_api_base")
    @classmethod
    def _https_only(cls, v: str) -> str:
        if not v.startswith("https://"):
            raise ValueError("toss_api_base는 https만 허용")
        return v

    @field_validator("pg_provider")
    @classmethod
    def _known_pg(cls, v: str) -> str:
        if v not in ("mock", "toss"):
            raise ValueError("PG_PROVIDER는 mock | toss")
        return v

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


settings = Settings()

if settings.is_production and settings.jwt_secret == DEFAULT_JWT_SECRET:
    raise RuntimeError("production에서는 JWT_SECRET을 반드시 설정해야 합니다")

# 오류 메시지에 키 값을 넣지 않는다
if settings.log_hmac_key and len(settings.log_hmac_key) < 32:
    raise RuntimeError("LOG_HMAC_KEY는 32자 이상이어야 합니다")
if settings.log_hmac_key and settings.log_hmac_key == settings.jwt_secret:
    raise RuntimeError("LOG_HMAC_KEY는 JWT_SECRET과 달라야 합니다")
if settings.is_production and not settings.log_hmac_key:
    raise RuntimeError("production에서는 LOG_HMAC_KEY를 반드시 설정해야 합니다")
