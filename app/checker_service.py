"""Deterministic, bounded arithmetic and unit pre-flags for immutable trace revisions."""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation, localcontext

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CheckerResult, CheckerRun, TraceRevision, TraceStep, uid, utcnow

CHECKER_VERSION = "0.1.2"
CONFIG_VERSION = "school-math-bounded-v1"
MAX_STEP_CHARS = 12000
MAX_EXPR_CHARS = 160
MAX_TOKENS = 100
MAX_DEPTH = 20
MAX_EXPONENT = 12

class ParseFailure(Exception): pass

_TOKEN = re.compile(r"\s*(?:(\d+(?:\.\d+)?)|(\*\*)|([()+*/^\-])|(×|·|÷))")
class ArithmeticParser:
    def __init__(self, source: str):
        source = source.strip()
        if len(source) > MAX_EXPR_CHARS: raise ParseFailure("Expression exceeds length limit.")
        self.tokens=[]; pos=0
        while pos < len(source):
            m=_TOKEN.match(source,pos)
            if not m: raise ParseFailure("Unsupported token in expression.")
            self.tokens.append(m.group(1) or m.group(2) or m.group(3) or ({"×":"*","·":"*","÷":"/"}.get(m.group(4))))
            pos=m.end()
            if len(self.tokens)>MAX_TOKENS: raise ParseFailure("Expression exceeds token limit.")
        self.i=0; self.depth=0
    def peek(self): return self.tokens[self.i] if self.i<len(self.tokens) else None
    def take(self):
        t=self.peek()
        if t is None: raise ParseFailure("Unexpected end of expression.")
        self.i+=1; return t
    def parse(self):
        with localcontext() as ctx:
            ctx.prec=40
            value=self.expr()
            if self.peek() is not None: raise ParseFailure("Unexpected trailing token.")
            if not value.is_finite() or abs(value)>Decimal("1e30"): raise ParseFailure("Numeric result outside supported range.")
            return value
    def expr(self):
        v=self.term()
        while self.peek() in ('+','-'):
            op=self.take(); rhs=self.term(); v=v+rhs if op=='+' else v-rhs
        return v
    def term(self):
        v=self.unary()
        while self.peek() in ('*','/'):
            op=self.take(); rhs=self.unary()
            if op=='/' and rhs==0: raise ParseFailure("Division by zero.")
            v=v*rhs if op=='*' else v/rhs
        return v
    def power(self):
        v=self.primary()
        if self.peek() in ('^','**'):
            self.take(); exponent=self.unary()
            if exponent != exponent.to_integral_value() or abs(exponent)>MAX_EXPONENT: raise ParseFailure("Exponent must be an integer between -12 and 12.")
            if v==0 and exponent<0: raise ParseFailure("Zero cannot have a negative exponent.")
            v=v**int(exponent)
        return v
    def unary(self):
        if self.peek() in ('+','-'):
            op=self.take(); v=self.unary(); return v if op=='+' else -v
        return self.power()
    def primary(self):
        t=self.take()
        if t=='(':
            self.depth+=1
            if self.depth>MAX_DEPTH: raise ParseFailure("Expression nesting limit exceeded.")
            v=self.expr()
            if self.take()!=')': raise ParseFailure("Missing closing parenthesis.")
            self.depth-=1; return v
        try: return Decimal(t)
        except InvalidOperation as exc: raise ParseFailure("Expected a number.") from exc

# Fixed, allowlisted scale factors to canonical SI-like magnitudes. No dynamic unit parsing.
UNITS={
 'mm':('length',Decimal('0.001')),'cm':('length',Decimal('0.01')),'m':('length',Decimal(1)),'km':('length',Decimal(1000)),
 's':('time',Decimal(1)),'sec':('time',Decimal(1)),'second':('time',Decimal(1)),'seconds':('time',Decimal(1)),
 'min':('time',Decimal(60)),'minute':('time',Decimal(60)),'minutes':('time',Decimal(60)),
 'h':('time',Decimal(3600)),'hr':('time',Decimal(3600)),'hour':('time',Decimal(3600)),'hours':('time',Decimal(3600)),
 'mg':('mass',Decimal('0.001')),'g':('mass',Decimal(1)),'kg':('mass',Decimal(1000)),
 'ml':('volume',Decimal('0.001')),'l':('volume',Decimal(1)),'liter':('volume',Decimal(1)),'litre':('volume',Decimal(1)),
 'dollar':('currency_usd',Decimal(100)),'dollars':('currency_usd',Decimal(100)),'cent':('currency_usd',Decimal(1)),'cents':('currency_usd',Decimal(1)),
}
_UNIT_PATTERN='|'.join(sorted(map(re.escape,UNITS),key=len,reverse=True))
QTY=re.compile(rf"(?i)(?<![\w.])([+−-]?\d+(?:\.\d+)?)\s*({_UNIT_PATTERN})(?![\w])")
EQ=re.compile(r"(?<![<>=])=(?!=)")
PROSE_EQ=re.compile(r"(?i)\b(?:gives|is|equals)\s+([+−-]?\d+(?:\.\d+)?)\s*$")

def _normalise(s): return s.replace('−','-').replace('–','-').replace('—','-').replace('＊','*').replace('／','/').replace('×','*').replace('·','*').replace('÷','/')
def _serial(v): return format(v.normalize(),'f') if v is not None else None

def _result(step_id, checker, status, text, start=None, end=None, expression=None, observed=None, calculated=None, code=None, explanation=None, details=None):
    return {"step_id":step_id,"checker_type":checker,"status":status,"candidate_text":text,"start_offset":start,"end_offset":end,
      "expression":expression,"observed_value":observed,"calculated_value":calculated,"finding_code":code,"explanation":explanation,"details":details or {}}

def _evaluate_arithmetic(expr, asserted):
    try:
        value=ArithmeticParser(_normalise(expr)).parse(); actual=Decimal(_normalise(asserted))
        delta=abs(value-actual); tolerance=max(Decimal('0.000001'),abs(value)*Decimal('0.0000001'))
        ok=delta<=tolerance
        return ('clear' if ok else 'flagged',_serial(value),None if ok else 'ARITHMETIC_MISMATCH',
          'Asserted result matches the evaluated expression.' if ok else f'Expression evaluates to {_serial(value)}, not the asserted {_serial(actual)}.')
    except (ParseFailure, InvalidOperation, ArithmeticError) as exc:
        return ('inconclusive',None,'ARITHMETIC_UNSUPPORTED',str(exc))

def _unit_candidate(text, step_id, start, end):
    raw=text[start:end]
    matches=list(QTY.finditer(raw))
    if len(matches)<2: return None
    left,right=matches[0],matches[1]
    between=raw[left.end():right.start()]
    if not re.search(r"(?i)(?:=|\bis\b|\bequals\b)",between): return None
    u1=left.group(2).lower(); u2=right.group(2).lower(); d1,f1=UNITS[u1]; d2,f2=UNITS[u2]
    if d1!=d2:
        return _result(step_id,'unit','flagged',raw,start,end,observed=f"{left.group(1)} {u1} = {right.group(1)} {u2}",code='UNIT_DIMENSION_MISMATCH',explanation='The equality compares quantities with incompatible dimensions.',details={'left_dimension':d1,'right_dimension':d2})
    a=Decimal(_normalise(left.group(1)))*f1; b=Decimal(_normalise(right.group(1)))*f2
    ok=abs(a-b)<=max(Decimal('0.000001'),abs(a)*Decimal('0.0000001'))
    return _result(step_id,'unit','clear' if ok else 'flagged',raw,start,end,observed=f"{left.group(1)} {u1} = {right.group(1)} {u2}",calculated=_serial(a),code=None if ok else 'UNIT_CONVERSION_MISMATCH',explanation='Equivalent quantities.' if ok else 'The two quantities are not equivalent after unit conversion.',details={'dimension':d1,'canonical_left':_serial(a),'canonical_right':_serial(b)})

def check_step(step: TraceStep):
    content=step.content or ''; results=[]
    if len(content)>MAX_STEP_CHARS:
        return [_result(step.id,'arithmetic','inconclusive',content[:200],code='STEP_TOO_LONG',explanation='Step exceeds checker length limit.'),_result(step.id,'unit','inconclusive',content[:200],code='STEP_TOO_LONG',explanation='Step exceeds checker length limit.')]
    unit_matches=list(QTY.finditer(content)); 
    markup = list(re.finditer(r"<<([^<>]{1,160})>>\s*([+−-]?\d+(?:\.\d+)?)",content))
    for m in EQ.finditer(content):
        if any(span.start() <= m.start() < span.end() for span in markup):
            continue
        left=content[:m.start()]; right=content[m.end():]
        left_units = [q for q in QTY.finditer(left) if not left[q.end():].strip()]
        right_units = [q for q in QTY.finditer(right) if not right[:q.start()].strip()]
        if left_units and right_units:
            lq=left_units[-1]; rq=right_units[0]
            unit_end=m.end()+rq.end()
            if (re.search(r"[+*/×÷−-]\s*$", left[:lq.start()])
                    or re.match(r"\s*[+*/×÷−-]", content[unit_end:])):
                results.append(_result(step.id, "unit", "inconclusive", content, 0, len(content),
                    code="UNIT_ASSERTION_AMBIGUOUS", explanation="Compound quantity requires human review."))
                continue
            uc=_unit_candidate(content,step.id,lq.start(),unit_end)
            if uc: results.append(uc)
            else: results.append(_result(step.id,'unit','inconclusive',content[lq.start():unit_end],lq.start(),unit_end,code='UNIT_ASSERTION_AMBIGUOUS',explanation='Unit-bearing equality could not be safely interpreted.'))
            continue
        # Unknown unit-like words on both sides of an explicit equality are inconclusive.
        unknown_left=re.findall(r"(?i)\b\d+(?:\.\d+)?\s+([a-zA-Z]+)\b",left)
        unknown_right=re.findall(r"(?i)\b\d+(?:\.\d+)?\s+([a-zA-Z]+)\b",right)
        count_nouns={"apple","apples","orange","oranges","people","person","students","student","books","book","cars","car","items","item","dogs","dog","cats","cat","and","or","then","therefore","so","result","equals","is"}
        unknown=[w for w in unknown_left+unknown_right if w.lower() not in UNITS and w.lower() not in count_nouns]
        if unknown:
            start=max(0,m.start()-120); end=min(len(content),m.end()+120)
            results.append(_result(step.id,'unit','inconclusive',content[start:end],start,end,code='UNKNOWN_UNIT',explanation='An unrecognised unit token prevents safe conversion checking.',details={'tokens':unknown}))
            continue
        # Candidate must be a bounded arithmetic expression immediately before = and one numeric result after.
        lhs=re.search(r"((?:[+−-]\s*)?[0-9(][0-9\s().+*/^×·÷−-]{0,159})\s*$",left)
        rhs=re.match(r"\s*([+−-]?\d+(?:\.\d+)?)",right)
        if not lhs or not rhs: continue
        expression=lhs.group(1).strip()
        prefix=left[:lhs.start(1)].rstrip()
        start=lhs.start(1); end=m.end()+rhs.end(1)
        candidate=content[start:end]
        if QTY.search(candidate):
            uc=_unit_candidate(content,step.id,start,end)
            if uc: results.append(uc); 
            else: results.append(_result(step.id,'unit','inconclusive',candidate,start,end,code='UNIT_ASSERTION_AMBIGUOUS',explanation='Unit-bearing equality could not be safely interpreted.'))
            continue
        # Unknown unit-like words must not be stripped and reinterpreted as plain arithmetic.
        words=re.findall(r"(?i)\b\d+(?:\.\d+)?\s+([a-zA-Z]+)\b",candidate)
        count_nouns={"apple","apples","orange","oranges","people","person","students","student","books","book","cars","car","items","item","dogs","dog","cats","cat","and","or","then","therefore","so","result","equals","is"}
        unknown=[w for w in words if w.lower() not in UNITS and w.lower() not in count_nouns]
        if unknown:
            results.append(_result(step.id,'unit','inconclusive',candidate,start,end,code='UNKNOWN_UNIT',explanation='An unrecognised unit token prevents safe conversion checking.',details={'tokens':unknown}))
            continue
        if not re.search(r"[+*/^×·÷()−-]",expression):
            continue
        # Never score a numeric fragment of a function or a compound right side.
        if (re.match(r"\s*[+*/^×·÷−-]", right[rhs.end():])
                or (lhs.start(1) and left[lhs.start(1)-1].isalpha() and expression.startswith("("))
                or (prefix and prefix[-1] in "+-*/^×·÷(")):
            results.append(_result(step.id, "arithmetic", "inconclusive", content, 0, len(content),
                code="ARITHMETIC_UNSUPPORTED", explanation="Only a complete expression and a numeric result are supported."))
            continue
        status,calc,code,why=_evaluate_arithmetic(expression,rhs.group(1))
        results.append(_result(step.id,'arithmetic',status,candidate,start,end,expression=expression,observed=rhs.group(1),calculated=calc,code=code,explanation=why))
    # GSM8K calculator markup: <<expr=result>>result
    for m in markup:
        inner=m.group(1); eq=EQ.search(inner)
        if not eq: continue
        expr=inner[:eq.start()].strip(); asserted=inner[eq.end():].strip()
        if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?",asserted): continue
        if QTY.search(m.group(0)):
            uc=_unit_candidate(content,step.id,m.start(),m.end())
            if uc: results.append(uc)
            continue
        status,calc,code,why=_evaluate_arithmetic(expr,asserted)
        results.append(_result(step.id,'arithmetic',status,m.group(0),m.start(),m.end(),expression=expr,observed=asserted,calculated=calc,code=code,explanation=why))
    # Bounded prose forms: expression gives/is/equals result. Only arithmetic-looking left segment.
    if not EQ.search(content):
        m=PROSE_EQ.search(content)
        if m:
            left=content[:m.start()].rstrip(' .,:;'); expr_match=re.search(r"((?:[+−-]\s*)?[0-9(][0-9\s().+*/^×·÷−-]{0,159})$",left)
            if expr_match:
                expr=expr_match.group(1).strip(); start=expr_match.start(1); end=m.end(1); candidate=content[start:end]
                if not QTY.search(candidate):
                    status,calc,code,why=_evaluate_arithmetic(expr,m.group(1))
                    results.append(_result(step.id,'arithmetic',status,candidate,start,end,expression=expr,observed=m.group(1),calculated=calc,code=code,explanation=why))
    # Explicit prose unit equivalence: “2 hours is 120 minutes”.
    if not any(x['checker_type']=='unit' for x in results):
        for assertion in re.finditer(r"(?i)\b(?:is|equals)\b",content):
            left=list(QTY.finditer(content[:assertion.start()])); right=list(QTY.finditer(content[assertion.end():]))
            if left and right:
                lq=left[-1]; rq=right[0]; start=lq.start(); end=assertion.end()+rq.end()
                uc=_unit_candidate(content,step.id,start,end)
                if uc: results.append(uc)
                else: results.append(_result(step.id,'unit','inconclusive',content[start:end],start,end,code='UNIT_ASSERTION_AMBIGUOUS',explanation='Unit-bearing prose assertion could not be safely interpreted.'))
                break
    # If no unit comparison was found but quantities and an equality are present, be conservative.
    if not any(x['checker_type']=='unit' for x in results) and len(unit_matches)>=2 and re.search(r"(?i)=|\bis\b|\bequals\b",content):
        results.append(_result(step.id,'unit','inconclusive',content[:240],code='UNIT_PARSE_AMBIGUOUS',explanation='A unit-bearing assertion was found but its comparison boundary was ambiguous.'))
    if not any(x['checker_type']=='arithmetic' for x in results):
        results.append(_result(step.id,'arithmetic','no_candidate',None,code='NO_ARITHMETIC_CANDIDATE',explanation='No supported arithmetic expression/result candidate was found.'))
    if not any(x['checker_type']=='unit' for x in results):
        results.append(_result(step.id,'unit','no_candidate',None,code='NO_UNIT_CANDIDATE',explanation='No supported unit conversion candidate was found.'))
    return results

def aggregate_status(results):
    statuses=[x['status'] for x in results]
    if 'flagged' in statuses:return 'flagged'
    if 'inconclusive' in statuses:return 'inconclusive'
    if 'clear' in statuses:return 'clear'
    return 'no_candidate'

def run_checker(db: Session, revision_id: str):
    revision=db.scalar(select(TraceRevision).where(TraceRevision.id==revision_id))
    if not revision: raise LookupError('Trace revision not found.')
    steps=db.scalars(select(TraceStep).where(TraceStep.trace_revision_id==revision_id).order_by(TraceStep.step_number)).all()
    run=CheckerRun(id=uid(),trace_revision_id=revision_id,checker_version=CHECKER_VERSION,config_version=CONFIG_VERSION,status='completed',created_at=utcnow(),summary_json='{}')
    db.add(run); db.flush(); results=[]; step_summaries=[]
    for step in steps:
        step_results=check_step(step); results.extend(step_results)
        arithmetic=[x for x in step_results if x['checker_type']=='arithmetic']
        units=[x for x in step_results if x['checker_type']=='unit']
        step_summaries.append({"step_id":step.id,"arithmetic_status":aggregate_status(arithmetic),
            "unit_status":aggregate_status(units),"aggregate_status":aggregate_status(step_results)})
    for item in results:
        db.add(CheckerResult(id=uid(),checker_run_id=run.id,trace_revision_id=revision_id,step_id=item['step_id'],checker_type=item['checker_type'],status=item['status'],candidate_text=item['candidate_text'],start_offset=item['start_offset'],end_offset=item['end_offset'],expression=item['expression'],observed_value=item['observed_value'],calculated_value=item['calculated_value'],finding_code=item['finding_code'],explanation=item['explanation'],details_json=json.dumps(item['details'],sort_keys=True),created_at=utcnow()))
    summary={}
    for typ in ('arithmetic','unit'):
        subset=[r for r in results if r['checker_type']==typ]
        summary[typ]={s:sum(1 for r in subset if r['status']==s) for s in ('flagged','clear','no_candidate','inconclusive')}
    summary['steps']=step_summaries
    run.summary_json=json.dumps(summary,sort_keys=True); db.commit(); db.refresh(run)
    return run,results

def latest_results(db: Session, revision_id: str):
    run=db.scalar(select(CheckerRun).where(CheckerRun.trace_revision_id==revision_id,CheckerRun.status=='completed').order_by(CheckerRun.created_at.desc(),CheckerRun.id.desc()))
    if not run:return None,[]
    rows=db.scalars(select(CheckerResult).where(CheckerResult.checker_run_id==run.id).order_by(CheckerResult.step_id,CheckerResult.checker_type,CheckerResult.id)).all()
    return run,[{"id":r.id,"step_id":r.step_id,"checker_type":r.checker_type,"status":r.status,"candidate_text":r.candidate_text,"start_offset":r.start_offset,"end_offset":r.end_offset,"expression":r.expression,"observed_value":r.observed_value,"calculated_value":r.calculated_value,"finding_code":r.finding_code,"explanation":r.explanation,"details":json.loads(r.details_json)} for r in rows]
