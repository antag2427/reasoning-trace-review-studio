import pytest

from app.checker_service import (
    ArithmeticParser,
    ParseFailure,
    check_step,
    latest_results,
    run_checker,
)
from app.models import CheckerResult, CheckerRun, Problem, Trace, TraceRevision, TraceStep


@pytest.mark.parametrize(('expr','expected'), [('5*3','15'),('12*4','48'),('(8+2)/5','2'),('2^3','8'),('-4+10','6'),('2**3','8')])
def test_safe_arithmetic_parser(expr,expected):
    assert str(ArithmeticParser(expr).parse()) == expected

def test_parser_rejects_calls_attributes_and_names():
    for value in ["__import__('os').system('id')", "x+1", "(1).__class__", "open(1)"]:
        with pytest.raises(ParseFailure): ArithmeticParser(value).parse()

def step(text): return TraceStep(id='step-1',trace_revision_id='rev-1',step_number=1,content=text)

def test_correct_and_incorrect_equations():
    good=check_step(step('We calculate 5 × 3 = 15.'))
    bad=check_step(step('We calculate 12 * 4 = 50.'))
    assert any(x['checker_type']=='arithmetic' and x['status']=='clear' for x in good)
    assert any(x['checker_type']=='arithmetic' and x['status']=='flagged' and x['calculated_value']=='48' for x in bad)

def test_multiple_candidates_in_one_step_are_all_recorded():
    results=check_step(step('5 * 3 = 15 and 4 + 4 = 9.'))
    assert sum(x['checker_type']=='arithmetic' and x['status'] in ('clear','flagged') for x in results)==2

def test_gsm8k_markup():
    results=check_step(step('The result is <<48/2=24>>24.'))
    assert any(x['checker_type']=='arithmetic' and x['status']=='clear' for x in results)

def test_prose_expression_result():
    results=check_step(step('5 * 3 gives 18'))
    assert any(x['checker_type']=='arithmetic' and x['status']=='flagged' for x in results)

def test_unit_conversion_clear_and_flagged():
    good=check_step(step('2 hours = 120 minutes'))
    bad=check_step(step('2 hours = 200 minutes'))
    prose=check_step(step('2 hours is 120 minutes'))
    assert any(x['checker_type']=='unit' and x['status']=='clear' for x in good)
    assert any(x['checker_type']=='unit' and x['status']=='flagged' for x in bad)
    assert any(x['checker_type']=='unit' and x['status']=='clear' for x in prose)

def test_unit_dimension_mismatch():
    results=check_step(step('3 km = 3 kg'))
    assert any(x['checker_type']=='unit' and x['status']=='flagged' and x['finding_code']=='UNIT_DIMENSION_MISMATCH' for x in results)

def test_no_candidate_and_inconclusive_are_explicit():
    results=check_step(step('There are 12 apples in the basket.'))
    assert any(x['checker_type']=='arithmetic' and x['status']=='no_candidate' for x in results)
    unsupported=check_step(step('The square root of 16 is 4.'))
    assert any(x['checker_type']=='arithmetic' and x['status']=='no_candidate' for x in unsupported)

def test_checker_run_persists_versioned_results(test_db):
    problem=Problem(question='What is 5 times 3?',reference_answer='15')
    test_db.add(problem); test_db.flush()
    trace=Trace(problem_id=problem.id,model_name='fixture-model',original_trace_text='5 * 3 = 15',generation_source='imported')
    test_db.add(trace); test_db.flush()
    revision=TraceRevision(trace_id=trace.id,revision_number=1,raw_text_snapshot='5 * 3 = 15')
    test_db.add(revision); test_db.flush()
    trace.current_revision_id=revision.id
    test_db.add(TraceStep(trace_revision_id=revision.id,step_number=1,content='5 * 3 = 15'))
    test_db.commit()
    run,results=run_checker(test_db,revision.id)
    assert run.checker_version and run.config_version and run.status=='completed'
    loaded,rows=latest_results(test_db,revision.id)
    assert loaded.id==run.id and len(rows)==len(results)
    assert test_db.query(CheckerResult).filter_by(checker_run_id=run.id).count()==len(results)
    # A second run is append-only; the first run remains queryable.
    run2,_=run_checker(test_db,revision.id)
    assert run2.id!=run.id
    assert test_db.get(CheckerRun,run.id) is not None

def test_checker_api_stores_evidence_without_changing_human_annotation(client,test_db):
    from app.models import Annotation, Problem, Trace, TraceRevision, TraceStep
    problem=Problem(question='Calculate 12 times 4.',reference_answer='48')
    test_db.add(problem);test_db.flush()
    trace=Trace(problem_id=problem.id,model_name='fixture-model',original_trace_text='12 * 4 = 50',generation_source='imported')
    test_db.add(trace);test_db.flush()
    revision=TraceRevision(trace_id=trace.id,revision_number=1,raw_text_snapshot='12 * 4 = 50')
    test_db.add(revision);test_db.flush();trace.current_revision_id=revision.id
    step=TraceStep(trace_revision_id=revision.id,step_number=1,content='12 * 4 = 50')
    test_db.add(step);test_db.commit()
    admin=client.get('/api/v1/auth/me').json()['user']
    assigned=client.post(f'/api/v1/revisions/{revision.id}/review-assignments',json={'reviewer_user_ids':[admin['id']]})
    assert assigned.status_code==201
    response=client.post(f'/api/v1/revisions/{revision.id}/checker-runs')
    assert response.status_code==200,response.text
    payload=response.json()
    assert payload['run']['status']=='completed'
    assert any(x['status']=='flagged' and x['checker_type']=='arithmetic' for x in payload['results'])
    assert test_db.query(Annotation).count()==0
    stored=client.get(f'/api/v1/revisions/{revision.id}/checker-results')
    assert stored.status_code==200 and stored.json()['run']['id']==payload['run']['id']

def test_unknown_units_are_inconclusive_not_arithmetic():
    results=check_step(step('2 furlongs = 4 miles'))
    assert any(x['checker_type']=='unit' and x['status']=='inconclusive' and x['finding_code']=='UNKNOWN_UNIT' for x in results)
    assert not any(x['checker_type']=='arithmetic' and x['status']=='flagged' for x in results)

def test_count_nouns_are_not_treated_as_physical_units():
    results=check_step(step('5 apples + 3 apples = 8 apples'))
    assert not any(x['checker_type']=='unit' and x['status']=='flagged' for x in results)
    assert not any(x['checker_type']=='arithmetic' and x['status']=='flagged' for x in results)

def test_arithmetic_parser_enforces_division_exponent_nesting_and_length_limits():
    for value in ['1/0','2^13','('*21+'1'+')'*21,'1+'*100+'1','1'*161]:
        with pytest.raises(ParseFailure): ArithmeticParser(value).parse()

def test_step_aggregate_prioritises_flagged_then_inconclusive():
    from app.checker_service import aggregate_status
    assert aggregate_status([{'status':'clear'},{'status':'flagged'}])=='flagged'
    assert aggregate_status([{'status':'clear'},{'status':'inconclusive'}])=='inconclusive'
    assert aggregate_status([{'status':'clear'},{'status':'no_candidate'}])=='clear'
    assert aggregate_status([{'status':'no_candidate'}])=='no_candidate'
