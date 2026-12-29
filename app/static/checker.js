(() => {
  const revision = document.querySelector('#revision-id');
  const button = document.querySelector('#run-checker');
  if (!revision || !button) return;
  const state = document.querySelector('#checker-state');
  const output = document.querySelector('#checker-findings');
  const csrf = () => document.cookie.split('; ').find(x => x.startsWith('rtrs_csrf='))?.split('=').slice(1).join('=') || '';
  const statusLabel = s => ({flagged:'Flagged',clear:'Clear',no_candidate:'No candidate',inconclusive:'Inconclusive'}[s] || s);
  function render(data) {
    output.replaceChildren();
    if (!data.results?.length) { const p=document.createElement('p');p.className='muted small';p.textContent='No checker results are available yet.';output.append(p);return; }
    const groups = new Map();
    data.results.forEach(r => { if (!groups.has(r.step_id)) groups.set(r.step_id,[]); groups.get(r.step_id).push(r); });
    groups.forEach((items, stepId) => {
      const step = document.querySelector(`.annotation-step[data-step-id="${CSS.escape(stepId)}"]`);
      const section=document.createElement('section');section.className='checker-step';
      const heading=document.createElement('h3');heading.textContent=`Step ${step?.querySelector('span')?.textContent || '?'} · ${items.some(x=>x.status==='flagged')?'Flagged':items.some(x=>x.status==='inconclusive')?'Inconclusive':'No warning'}`;section.append(heading);
      items.forEach(r => {
        const card=document.createElement('article');card.className=`checker-result checker-${r.status}`;
        const top=document.createElement('div');top.className='checker-result-heading';
        const type=document.createElement('strong');type.textContent=r.checker_type==='arithmetic'?'Arithmetic':'Units';
        const badge=document.createElement('span');badge.className='pill';badge.textContent=statusLabel(r.status);top.append(type,badge);card.append(top);
        if (r.candidate_text) {const code=document.createElement('code');code.textContent=r.candidate_text;card.append(code);}
        if (r.explanation) {const p=document.createElement('p');p.textContent=r.explanation;card.append(p);}
        if (r.calculated_value !== null && r.calculated_value !== undefined) {const p=document.createElement('p');p.className='muted small';p.textContent=`Calculated value: ${r.calculated_value}`;card.append(p);}
        if (r.finding_code) {const p=document.createElement('p');p.className='muted small';p.textContent=`Finding: ${r.finding_code}`;card.append(p);}
        const details=document.createElement('details');details.className='checker-technical-details';
        const summary=document.createElement('summary');summary.textContent='Technical details';details.append(summary);
        const detailText=document.createElement('pre');detailText.textContent=JSON.stringify({expression:r.expression,observed_value:r.observed_value,calculated_value:r.calculated_value,details:r.details},null,2);details.append(detailText);card.append(details);
        const actions=document.createElement('div');actions.className='checker-actions';
        const considered=document.createElement('button');considered.type='button';considered.className='secondary-button';considered.textContent='Mark considered';
        considered.addEventListener('click',()=>{considered.textContent='Considered';considered.disabled=true;card.dataset.considered='true';});
        const dismiss=document.createElement('button');dismiss.type='button';dismiss.className='secondary-button';dismiss.textContent='Dismiss from view';
        dismiss.addEventListener('click',()=>card.remove());
        actions.append(considered,dismiss);card.append(actions);
        section.append(card);
      });
      output.append(section);
    });
  }
  async function load() {
    const res=await fetch(`/api/v1/revisions/${revision.value}/checker-results`);const data=await res.json();
    if (!res.ok) throw new Error(data.detail || 'Could not load checker results.');
    if (data.run) {state.textContent=`Latest run · ${data.run.checker_version} · ${new Date(data.run.created_at).toLocaleString()}`;render(data);}
  }
  button.addEventListener('click', async () => {
    button.disabled=true;state.textContent='Checking steps…';
    try {
      const res=await fetch(`/api/v1/revisions/${revision.value}/checker-runs`,{method:'POST',headers:{'X-CSRF-Token':csrf()}});
      const data=await res.json();if(!res.ok)throw new Error(data.detail || 'Checker run failed.');
      state.textContent=`Run ${data.run.checker_version} saved · ${data.results.length} result records`;
      render(data);
    } catch(err) {state.textContent=`Checker failed: ${err.message}`;}
    finally {button.disabled=false;}
  });
  load().catch(err => {state.textContent=`Could not load previous results: ${err.message}`;});
})();
