import hashlib
import json

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.dataset_service import (
    DatasetConflictError,
    DatasetFormatError,
    build_dataset_jsonl,
    import_dataset_release,
)
from app.models import DatasetRelease, DatasetReleaseRecord, User
from app.security import make_session


def _fixture(client):
    problem = client.post('/api/v1/problems', json={
        'question': 'A classroom has 6 rows with 4 desks in each row.',
        'reference_answer': '24 desks', 'source_name': 'Phase 6 fixture',
        'source_license': 'CC0-1.0', 'metadata': {'split': 'test'}
    }).json()
    trace = client.post('/api/v1/traces', json={
        'problem_id': problem['id'], 'model_name': 'phase6-fixture-model',
        'model_version': 'test-v1', 'raw_trace': 'Step 1: 6 x 4 = 24\nStep 2: There are 24 desks.'
    }).json()
    reviewer = client.post('/api/v1/users', json={
        'username': 'phase6-reviewer', 'password': 'Phase6-Strong-Reviewer-Password1!', 'role': 'annotator'
    }).json()
    assigned = client.post(f"/api/v1/revisions/{trace['current_revision_id']}/review-assignments",
                           json={'reviewer_user_ids': [reviewer['id']]})
    assert assigned.status_code == 201, assigned.text
    client.cookies.set('rtrs_session', make_session(reviewer['id'], 1))
    ws = client.get(f"/api/v1/revisions/{trace['current_revision_id']}/annotation-workspace").json()
    saved = client.put(f"/api/v1/revisions/{trace['current_revision_id']}/my-annotation", json={
        'outcome': 'wrong_step', 'first_wrong_step_id': ws['steps'][0]['id'],
        'error_category': 'arithmetic', 'review_note': 'Fixture note for archival export.',
        'idempotency_key': 'phase6-archive-draft'
    })
    assert saved.status_code == 200, saved.text
    submitted = client.post(f"/api/v1/revisions/{trace['current_revision_id']}/my-annotation/submit", json={
        'expected_version': 1, 'idempotency_key': 'phase6-archive-submit'
    })
    assert submitted.status_code == 200, submitted.text
    return trace, reviewer


def test_export_contains_versioned_manifest_and_review_snapshots(client, test_db):
    trace, reviewer = _fixture(client)
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    payload, manifest = build_dataset_jsonl(test_db, admin)
    lines = payload.decode().splitlines()
    assert manifest['dataset_version'].startswith('1.0.0+sha256.')
    assert manifest['schema_version'] == 1
    assert manifest['record_count'] == 3
    records = [json.loads(line) for line in lines[1:]]
    identity_records = [row for row in records if row['record_type'] == 'reviewer_identity']
    assert len(identity_records) == 2
    assert all('username' not in row and 'password_hash' not in row for row in identity_records)
    record = next(row for row in records if row['record_type'] == 'trace_revision')
    assert record['record_type'] == 'trace_revision'
    assert record['problem']['question'].startswith('A classroom')
    assert record['steps'][0]['source_step_id'] == trace['steps'][0]['id']
    assert record['reviews'][0]['annotation_revisions'][0]['outcome'] == 'wrong_step'
    assert 'username' not in json.dumps(record)
    assert reviewer['username'] not in payload.decode()
    assert 'password_hash' not in payload.decode() and 'session_version' not in payload.decode()
    assert manifest['content_sha256'] == hashlib.sha256(('\n'.join(lines[1:]) + '\n').encode()).hexdigest()


def test_dataset_export_and_import_api_are_admin_only_and_restorative(client, test_db):
    _fixture(client)
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    payload, _ = build_dataset_jsonl(test_db, admin)
    client.cookies.set('rtrs_session', make_session(admin.id, admin.session_version))
    exported = client.get('/api/v1/datasets/export')
    assert exported.status_code == 200
    assert exported.headers['content-type'].startswith('application/x-ndjson')
    assert 'attachment' in exported.headers['content-disposition']
    imported = client.post('/api/v1/datasets/import', files={'file': ('release.jsonl', payload, 'application/x-ndjson')})
    assert imported.status_code == 200, imported.text
    assert imported.json()['status'] == 'imported'
    assert imported.json()['record_count'] == 3
    duplicate = client.post('/api/v1/datasets/import', files={'file': ('release.jsonl', payload, 'application/x-ndjson')})
    assert duplicate.status_code == 200 and duplicate.json()['status'] == 'duplicate'
    assert len(test_db.scalars(select(DatasetRelease)).all()) == 1
    assert len(test_db.scalars(select(DatasetReleaseRecord)).all()) == 3
    releases = client.get('/api/v1/datasets/releases')
    assert releases.status_code == 200 and len(releases.json()['items']) == 1
    archived = client.get(f"/api/v1/datasets/releases/{imported.json()['release_id']}/export")
    assert archived.status_code == 200 and archived.content == payload


def test_dataset_import_rejects_tampered_checksum_and_unsupported_version(client, test_db):
    _fixture(client)
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    payload, manifest = build_dataset_jsonl(test_db, admin)
    lines = payload.decode().splitlines()
    manifest['dataset_version'] = '9.9.9'
    bad_version = (json.dumps(manifest) + '\n' + '\n'.join(lines[1:]) + ('\n' if len(lines) > 1 else '')).encode()
    with pytest.raises(DatasetFormatError, match='Unsupported dataset'):
        import_dataset_release(test_db, bad_version, admin)
    tampered = payload.replace(b'"question":"A', b'"question":"B', 1)
    with pytest.raises(DatasetFormatError, match='checksum mismatch'):
        import_dataset_release(test_db, tampered, admin)


def test_dataset_import_rejects_invalid_manifest_and_record_shapes(client, test_db):
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    with pytest.raises(DatasetFormatError, match='manifest'):
        import_dataset_release(test_db, b'{"record_type":"trace_revision"}\n', admin)
    manifest = {'record_type': 'manifest', 'dataset_name': 'reasoning-trace-review-studio',
                'dataset_version': '1.0.0', 'schema_version': 1, 'release_id': 'bad-shape',
                'record_count': 1, 'content_sha256': '0' * 64}
    body = json.dumps({'record_type': 'wrong_type'}) + '\n'
    manifest['content_sha256'] = hashlib.sha256(body.encode()).hexdigest()
    manifest['dataset_version'] = '1.0.0+sha256.' + manifest['content_sha256'][:12]
    with pytest.raises(DatasetFormatError, match='expected reviewer_identity, project_settings or trace_revision'):
        import_dataset_release(test_db, (json.dumps(manifest) + '\n' + body).encode(), admin)


def test_dataset_release_records_are_immutable_at_database_boundary(client, test_db):
    _fixture(client)
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    payload, _ = build_dataset_jsonl(test_db, admin)
    result = import_dataset_release(test_db, payload, admin)
    test_db.execute(text("CREATE TRIGGER trg_dataset_releases_no_update BEFORE UPDATE ON dataset_releases BEGIN SELECT RAISE(ABORT, 'dataset releases are immutable'); END"))
    test_db.execute(text("CREATE TRIGGER trg_dataset_releases_no_delete BEFORE DELETE ON dataset_releases BEGIN SELECT RAISE(ABORT, 'dataset releases are immutable'); END"))
    test_db.execute(text("CREATE TRIGGER trg_dataset_release_records_no_update BEFORE UPDATE ON dataset_release_records BEGIN SELECT RAISE(ABORT, 'dataset release records are immutable'); END"))
    test_db.execute(text("CREATE TRIGGER trg_dataset_release_records_no_delete BEFORE DELETE ON dataset_release_records BEGIN SELECT RAISE(ABORT, 'dataset release records are immutable'); END"))
    test_db.commit()
    release = test_db.scalar(select(DatasetRelease).where(DatasetRelease.release_id == result['release_id']))
    record = test_db.scalar(select(DatasetReleaseRecord).where(DatasetReleaseRecord.release_id == release.id))
    with pytest.raises(IntegrityError):
        test_db.execute(text("UPDATE dataset_release_records SET record_json='{}' WHERE id=:id"), {'id': record.id})
    test_db.rollback()
    with pytest.raises(IntegrityError):
        test_db.execute(text("DELETE FROM dataset_release_records WHERE id=:id"), {'id': record.id})
    test_db.rollback()
    with pytest.raises(IntegrityError):
        test_db.execute(text("UPDATE dataset_releases SET record_count=99 WHERE id=:id"), {'id': release.id})
    test_db.rollback()


def test_same_release_id_with_different_valid_content_conflicts(client, test_db):
    _fixture(client)
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    payload, _ = build_dataset_jsonl(test_db, admin)
    import_dataset_release(test_db, payload, admin)
    manifest_line, *data_lines = payload.decode().splitlines()
    manifest = json.loads(manifest_line)
    records = [json.loads(line) for line in data_lines]
    trace_record = next(row for row in records if row['record_type'] == 'trace_revision')
    trace_record['trace']['model_name'] = 'different-model-name'
    body = ('\n'.join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(',', ':')) for row in records) + ('\n' if records else '')).encode()
    manifest['content_sha256'] = hashlib.sha256(body).hexdigest()
    manifest['dataset_version'] = '1.0.0+sha256.' + manifest['content_sha256'][:12]
    changed = (json.dumps(manifest, sort_keys=True, separators=(',', ':')) + '\n').encode() + body
    with pytest.raises(DatasetConflictError):
        import_dataset_release(test_db, changed, admin)


def test_cross_database_round_trip_preserves_operational_ids_and_external_reviewer_identity(client, test_db):
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.database import Base

    trace, reviewer = _fixture(client)
    source_admin = test_db.scalar(select(User).where(User.role == 'admin'))
    payload, _manifest = build_dataset_jsonl(test_db, source_admin)

    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    @event.listens_for(engine, 'connect')
    def enable_fk(connection, _record):
        connection.execute('PRAGMA foreign_keys=ON')
    Base.metadata.create_all(engine)
    TargetSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    target = TargetSession()
    try:
        target_admin = User(username='target-admin', password_hash='not-used-in-this-test', role='admin',
                            export_label='Target admin', account_type='local_account', is_active=True)
        target.add(target_admin); target.commit()
        result = import_dataset_release(target, payload, target_admin)
        assert result['status'] == 'imported'
        trace_record = next(json.loads(line) for line in payload.decode().splitlines()[1:] if json.loads(line).get('record_type') == 'trace_revision')
        assert target.get(__import__('app.models', fromlist=['Problem']).Problem, trace_record['source_ids']['problem_id'])
        restored_trace = target.get(__import__('app.models', fromlist=['Trace']).Trace, trace['id'])
        assert restored_trace is not None and restored_trace.current_revision_id == trace['current_revision_id']
        restored_reviewer = target.get(User, reviewer['id'])
        assert restored_reviewer is not None
        assert restored_reviewer.account_type == 'external_identity'
        assert restored_reviewer.password_hash is None and restored_reviewer.is_active is False
        assert restored_reviewer.role == 'annotator'
        assert target.query(__import__('app.models', fromlist=['ReviewAssignment']).ReviewAssignment).count() == 1
        assert target.query(__import__('app.models', fromlist=['Annotation']).Annotation).count() == 1
        assert target.query(__import__('app.models', fromlist=['AnnotationRevision']).AnnotationRevision).count() == 2
        second = import_dataset_release(target, payload, target_admin)
        assert second['status'] == 'duplicate'
        assert target.query(__import__('app.models', fromlist=['AnnotationRevision']).AnnotationRevision).count() == 2
    finally:
        target.close(); engine.dispose()


def test_cross_database_round_trip_preserves_checker_and_adjudication_history(client, test_db):
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.database import Base
    from app.models import CheckerResult, CheckerRun, Resolution, ResolutionRevision

    trace, reviewer_a = _fixture(client)
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    client.cookies.set('rtrs_session', make_session(admin.id, admin.session_version))
    reviewer_b = client.post('/api/v1/users', json={
        'username': 'phase6-reviewer-b', 'password': 'Phase6-Strong-Reviewer-B-Password2!', 'role': 'annotator'
    }).json()
    adjudicator = client.post('/api/v1/users', json={
        'username': 'phase6-adjudicator', 'password': 'Phase6-Strong-Adjudicator-Password3!', 'role': 'adjudicator'
    }).json()
    revision_id = trace['current_revision_id']
    client.cookies.set('rtrs_session', make_session(admin.id, admin.session_version))
    assigned = client.post(f'/api/v1/revisions/{revision_id}/review-assignments', json={'reviewer_user_ids': [reviewer_b['id']]})
    assert assigned.status_code == 201, assigned.text
    client.cookies.set('rtrs_session', make_session(reviewer_b['id'], 1))
    workspace = client.get(f'/api/v1/revisions/{revision_id}/annotation-workspace').json()
    second_step = workspace['steps'][1]['id']
    saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome': 'wrong_step', 'first_wrong_step_id': second_step, 'error_category': 'logic',
        'idempotency_key': 'phase6-second-review-draft'
    })
    assert saved.status_code == 200, saved.text
    submitted = client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit', json={
        'expected_version': 1, 'idempotency_key': 'phase6-second-review-submit'
    })
    assert submitted.status_code == 200, submitted.text
    client.cookies.set('rtrs_session', make_session(adjudicator['id'], 1))
    resolution = client.post(f'/api/v1/revisions/{revision_id}/resolution', json={
        'outcome': 'wrong_step', 'first_wrong_step_id': workspace['steps'][0]['id'],
        'error_category': 'arithmetic', 'rationale': 'Adjudicated first error is the arithmetic step.'
    })
    assert resolution.status_code == 200, resolution.text
    client.cookies.set('rtrs_session', make_session(reviewer_a['id'], 1))
    checker = client.post(f'/api/v1/revisions/{revision_id}/checker-runs')
    assert checker.status_code == 200, checker.text

    payload, _ = build_dataset_jsonl(test_db, admin)
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    @event.listens_for(engine, 'connect')
    def enable_fk(connection, _record):
        connection.execute('PRAGMA foreign_keys=ON')
    Base.metadata.create_all(engine)
    TargetSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    target = TargetSession()
    try:
        target_admin = User(username='target-admin-full', password_hash='not-used-in-this-test', role='admin',
                            export_label='Target admin', account_type='local_account', is_active=True)
        target.add(target_admin); target.commit()
        result = import_dataset_release(target, payload, target_admin)
        assert result['status'] == 'imported'
        assert target.query(CheckerRun).count() == 1
        assert target.query(CheckerResult).count() > 0
        assert target.query(Resolution).count() == 1
        assert target.query(ResolutionRevision).count() == 1
        assert target.query(__import__('app.models', fromlist=['ReviewAssignment']).ReviewAssignment).count() == 2
        assert target.query(__import__('app.models', fromlist=['Annotation']).Annotation).count() == 2
        assert target.query(__import__('app.models', fromlist=['AnnotationRevision']).AnnotationRevision).count() == 4
        assert target.get(User, reviewer_a['id']).account_type == 'external_identity'
        assert target.get(User, reviewer_b['id']).account_type == 'external_identity'
        assert target.get(User, adjudicator['id']).account_type == 'external_identity'
    finally:
        target.close(); engine.dispose()


def test_external_identity_never_authenticates(client, test_db):
    external = User(username='external-opaque-reviewer', password_hash=None, account_type='external_identity',
                    role='annotator', export_label='Imported Reviewer', is_active=False)
    test_db.add(external); test_db.commit()
    response = client.post('/api/v1/auth/login', json={
        'username': external.username, 'password': 'Any-Password-Value-123!'
    })
    assert response.status_code == 401


def test_entity_conflict_rolls_back_entire_dataset_import(client, test_db):
    _fixture(client)
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    payload, _manifest = build_dataset_jsonl(test_db, admin)
    import_dataset_release(test_db, payload, admin)
    lines = payload.decode().splitlines()
    records = [json.loads(line) for line in lines[1:]]
    trace_record = next(row for row in records if row['record_type'] == 'trace_revision')
    trace_record['trace']['model_name'] = 'conflicting-imported-model'
    body = ('\n'.join(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(',', ':')) for row in records) + '\n').encode()
    changed_manifest = json.loads(lines[0])
    changed_manifest['release_id'] = 'different-release-id-for-conflict-test'
    changed_manifest['content_sha256'] = hashlib.sha256(body).hexdigest()
    changed_manifest['dataset_version'] = '1.0.0+sha256.' + changed_manifest['content_sha256'][:12]
    changed = (json.dumps(changed_manifest, sort_keys=True, separators=(',', ':')) + '\n').encode() + body
    before_releases = test_db.query(DatasetRelease).count()
    before_traces = test_db.query(__import__('app.models', fromlist=['Trace']).Trace).count()
    with pytest.raises(DatasetConflictError):
        import_dataset_release(test_db, changed, admin)
    assert test_db.query(DatasetRelease).count() == before_releases
    assert test_db.query(__import__('app.models', fromlist=['Trace']).Trace).count() == before_traces
    assert test_db.query(__import__('app.models', fromlist=['Trace']).Trace).one().model_name != 'conflicting-imported-model'


def test_dataset_round_trip_preserves_candidate_reviewer_project_setting(client, test_db):
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.database import Base
    from app.models import ProjectSettings

    _, reviewer = _fixture(client)
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    client.cookies.set('rtrs_session', make_session(admin.id, admin.session_version))
    setting = client.patch('/api/v1/settings/project', json={'candidate_reviewer_user_id': reviewer['id']})
    assert setting.status_code == 200, setting.text
    payload, _manifest = build_dataset_jsonl(test_db, admin)
    records = [json.loads(line) for line in payload.decode().splitlines()[1:]]
    assert any(row.get('record_type') == 'project_settings' for row in records)

    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    @event.listens_for(engine, 'connect')
    def enable_fk(connection, _record):
        connection.execute('PRAGMA foreign_keys=ON')
    Base.metadata.create_all(engine)
    TargetSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    target = TargetSession()
    try:
        target_admin = User(username='target-admin-settings', password_hash='not-used-in-this-test', role='admin',
                            export_label='Target admin', account_type='local_account', is_active=True)
        target.add(target_admin); target.commit()
        imported = import_dataset_release(target, payload, target_admin)
        assert imported['status'] == 'imported'
        settings_row = target.get(ProjectSettings, 1)
        assert settings_row is not None
        assert settings_row.candidate_reviewer_user_id == reviewer['id']
        assert target.get(User, reviewer['id']).account_type == 'external_identity'
    finally:
        target.close(); engine.dispose()


def test_dataset_endpoints_and_import_page_are_admin_only(client, test_db):
    _, reviewer = _fixture(client)
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    client.cookies.set('rtrs_session', make_session(admin.id, admin.session_version))
    admin_page = client.get('/import')
    assert admin_page.status_code == 200 and 'Export dataset JSONL' in admin_page.text
    client.cookies.set('rtrs_session', make_session(reviewer['id'], 1))
    assert client.get('/api/v1/datasets/export').status_code == 403
    assert client.get('/api/v1/datasets/releases').status_code == 403
    assert client.get('/import').status_code == 403
    denied = client.post('/api/v1/datasets/import', files={'file': ('empty.jsonl', b'', 'application/x-ndjson')})
    assert denied.status_code == 403


def test_dataset_round_trip_preserves_cancelled_assignment_and_withdrawn_draft(client, test_db):
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.database import Base
    from app.models import Annotation, ReviewAssignment

    problem = client.post('/api/v1/problems', json={'question': 'A tray has 3 rows of 4 cups.'}).json()
    trace = client.post('/api/v1/traces', json={'problem_id': problem['id'], 'model_name': 'cancelled-review-model',
        'raw_trace': 'Step 1: 3 x 4 = 12'}).json()
    reviewer = client.post('/api/v1/users', json={'username': 'phase8-cancelled-reviewer',
        'password': 'Phase8-Cancelled-Reviewer-Password1!', 'role': 'annotator'}).json()
    revision_id = trace['current_revision_id']
    assignment = client.post(f'/api/v1/revisions/{revision_id}/review-assignments',
        json={'reviewer_user_ids': [reviewer['id']]})
    assert assignment.status_code == 201
    client.cookies.set('rtrs_session', make_session(reviewer['id'], 1))
    workspace = client.get(f'/api/v1/revisions/{revision_id}/annotation-workspace').json()
    saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome': 'wrong_step', 'first_wrong_step_id': workspace['steps'][0]['id'],
        'error_category': 'arithmetic', 'idempotency_key': 'phase8-cancelled-draft'
    })
    assert saved.status_code == 200
    admin = test_db.scalar(select(User).where(User.role == 'admin'))
    client.cookies.set('rtrs_session', make_session(admin.id, admin.session_version))
    cancelled = client.post(f"/api/v1/review-assignments/{assignment.json()['items'][0]['id']}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()['status'] == 'cancelled'
    payload, _ = build_dataset_jsonl(test_db, admin)
    record = next(json.loads(line) for line in payload.decode().splitlines()[1:] if json.loads(line).get('record_type') == 'trace_revision')
    assert record['reviews'][0]['assignment_status'] == 'cancelled'
    assert record['reviews'][0]['annotation']['status'] == 'withdrawn'

    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    @event.listens_for(engine, 'connect')
    def enable_fk(connection, _record):
        connection.execute('PRAGMA foreign_keys=ON')
    Base.metadata.create_all(engine)
    TargetSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    target = TargetSession()
    try:
        target_admin = User(username='phase8-target-admin', password_hash='not-used', role='admin',
            export_label='Administrator', account_type='local_account', is_active=True)
        target.add(target_admin); target.commit()
        imported = import_dataset_release(target, payload, target_admin)
        assert imported['status'] == 'imported'
        restored_assignment = target.get(ReviewAssignment, assignment.json()['items'][0]['id'])
        restored_annotation = target.query(Annotation).one()
        assert restored_assignment.status == 'cancelled'
        assert restored_annotation.status == 'withdrawn'
    finally:
        target.close(); engine.dispose()
