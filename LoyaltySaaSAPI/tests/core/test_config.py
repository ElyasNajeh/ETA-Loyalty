import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_valid_settings_and_disabled_wallets(config_data):
    config = Settings(_env_file=None, **config_data)
    assert config.DATABASE_URL.drivername == "postgresql+asyncpg"
    assert config.docs_enabled
    assert not config.APPLE_WALLET_ENABLED and config.APPLE_CERT_PATH is None
    assert (
        not config.GOOGLE_WALLET_ENABLED
        and config.GOOGLE_WALLET_CREDENTIALS_PATH is None
    )


def test_missing_required_field(config_data, monkeypatch):
    monkeypatch.delenv("DATABASE_NAME", raising=False)
    del config_data["DATABASE_NAME"]
    with pytest.raises(ValidationError, match="DATABASE_NAME"):
        Settings(_env_file=None, **config_data)


def test_configuration_diagnostics_do_not_echo_secret_inputs(config_data, tmp_path):
    sentinel = "synthetic-secret-marker-with-trailing-padding="
    path = tmp_path / ".env"
    path.write_text(f"APPLE_TOKEN_ENCRYPTION_KEY={sentinel}\n", encoding="utf-8")
    config = Settings(_env_file=path, **config_data)
    assert config.APPLE_TOKEN_ENCRYPTION_KEY is not None
    assert sentinel not in repr(config) and sentinel not in config.model_dump_json()
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=path, **{**config_data, "APPLE_WALLET_ENABLED": True})
    assert "Apple Wallet requires" in str(error.value)
    assert sentinel not in str(error.value)


def test_dotenv_allows_compose_keys_but_rejects_typos(config_data, tmp_path):
    path = tmp_path / ".env"
    path.write_text("VITE_API_URL=/api/v1\n", encoding="utf-8")
    assert Settings(_env_file=path, **config_data).APP_ENV == "test"
    path.write_text("COOKIE_SEUCRE=true\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="Extra inputs"):
        Settings(_env_file=path, **config_data)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("DATABASE_HOST", "http://db"),
        ("DATABASE_PORT", "65536"),
        ("REDIS_URL", "redis://localhost/invalid"),
        ("SECRET_KEY", "too-short"),
        ("ALGORITHM", "none"),
        ("FORWARDED_ALLOW_IPS", "0.0.0.0/0"),
        ("FORWARDED_ALLOW_IPS", "*"),
        ("CORS_ORIGINS", "*"),
        ("CORS_ORIGINS", "https://example.com/path"),
        ("CORS_ORIGINS", "https://example.com:65536"),
        ("LOGIN_IP_MAX_ATTEMPTS", "0"),
        ("LOGIN_ACCOUNT_WINDOW_SECONDS", "99999999"),
        ("UPLOAD_DIR", "/app/../uploads"),
        ("COOKIE_SAMESITE", "none"),
        ("APPLE_WALLET_ENABLED", "true"),
        ("APPLE_APNS_ENABLED", "true"),
        ("GOOGLE_WALLET_ENABLED", "true"),
    ],
)
def test_invalid_settings(config_data, field, value):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None, **{**config_data, field: value, "COOKIE_SECURE": "false"}
        )


def test_production_configuration(config_data, monkeypatch):
    monkeypatch.delenv("API_DOCS_ENABLED", raising=False)
    config_data.update(
        APP_ENV="production",
        COOKIE_SECURE="true",
        PUBLIC_BASE_URL="https://loyalty.example.com",
        CORS_ORIGINS="https://loyalty.example.com",
    )
    assert not Settings(_env_file=None, **config_data).docs_enabled
    for field, value in [
        ("COOKIE_SECURE", "false"),
        ("API_DOCS_ENABLED", "true"),
        ("DATABASE_PASSWORD", "postgres"),
        ("PUBLIC_BASE_URL", "http://loyalty.example.com"),
        ("PUBLIC_BASE_URL", "https://127.0.0.1"),
        ("CORS_ORIGINS", "https://localhost"),
        ("SECRET_KEY", "replace_with_your_own_long_secret_here"),
    ]:
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **{**config_data, field: value})
