import pytest

from app.config import Settings


def test_production_rejects_placeholder_secret(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_SECRET_KEY", "replace-with-a-long-random-secret-before-use")
    with pytest.raises(RuntimeError, match="non-placeholder secret"):
        Settings()


def test_production_requires_https_cookies_and_accepts_long_secret(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_SECRET_KEY", "x" * 64)
    monkeypatch.setenv("SESSION_HTTPS_ONLY", "false")
    settings = Settings()
    assert settings.session_https_only is True


def test_invalid_log_level_is_rejected(monkeypatch):
    monkeypatch.setenv('LOG_LEVEL', 'TRACE-ALL')
    with pytest.raises(RuntimeError, match='LOG_LEVEL'):
        Settings()


def test_login_throttle_settings_must_be_positive(monkeypatch):
    monkeypatch.setenv('LOGIN_MAX_ATTEMPTS', '0')
    with pytest.raises(RuntimeError, match='positive'):
        Settings()


def test_ollama_url_rejects_embedded_credentials_and_query(monkeypatch):
    monkeypatch.setenv('OLLAMA_BASE_URL', 'http://user:secret@127.0.0.1:11434?token=secret')
    with pytest.raises(RuntimeError, match='credentials'):
        Settings()


def test_invalid_app_environment_is_rejected(monkeypatch):
    monkeypatch.setenv('APP_ENV', 'prod')
    with pytest.raises(RuntimeError, match='APP_ENV'):
        Settings()


def test_production_requires_explicit_host_allowlist_and_secure_cookies(monkeypatch):
    monkeypatch.setenv('APP_ENV', 'production')
    monkeypatch.setenv('APP_SECRET_KEY', 'a-unique-production-secret-key-with-32-plus-chars')
    monkeypatch.setenv('TRUSTED_HOSTS', 'studio.example.test')
    settings = Settings()
    assert settings.is_production is True
    assert settings.session_https_only is True
    assert settings.trusted_hosts == ['studio.example.test']


def test_production_rejects_wildcard_trusted_hosts(monkeypatch):
    monkeypatch.setenv('APP_ENV', 'production')
    monkeypatch.setenv('APP_SECRET_KEY', 'a-unique-production-secret-key-with-32-plus-chars')
    monkeypatch.setenv('TRUSTED_HOSTS', '*')
    with pytest.raises(RuntimeError, match='TRUSTED_HOSTS'):
        Settings()
