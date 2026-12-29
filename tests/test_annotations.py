from sqlalchemy.exc import IntegrityError

from app.models import Annotation
from app.security import make_session


def setup_trace_and_reviewers(client):
    problem = client.post('/api/v1/problems', json={'question':'Mina has 3 bags with 4 apples each. How many apples?','reference_answer':'12 apples.'}).json()
    trace = client.post('/api/v1/traces', json={'problem_id':problem['id'], 'model_name':'fixture-model', 'raw_trace':'Step 1: 3 x 4 = 12\nStep 2: Answer 12.'}).json()
    reviewer_a = client.post('/api/v1/users', json={'username':'reviewer-one','password':'Reviewer-Strong-Password-123!','role':'annotator'}).json()
    reviewer_b = client.post('/api/v1/users', json={'username':'reviewer-two','password':'Reviewer-Strong-Password-456!','role':'annotator'}).json()
    assigned = client.post(f"/api/v1/revisions/{trace['current_revision_id']}/review-assignments", json={'reviewer_user_ids':[reviewer_a['id']]})
    assert assigned.status_code == 201, assigned.text
    return problem, trace, reviewer_a, reviewer_b


def as_user(client, user):
    client.cookies.set('rtrs_session', make_session(user['id'], 1))


def test_annotator_saves_and_submits_first_wrong_step(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    revision_id = trace['current_revision_id']
    as_user(client, reviewer)
    queue = client.get('/api/v1/annotation-queue/mine')
    assert queue.status_code == 200 and queue.json()['total'] == 1
    page = client.get('/annotation-queue')
    assert page.status_code == 200 and 'Available trace revisions' in page.text
    workspace_page = client.get(f'/annotate/{revision_id}')
    assert workspace_page.status_code == 200 and 'Reasoning steps' in workspace_page.text
    workspace_response = client.get(f'/api/v1/revisions/{revision_id}/annotation-workspace')
    workspace = workspace_response.json()
    assert 'reference_answer' not in workspace['problem']
    reference = client.get(f'/api/v1/revisions/{revision_id}/reference-answer')
    assert reference.status_code == 200 and reference.json()['reference_answer'] == '12 apples.'
    step_id = workspace['steps'][0]['id']
    saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'wrong_step','first_wrong_step_id':step_id,'error_category':'arithmetic',
        'review_note':'Review fixture note.','expected_version':None,'idempotency_key':'draft-save-0001'})
    assert saved.status_code == 200, saved.text
    annotation = saved.json()['annotation']
    assert annotation['status'] == 'draft' and annotation['version'] == 1
    own_draft_queue = client.get('/api/v1/annotation-queue/mine').json()
    assert own_draft_queue['total'] == 1 and own_draft_queue['items'][0]['annotation_status'] == 'draft'
    persisted = client.get(f'/api/v1/revisions/{revision_id}/annotation-workspace').json()['annotation']
    assert persisted['id'] == annotation['id'] and persisted['version'] == 1
    submitted = client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit', json={
        'expected_version':1,'idempotency_key':'submit-key-0001'})
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()['annotation']['status'] == 'submitted'
    history = client.get(f"/api/v1/annotations/{annotation['id']}/history")
    assert history.status_code == 200
    assert [x['status'] for x in history.json()['items']] == ['draft','submitted']
    assert client.get('/api/v1/annotation-queue/mine').json()['total'] == 0
    assert client.get('/api/v1/annotation-queue/mine?completed=true').json()['total'] == 1
    completed = client.get('/annotation-queue?completed=true')
    assert completed.status_code == 200
    assert 'Submitted reviews' in completed.text and 'View submitted review' in completed.text
    assert 'No submitted reviews yet' not in completed.text
    assert 'No available traces' in client.get('/annotation-queue').text
    assert 'Return to first page' in client.get('/annotation-queue?completed=true&offset=25').text
    assert 'View submitted review' in client.get('/review-queue').text



def test_unclear_and_unannotatable_can_be_saved_but_not_submitted(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer); revision_id = trace['current_revision_id']
    for outcome, key in [('unclear','unclear-draft-01'),('unannotatable','unannotatable-draft-01')]:
        saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
            'outcome':outcome,'expected_version':None if outcome == 'unclear' else 1,
            'idempotency_key':key})
        assert saved.status_code == 200, saved.text
    # Current version is 2 after the second draft save.
    result = client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit', json={
        'expected_version':2,'idempotency_key':'unclear-submit-01'})
    assert result.status_code == 422


def test_incomplete_wrong_step_draft_can_be_saved_but_not_submitted(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer); revision_id = trace['current_revision_id']
    partial = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'wrong_step','expected_version':None,'idempotency_key':'partial-wrong-step-01'})
    assert partial.status_code == 200 and partial.json()['annotation']['status'] == 'draft'
    response = client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit', json={
        'expected_version':1,'idempotency_key':'partial-submit-0001'})
    assert response.status_code == 422


def test_no_error_can_be_submitted(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer); revision_id = trace['current_revision_id']
    saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'no_error','expected_version':None,'idempotency_key':'no-error-draft-0001'})
    assert saved.status_code == 200
    result = client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit', json={
        'expected_version':1,'idempotency_key':'no-error-submit-0001'})
    assert result.status_code == 200
    assert result.json()['annotation']['outcome'] == 'no_error'


def test_cross_revision_step_is_rejected_by_api_and_database(client, test_db):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    revision_id = trace['current_revision_id']
    problem2 = client.post('/api/v1/problems', json={'question':'Different problem: 2 plus 2?'}).json()
    trace2 = client.post('/api/v1/traces', json={'problem_id':problem2['id'],'model_name':'fixture-model','raw_trace':'Step 1: 2 + 2 = 4'}).json()
    foreign_step = trace2['steps'][0]['id']
    as_user(client, reviewer)
    response = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'wrong_step','first_wrong_step_id':foreign_step,'error_category':'logic',
        'expected_version':None,'idempotency_key':'foreign-step-0001'})
    assert response.status_code == 422
    # Direct persistence bypass is also rejected by the composite FK.
    user_row = test_db.query(__import__('app.models', fromlist=['User']).User).filter_by(username='reviewer-one').one()
    invalid = Annotation(trace_revision_id=revision_id, annotator_user_id=user_row.id, status='draft',
        outcome='wrong_step', first_wrong_step_id=foreign_step, error_category='logic', version=1)
    test_db.add(invalid)
    try:
        test_db.commit()
        assert False, 'Composite foreign key should reject cross-revision step reference.'
    except IntegrityError:
        test_db.rollback()


def test_stale_annotation_version_does_not_overwrite(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer); revision_id = trace['current_revision_id']
    step_id = client.get(f'/api/v1/revisions/{revision_id}/annotation-workspace').json()['steps'][0]['id']
    first = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'wrong_step','first_wrong_step_id':step_id,'error_category':'logic',
        'expected_version':None,'idempotency_key':'stale-first-0001'})
    assert first.status_code == 200
    second = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'no_error','expected_version':1,'idempotency_key':'stale-second-0001'})
    assert second.status_code == 200
    stale = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'wrong_step','first_wrong_step_id':step_id,'error_category':'logic',
        'expected_version':1,'idempotency_key':'stale-third-0001'})
    assert stale.status_code == 409


def test_first_reviewer_owns_revision_and_second_cannot_read_or_overwrite(client):
    _, trace, reviewer_a, reviewer_b = setup_trace_and_reviewers(client)
    revision_id = trace['current_revision_id']
    as_user(client, reviewer_a)
    saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'unclear','expected_version':None,'idempotency_key':'owner-draft-0001'})
    assert saved.status_code == 200
    as_user(client, reviewer_b)
    assert client.get(f'/api/v1/revisions/{revision_id}/annotation-workspace').status_code == 403
    assert client.get(f'/api/v1/revisions/{revision_id}/annotation-status').status_code == 403
    assert client.get('/api/v1/annotation-queue/mine').json()['total'] == 0
    denied = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'no_error','expected_version':None,'idempotency_key':'peer-overwrite-0001'})
    assert denied.status_code == 403


def test_idempotent_draft_retry_does_not_append_duplicate_history(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer); revision_id = trace['current_revision_id']
    body = {'outcome':'unclear','expected_version':None,'idempotency_key':'same-draft-key-001'}
    first = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json=body)
    repeated = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json=body)
    assert first.status_code == repeated.status_code == 200
    assert repeated.json()['replayed'] is True
    history = client.get(f"/api/v1/annotations/{first.json()['annotation']['id']}/history").json()['items']
    assert len(history) == 1


def test_submitted_annotation_can_be_edited_into_new_draft_snapshot(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer); revision_id = trace['current_revision_id']
    step_id = client.get(f'/api/v1/revisions/{revision_id}/annotation-workspace').json()['steps'][0]['id']
    saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'wrong_step','first_wrong_step_id':step_id,'error_category':'arithmetic',
        'expected_version':None,'idempotency_key':'edit-after-save-001'})
    submitted = client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit', json={
        'expected_version':1,'idempotency_key':'edit-after-submit-001'})
    assert submitted.status_code == 200
    edited = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'no_error','expected_version':2,'idempotency_key':'edit-after-submit-002'})
    assert edited.status_code == 200 and edited.json()['annotation']['status'] == 'draft'
    history = client.get(f"/api/v1/annotations/{saved.json()['annotation']['id']}/history").json()['items']
    assert [x['status'] for x in history] == ['draft','submitted','draft']


def test_annotation_status_hides_peer_ownership(client):
    _, trace, reviewer_a, reviewer_b = setup_trace_and_reviewers(client)
    revision_id = trace['current_revision_id']
    as_user(client, reviewer_a)
    saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'unclear','expected_version':None,'idempotency_key':'status-owner-save-01'})
    assert saved.status_code == 200
    as_user(client, reviewer_b)
    response = client.get(f'/api/v1/revisions/{revision_id}/annotation-status')
    assert response.status_code == 403


def test_new_trace_revision_does_not_inherit_annotation(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    revision_id = trace['current_revision_id']
    as_user(client, reviewer)
    saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'unclear','expected_version':None,'idempotency_key':'old-revision-save-01'})
    assert saved.status_code == 200
    client.get('/api/v1/auth/me').json()['user']
    # Use the original administrator session to create a new immutable trace revision.
    client.cookies.set('rtrs_session', make_session('invalid-admin-id', 1))
    # The admin id is available from the test database user created by the client fixture.
    from app.database import get_db
    from app.main import app
    db = next(app.dependency_overrides[get_db]())
    admin_row = db.query(__import__('app.models', fromlist=['User']).User).filter_by(username='admin').one()
    client.cookies.set('rtrs_session', make_session(admin_row.id, admin_row.session_version))
    changed = client.post(f"/api/v1/traces/{trace['id']}/revisions", json={
        'expected_current_revision_id':revision_id,'steps':['Updated step one','Updated step two'],'edit_reason':'Phase 2 revision isolation test'})
    assert changed.status_code == 201, changed.text
    new_revision_id = changed.json()['id']
    as_user(client, reviewer)
    status = client.get(f'/api/v1/revisions/{new_revision_id}/annotation-status')
    assert status.status_code == 403  # the new revision has no reviewer assignment


def test_annotation_and_history_write_roll_back_together_on_history_failure(client, test_db):
    from sqlalchemy import text

    from app.models import AnnotationRevision
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer)
    test_db.execute(text("CREATE TRIGGER force_annotation_history_failure BEFORE INSERT ON annotation_revisions WHEN NEW.idempotency_key = 'force-fail' BEGIN SELECT RAISE(ABORT, 'forced test failure'); END"))
    response = client.put(f"/api/v1/revisions/{trace['current_revision_id']}/my-annotation", json={
        'outcome':'unclear','expected_version':None,'idempotency_key':'force-fail'})
    assert response.status_code == 409
    assert test_db.query(Annotation).filter_by(trace_revision_id=trace['current_revision_id']).count() == 0
    assert test_db.query(AnnotationRevision).count() == 0


def test_queue_pagination_is_stable_and_bounded(client):
    _, _trace, reviewer, _ = setup_trace_and_reviewers(client)
    problem = client.post('/api/v1/problems', json={'question':'A second unreviewed problem?'}).json()
    second = client.post('/api/v1/traces', json={'problem_id':problem['id'],'model_name':'fixture-model','raw_trace':'Step 1: 1 + 1 = 2'}).json()
    assigned = client.post(f"/api/v1/revisions/{second['current_revision_id']}/review-assignments", json={'reviewer_user_ids':[reviewer['id']]})
    assert assigned.status_code == 201
    as_user(client, reviewer)
    first_page = client.get('/api/v1/annotation-queue/mine?limit=1&offset=0')
    second_page = client.get('/api/v1/annotation-queue/mine?limit=1&offset=1')
    assert first_page.status_code == second_page.status_code == 200
    assert first_page.json()['total'] == 2 and second_page.json()['total'] == 2
    assert first_page.json()['items'][0]['trace_revision_id'] != second_page.json()['items'][0]['trace_revision_id']
    assert first_page.json()['limit'] == 1


def test_no_error_with_step_or_category_is_rejected(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer); revision_id = trace['current_revision_id']
    step_id = client.get(f'/api/v1/revisions/{revision_id}/annotation-workspace').json()['steps'][0]['id']
    response = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'no_error','first_wrong_step_id':step_id,'error_category':'logic',
        'expected_version':None,'idempotency_key':'invalid-no-error-001'})
    assert response.status_code == 422


def test_annotation_queue_has_honest_empty_state(client):
    reviewer = client.post('/api/v1/users', json={'username':'empty-reviewer','password':'Empty-Reviewer-Password-123!','role':'annotator'}).json()
    as_user(client, reviewer)
    response = client.get('/annotation-queue')
    assert response.status_code == 200 and 'No available traces' in response.text


def test_adjudicator_role_cannot_start_phase2_first_pass_review(client):
    _, trace, _, _ = setup_trace_and_reviewers(client)
    adjudicator = client.post('/api/v1/users', json={'username':'adjudicator-only','password':'Adjudicator-Strong-Password-123!','role':'adjudicator'}).json()
    as_user(client, adjudicator)
    assert client.get('/api/v1/annotation-queue/mine').status_code == 403
    assert client.get(f"/api/v1/revisions/{trace['current_revision_id']}/annotation-workspace").status_code == 403


def test_idempotency_key_cannot_be_reused_for_different_or_superseded_payload(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer); revision_id = trace['current_revision_id']
    first = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'unclear','expected_version':None,'idempotency_key':'immutable-key-0001'})
    assert first.status_code == 200
    changed_payload = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'unannotatable','expected_version':None,'idempotency_key':'immutable-key-0001'})
    assert changed_payload.status_code == 409
    next_save = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'no_error','expected_version':1,'idempotency_key':'new-key-0002'})
    assert next_save.status_code == 200
    old_retry = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'unclear','expected_version':None,'idempotency_key':'immutable-key-0001'})
    assert old_retry.status_code == 409


def test_idempotent_submission_retry_returns_existing_snapshot(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer); revision_id = trace['current_revision_id']
    saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome':'no_error','expected_version':None,'idempotency_key':'submit-retry-draft-01'})
    assert saved.status_code == 200
    body = {'expected_version':1,'idempotency_key':'submit-retry-key-01'}
    first = client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit', json=body)
    retry = client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit', json=body)
    assert first.status_code == retry.status_code == 200
    assert retry.json()['replayed'] is True
    assert first.json()['snapshot_id'] == retry.json()['snapshot_id']


def test_reference_answer_is_not_exposed_by_general_problem_or_trace_views(client):
    problem = client.post('/api/v1/problems', json={
        'question': 'A word problem asks for a total.', 'reference_answer': 'SENSITIVE ANSWER 8642'
    }).json()
    trace = client.post('/api/v1/traces', json={
        'problem_id': problem['id'], 'model_name': 'answer-gate-test', 'raw_trace': 'Step 1: 8 + 6 = 14'
    }).json()
    problem_detail = client.get(f"/api/v1/problems/{problem['id']}")
    problem_list = client.get('/api/v1/problems')
    trace_page = client.get(f"/traces/{trace['id']}")
    assert problem_detail.status_code == 200 and 'reference_answer' not in problem_detail.json()
    assert all('reference_answer' not in row for row in problem_list.json()['items'])
    assert 'SENSITIVE ANSWER 8642' not in trace_page.text


def test_new_submission_key_cannot_resubmit_without_new_draft(client):
    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    revision_id = trace['current_revision_id']
    as_user(client, reviewer)
    client.get(f'/api/v1/revisions/{revision_id}/annotation-workspace').json()
    saved = client.put(f'/api/v1/revisions/{revision_id}/my-annotation', json={
        'outcome': 'no_error', 'idempotency_key': 'single-submit-draft'
    })
    assert saved.status_code == 200
    first = client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit', json={
        'expected_version': 1, 'idempotency_key': 'single-submit-first'
    })
    assert first.status_code == 200
    repeated = client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit', json={
        'expected_version': 2, 'idempotency_key': 'single-submit-second-key'
    })
    assert repeated.status_code == 409
    history = client.get(f"/api/v1/annotations/{saved.json()['annotation']['id']}/history").json()
    assert [item['status'] for item in history['items']] == ['draft', 'submitted']


def test_initial_draft_conflict_rolls_back(client, test_db):
    from sqlalchemy import text

    _, trace, reviewer, _ = setup_trace_and_reviewers(client)
    as_user(client, reviewer)
    test_db.execute(text("CREATE TRIGGER first_write_collision BEFORE INSERT ON annotations "
                         "BEGIN SELECT RAISE(ABORT, 'simulated collision'); END"))
    result = client.put(f"/api/v1/revisions/{trace['current_revision_id']}/my-annotation", json={
        "outcome": "unclear", "expected_version": None, "idempotency_key": "fixture-first-save"})
    assert result.status_code == 409
    assert test_db.query(Annotation).count() == 0
    assert test_db.scalar(text("select count(*) from annotation_revisions")) == 0
