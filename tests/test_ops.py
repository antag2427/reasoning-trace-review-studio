import json
import sqlite3
from contextlib import closing

import pytest

from app.backup import create_backup, restore_backup, verify_backup
from app.logging_config import JsonLogFormatter, redact_secrets
from app.models import User
from app.security import LoginRateLimiter, login_rate_key, make_session


def test_secret_redaction_covers_password_tokens_and_session_cookies():
    raw = 'password=plain-secret authorization=Bearer bearer-secret rtrs_session=session-secret rtrs_csrf=csrf-secret api_key=api-secret'
    cleaned = redact_secrets(raw)
    for secret in ('plain-secret', 'bearer-secret', 'session-secret', 'csrf-secret', 'api-secret'):
        assert secret not in cleaned
    assert cleaned.count('[REDACTED]') >= 5


def test_json_log_formatter_emits_structured_request_fields():
    import logging
    record = logging.LogRecord('rtrs', logging.INFO, __file__, 1, 'http_request', (), None)
    record.request_id = 'request-123'
    record.method = 'POST'
    record.path = '/api/v1/auth/login'
    record.status_code = 401
    record.duration_ms = 12.5
    record.event = 'http_request'
    payload = json.loads(JsonLogFormatter().format(record))
    assert payload['logger'] == 'rtrs'
    assert payload['request_id'] == 'request-123'
    assert payload['status_code'] == 401
    assert payload['duration_ms'] == 12.5


def test_login_rate_limiter_sliding_window_and_success_reset():
    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60)
    key = login_rate_key('127.0.0.1', 'reviewer')
    for now in (10, 20, 30):
        assert limiter.retry_after(key, now) == 0
        limiter.record_failure(key, now)
    assert limiter.retry_after(key, 31) == 39
    assert limiter.retry_after(key, 71) == 0
    limiter.record_failure(key, 72)
    limiter.record_success(key)
    assert limiter.retry_after(key, 73) == 0


def test_login_endpoint_throttles_repeated_failures_and_returns_retry_after(client):
    from app.main import login_limiter
    response = client.get('/login')
    assert response.status_code == 200
    csrf = response.cookies.get('rtrs_csrf')
    key = login_rate_key('testclient', 'phase7-lockout-user')
    login_limiter.record_success(key)
    for _ in range(5):
        failed = client.post('/auth/login', data={
            'username': 'phase7-lockout-user', 'password': 'wrong-password', 'csrf_token': csrf
        }, follow_redirects=False)
        assert failed.status_code == 401
    blocked = client.post('/auth/login', data={
        'username': 'phase7-lockout-user', 'password': 'wrong-password', 'csrf_token': csrf
    }, follow_redirects=False)
    assert blocked.status_code == 429
    assert int(blocked.headers['retry-after']) > 0
    login_limiter.record_success(key)


def test_security_headers_and_request_id_are_present(client):
    response = client.get('/login')
    assert response.headers['x-request-id']
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['x-frame-options'] == 'DENY'
    assert response.headers['referrer-policy'] == 'no-referrer'
    assert "script-src 'self'" in response.headers['content-security-policy']
    assert "'unsafe-inline'" not in response.headers['content-security-policy']
    assert response.headers['cache-control'] == 'no-store'


def test_no_inline_scripts_remain_for_strict_content_security_policy():
    from pathlib import Path
    templates = Path(__file__).parents[1] / 'app' / 'templates'
    assert not any('<script>' in path.read_text(encoding="utf-8") for path in templates.glob('*.html'))


def test_online_backup_verify_and_restore_round_trip(tmp_path):
    source = tmp_path / 'live.sqlite'
    backup = tmp_path / 'backups' / 'review-studio.sqlite'
    target = tmp_path / 'restored.sqlite'
    with closing(sqlite3.connect(source)) as db:
        db.execute('CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT NOT NULL)')
        db.execute('INSERT INTO sample(value) VALUES (?)', ('phase7-backup-data',))
        db.commit()
    manifest = create_backup(source, backup)
    assert manifest['sqlite_integrity'] == 'ok'
    verified = verify_backup(backup, require_manifest=True)
    assert verified['manifest_present'] is True
    with closing(sqlite3.connect(target)) as db:
        db.execute('CREATE TABLE old_data (value TEXT)')
        db.execute("INSERT INTO old_data VALUES ('preserve-me')")
        db.commit()
    with pytest.raises(FileExistsError):
        restore_backup(backup, target)
    restored = restore_backup(backup, target, replace_existing=True)
    assert restored['pre_restore_backup']
    with closing(sqlite3.connect(target)) as db:
        assert db.execute('SELECT value FROM sample').fetchone()[0] == 'phase7-backup-data'
    assert verify_backup(target)['sqlite_integrity'] == 'ok'
    assert (tmp_path / 'restored.sqlite.manifest.json').exists()
    assert verify_backup(__import__('pathlib').Path(restored['pre_restore_backup']))['sqlite_integrity'] == 'ok'


def test_backup_manifest_detects_file_tampering(tmp_path):
    source = tmp_path / 'live.sqlite'
    backup = tmp_path / 'backup.sqlite'
    with closing(sqlite3.connect(source)) as db:
        db.execute('CREATE TABLE sample (id INTEGER PRIMARY KEY)')
        db.commit()
    create_backup(source, backup)
    with backup.open('ab') as handle:
        handle.write(b'changed')
    with pytest.raises(RuntimeError, match='checksum or size'):
        verify_backup(backup, require_manifest=True)


def test_authenticated_user_can_open_labelling_guide(client, test_db):
    admin = test_db.scalar(__import__('sqlalchemy').select(User).where(User.role == 'admin'))
    client.cookies.set('rtrs_session', make_session(admin.id, admin.session_version))
    response = client.get('/guide')
    assert response.status_code == 200
    assert 'Find the first wrong step' in response.text
    assert 'Automated checker flags are suggestions only' in response.text
    assert 'Ctrl + S' in response.text


def test_request_validation_response_does_not_echo_sensitive_input(client, test_db):
    admin = test_db.scalar(__import__('sqlalchemy').select(User).where(User.role == 'admin'))
    login_page = client.get('/login')
    csrf = login_page.cookies.get('rtrs_csrf')
    client.cookies.set('rtrs_session', make_session(admin.id, admin.session_version))
    secret_value = 'Secret7!'
    response = client.post('/api/v1/users', json={
        'username': 'validation-test-user', 'password': secret_value, 'role': 'annotator'
    }, headers={'X-CSRF-Token': csrf})
    assert response.status_code == 422
    assert secret_value not in response.text
    assert response.headers.get('X-Request-ID')
    assert 'input' not in response.text.lower()


def test_asgi_body_limit_rejects_chunked_body_without_content_length():
    import asyncio

    from app.body_limit import RequestBodyLimitMiddleware

    messages = [
        {'type': 'http.request', 'body': b'123', 'more_body': True},
        {'type': 'http.request', 'body': b'456', 'more_body': False},
    ]
    sent = []
    async def receive():
        return messages.pop(0) if messages else {'type': 'http.disconnect'}
    async def send(message):
        sent.append(message)
    async def downstream(scope, recv, send_fn):
        await recv(); await recv()
        await send_fn({'type': 'http.response.start', 'status': 200, 'headers': []})
        await send_fn({'type': 'http.response.body', 'body': b'ok'})
    scope = {'type': 'http', 'method': 'POST', 'path': '/api/v1/users', 'headers': [],
        'scheme': 'http', 'server': ('testserver', 80), 'client': ('127.0.0.1', 1),
        'http_version': '1.1', 'root_path': ''}
    asyncio.run(RequestBodyLimitMiddleware(downstream, max_bytes=4)(scope, receive, send))
    assert sent[0]['status'] == 413


def test_backup_manifest_rejects_unsupported_format_version(tmp_path):
    source = tmp_path / 'live.sqlite'
    backup = tmp_path / 'backup.sqlite'
    with closing(sqlite3.connect(source)) as db:
        db.execute('CREATE TABLE sample (id INTEGER PRIMARY KEY)')
        db.commit()
    create_backup(source, backup)
    sidecar = tmp_path / 'backup.sqlite.manifest.json'
    manifest = json.loads(sidecar.read_text())
    manifest['backup_format_version'] = 99
    sidecar.write_text(json.dumps(manifest))
    with pytest.raises(RuntimeError, match='manifest version'):
        verify_backup(backup, require_manifest=True)
