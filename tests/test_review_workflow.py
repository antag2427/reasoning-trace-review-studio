import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.models import Annotation, AnnotationRevision, ResolutionRevision
from app.review_service import _kappa
from app.security import make_session


def _fixture(client):
    problem=client.post('/api/v1/problems',json={'question':'A box has 5 rows of 4 items. How many?','reference_answer':'20'}).json()
    trace=client.post('/api/v1/traces',json={'problem_id':problem['id'],'model_name':'phase4-model','raw_trace':'Step 1: 5 x 4 = 20\nStep 2: There are 20 items.'}).json()
    a=client.post('/api/v1/users',json={'username':'phase4-reviewer-a','password':'Strong-Reviewer-Password-A1!','role':'annotator'}).json()
    b=client.post('/api/v1/users',json={'username':'phase4-reviewer-b','password':'Strong-Reviewer-Password-B2!','role':'annotator'}).json()
    adj=client.post('/api/v1/users',json={'username':'phase4-adjudicator','password':'Strong-Adjudicator-Password-C3!','role':'adjudicator'}).json()
    return trace,a,b,adj


def _as(client,user):
    client.cookies.set('rtrs_session',make_session(user['id'],1))


def _submit(client,revision_id,user,step_id,outcome='wrong_step',category='arithmetic',key=''):
    _as(client,user)
    payload={'outcome':outcome,'first_wrong_step_id':step_id if outcome=='wrong_step' else None,
             'error_category':category if outcome=='wrong_step' else None,'review_note':f'Private note {user["username"]}',
             'expected_version':None,'idempotency_key':f'draft-{key}'}
    saved=client.put(f'/api/v1/revisions/{revision_id}/my-annotation',json=payload)
    assert saved.status_code==200,saved.text
    submitted=client.post(f'/api/v1/revisions/{revision_id}/my-annotation/submit',json={'expected_version':1,'idempotency_key':f'submit-{key}'})
    assert submitted.status_code==200,submitted.text
    return submitted.json()


def test_two_distinct_review_slots_and_blind_independent_submissions(client):
    trace,a,b,_=_fixture(client); rid=trace['current_revision_id']; _admin = {'id':client.get('/api/v1/auth/me').json()['user']['id']}
    assigned=client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[a['id'],b['id']]})
    assert assigned.status_code==201,assigned.text
    assert [x['review_slot'] for x in assigned.json()['items']]==[1,2]
    pending=client.get('/api/v1/agreement').json()['counts']
    assert pending['assigned_pairs']==1 and pending['pending_second_review']==1
    assert client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[a['id']] }).status_code==409
    _as(client,a)
    workspace=client.get(f'/api/v1/revisions/{rid}/annotation-workspace').json()
    step=workspace['steps'][0]['id']
    first=_submit(client,rid,a,step,key='a')
    _as(client,b)
    second_workspace=client.get(f'/api/v1/revisions/{rid}/annotation-workspace')
    assert second_workspace.status_code==200
    assert second_workspace.json()['annotation'] is None
    second=_submit(client,rid,b,step,key='b')
    assert first['annotation']['status']==second['annotation']['status']=='submitted'
    assert client.get('/api/v1/review-assignments/mine').status_code==200


def test_agreement_and_kappa_fixtures():
    observed,expected,kappa=_kappa(['STEP_1','STEP_2','NO_ERROR','STEP_1'],['STEP_1','STEP_2','NO_ERROR','STEP_1'])
    assert observed==1 and expected==0.375 and kappa==1
    observed,expected,kappa=_kappa(['STEP_1','STEP_2'],['STEP_2','STEP_1'])
    assert observed==0 and expected==0.5 and kappa==-1
    observed,expected,kappa=_kappa(['STEP_1','STEP_1','STEP_2','NO_ERROR'],['STEP_1','STEP_2','STEP_2','NO_ERROR'])
    assert observed==0.75 and expected==0.3125 and abs(kappa-0.63636363636)<1e-9
    observed,expected,kappa=_kappa(['NO_ERROR','NO_ERROR'],['NO_ERROR','NO_ERROR'])
    assert observed==1 and expected==1 and kappa is None


def test_adjudication_binds_exact_snapshots_and_becomes_stale_after_edit(client, test_db):
    trace,a,b,adj=_fixture(client); rid=trace['current_revision_id']
    assigned=client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[a['id'],b['id']]})
    assert assigned.status_code==201,assigned.text
    _as(client,a); ws=client.get(f'/api/v1/revisions/{rid}/annotation-workspace').json(); step=ws['steps'][0]['id']
    sub_a=_submit(client,rid,a,step,key='resolution-a')
    sub_b=_submit(client,rid,b,step,category='unit',key='resolution-b')
    pair=client.get(f'/api/v1/revisions/{rid}/review-pair')
    assert pair.status_code==403
    _as(client,adj)
    pair=client.get(f'/api/v1/revisions/{rid}/review-pair')
    assert pair.status_code==200
    assert {x['snapshot_id'] for x in pair.json()['items']}=={sub_a['snapshot_id'],sub_b['snapshot_id']}
    agreement=client.get('/api/v1/agreement').json()
    assert agreement['first_step']['exact_agreement']==1.0
    assert agreement['full_annotation']['exact_agreement']==0.0
    assert agreement['category']['denominator']==1 and agreement['category']['exact_agreement']==0.0
    saved=client.post(f'/api/v1/revisions/{rid}/resolution',json={'outcome':'wrong_step','first_wrong_step_id':step,'error_category':'arithmetic','rationale':'Both labels agree on the earliest arithmetic error.'})
    assert saved.status_code==200,saved.text
    resolution=saved.json(); assert set(resolution['source_snapshot_ids'])=={sub_a['snapshot_id'],sub_b['snapshot_id']}
    history=test_db.scalar(select(ResolutionRevision).where(ResolutionRevision.resolution_id==resolution['id']))
    test_db.execute(text("CREATE TRIGGER IF NOT EXISTS trg_resolution_revisions_no_update BEFORE UPDATE ON resolution_revisions BEGIN SELECT RAISE(ABORT, 'resolution history is immutable'); END"))
    test_db.execute(text("CREATE TRIGGER IF NOT EXISTS trg_resolution_revisions_no_delete BEFORE DELETE ON resolution_revisions BEGIN SELECT RAISE(ABORT, 'resolution history is immutable'); END"))
    test_db.commit()
    with pytest.raises(IntegrityError):
        test_db.execute(text("UPDATE resolution_revisions SET rationale='tampered' WHERE id=:id"),{"id":history.id})
    test_db.rollback()
    with pytest.raises(IntegrityError):
        test_db.execute(text("DELETE FROM resolution_revisions WHERE id=:id"),{"id":history.id})
    test_db.rollback()
    assert client.get(f'/api/v1/revisions/{rid}/resolution').json()['resolution']['stale'] is False
    _as(client,a)
    edit=client.put(f'/api/v1/revisions/{rid}/my-annotation',json={'outcome':'no_error','expected_version':2,'idempotency_key':'phase4-edit-after-adjudication'})
    assert edit.status_code==200,edit.text
    _as(client,adj)
    assert client.get(f'/api/v1/revisions/{rid}/resolution').json()['resolution']['stale'] is True
    _as(client,a)
    resubmitted=client.post(f'/api/v1/revisions/{rid}/my-annotation/submit',json={'expected_version':3,'idempotency_key':'resolution-a-resubmit'})
    assert resubmitted.status_code==200,resubmitted.text
    _as(client,adj)
    no_reason=client.post(f'/api/v1/revisions/{rid}/resolution',json={'outcome':'no_error','rationale':'Updated final decision.'})
    assert no_reason.status_code==422
    corrected=client.post(f'/api/v1/revisions/{rid}/resolution',json={'outcome':'no_error','rationale':'Reviewer A corrected the source label; reviewer B still identifies a wrong step.','change_reason':'Re-adjudicated after reviewer A resubmitted.'})
    assert corrected.status_code==200 and corrected.json()['revision_number']==2
    assert client.get(f'/api/v1/revisions/{rid}/resolution').json()['resolution']['stale'] is False
    resolution_history = client.get(f'/api/v1/revisions/{rid}/resolution/history')
    assert resolution_history.status_code == 200 and len(resolution_history.json()['items']) == 2
    assert resolution_history.json()['items'][1]['change_reason'] == 'Re-adjudicated after reviewer A resubmitted.'
    history=client.get("/api/v1/annotations/"+sub_a['annotation']['id']+"/history")
    assert history.status_code==200 and len(history.json()['items'])==4


def test_adjudicator_cannot_be_assigned_annotator_and_adjudicate_same_pair(client):
    trace,a,b,_adj=_fixture(client); rid=trace['current_revision_id']
    result=client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[a['id'],b['id']]})
    assert result.status_code==201
    _as(client,a); ws=client.get(f'/api/v1/revisions/{rid}/annotation-workspace').json(); step=ws['steps'][0]['id']
    _submit(client,rid,a,step,key='forbidden-a'); _submit(client,rid,b,step,key='forbidden-b')
    _as(client,a)
    denied=client.get(f'/api/v1/revisions/{rid}/review-pair')
    assert denied.status_code==403


def test_cancelled_assignment_withdraws_draft_and_preserves_slot(client, test_db):
    admin_id=client.get('/api/v1/auth/me').json()['user']['id']
    trace,a,b,_=_fixture(client); rid=trace['current_revision_id']
    assigned=client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[a['id'],b['id']]})
    assert assigned.status_code==201
    _as(client,a); ws=client.get(f'/api/v1/revisions/{rid}/annotation-workspace').json(); step=ws['steps'][0]['id']
    saved=client.put(f'/api/v1/revisions/{rid}/my-annotation',json={'outcome':'wrong_step','first_wrong_step_id':step,'error_category':'logic','expected_version':None,'idempotency_key':'cancel-draft'})
    assert saved.status_code==200
    _as(client,{'id':admin_id})
    cancelled=client.post(f"/api/v1/review-assignments/{assigned.json()['items'][0]['id']}/cancel")
    assert cancelled.status_code==200 and cancelled.json()['status']=='cancelled'
    ann=test_db.scalar(select(Annotation).where(Annotation.trace_revision_id==rid,Annotation.annotator_user_id==a['id']))
    snap=test_db.scalar(select(AnnotationRevision).where(AnnotationRevision.annotation_id==ann.id).order_by(AnnotationRevision.revision_number.desc()).limit(1))
    import json
    assert ann.status=='withdrawn' and snap.status=='draft' and json.loads(snap.snapshot_json)['withdrawn'] is True
    _as(client,a)
    assert client.get(f'/api/v1/revisions/{rid}/annotation-workspace').status_code==403
    # The assignment slot is retained; a new assignment cannot silently take its place.
    _as(client,{'id':admin_id})
    assert client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[b['id']]}).status_code==409


def test_second_reviewer_can_be_added_to_existing_single_review_slot(client):
    trace,a,b,_=_fixture(client); rid=trace['current_revision_id']
    first=client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[a['id']]})
    assert first.status_code==201 and first.json()['items'][0]['review_slot']==1
    single=client.get('/api/v1/agreement').json()['counts']
    assert single['one_slot_assignments']==1 and single['eligible_pairs']==0
    second=client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[b['id']]})
    assert second.status_code==201 and second.json()['items'][0]['review_slot']==2
    _as(client,a)
    assert client.get('/api/v1/review-assignments/mine').json()['items'][0]['review_slot']==1
    _as(client,b)
    assert client.get('/api/v1/review-assignments/mine').json()['items'][0]['review_slot']==2


def test_phase4_pages_render_for_their_authorized_roles(client):
    trace,a,b,adj=_fixture(client); rid=trace['current_revision_id']
    assigned=client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[a['id']]})
    assert assigned.status_code==201
    assert client.get('/review-admin').status_code==200
    _as(client,a)
    reviewer_page=client.get('/review-queue')
    assert reviewer_page.status_code==200 and 'Peer labels remain hidden' in reviewer_page.text
    second=client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[b['id']]})
    assert second.status_code==403  # reviewer cannot assign slots
    _as(client,adj)
    assert client.get('/agreement').status_code==200
    assert client.get(f'/adjudication/{rid}').status_code==200


def test_annotation_requires_a_matching_assignment_foreign_key(client, test_db):
    from app.models import Annotation, uid
    trace,a,_b,_=_fixture(client)
    row=Annotation(id=uid(),trace_revision_id=trace['current_revision_id'],annotator_user_id=a['id'],
        status='draft',outcome=None,version=1)
    test_db.add(row)
    with pytest.raises(IntegrityError):
        test_db.commit()
    test_db.rollback()


def test_different_first_steps_exclude_category_comparison(client):
    trace,a,b,adj=_fixture(client); rid=trace['current_revision_id']
    assigned=client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[a['id'],b['id']]})
    assert assigned.status_code==201
    _as(client,a); steps=client.get(f'/api/v1/revisions/{rid}/annotation-workspace').json()['steps']
    assert len(steps)>=2
    _submit(client,rid,a,steps[0]['id'],category='logic',key='different-step-a')
    _submit(client,rid,b,steps[1]['id'],category='arithmetic',key='different-step-b')
    _as(client,adj)
    report=client.get('/api/v1/agreement').json()
    assert report['first_step']['exact_agreement']==0.0
    assert report['category']['denominator']==0
    assert report['pairs'][0]['category_comparable'] is False


def test_agreement_counts_non_definitive_draft_pairs_as_pending(client):
    trace,a,b,adj=_fixture(client); rid=trace['current_revision_id']
    assigned=client.post(f'/api/v1/revisions/{rid}/review-assignments',json={'reviewer_user_ids':[a['id'],b['id']]})
    assert assigned.status_code==201
    _as(client,a)
    unclear=client.put(f'/api/v1/revisions/{rid}/my-annotation',json={
        'outcome':'unclear','idempotency_key':'agreement-unclear-draft'
    })
    assert unclear.status_code==200
    _as(client,b)
    incomplete=client.put(f'/api/v1/revisions/{rid}/my-annotation',json={
        'outcome':'wrong_step','idempotency_key':'agreement-incomplete-draft'
    })
    assert incomplete.status_code==200
    _as(client,adj)
    report=client.get('/api/v1/agreement').json()
    assert report['counts']['pending_second_review']==1
    assert report['counts']['non_definitive_pairs']==1
    assert report['counts']['eligible_pairs']==0
