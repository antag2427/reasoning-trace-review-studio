for (const output of document.querySelectorAll('#generation-result,#problem-result,#trace-result,#dataset-result')) {
  const box = document.createElement('section');
  box.className = 'job-report';
  box.hidden = true;
  const message = document.createElement('div');
  message.setAttribute('role','status');
  const details = document.createElement('div');
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'secondary-button';
  toggle.setAttribute('aria-controls',output.id);
  toggle.setAttribute('aria-expanded','false');
  toggle.addEventListener('click', () => {
    const expanded = toggle.getAttribute('aria-expanded') !== 'true';
    toggle.setAttribute('aria-expanded',String(expanded));
    output.classList.toggle('collapsed-response',!expanded);
    toggle.textContent = expanded ? 'Hide technical details' : 'Technical details';
  });
  output.classList.add('collapsed-response');
  toggle.textContent = 'Technical details';
  output.before(box);
  box.append(message, details);
  details.append(toggle,output);
  function render() {
    if (output.hidden) return;
    box.hidden = false;
    details.hidden = true;
    const raw = output.textContent;
    let data;
    try { data = JSON.parse(raw); }
    catch { message.textContent = raw; return; }
    details.hidden = false;
    const title = document.createElement('strong');
    title.textContent = data.status || 'Result';
    message.replaceChildren(title);
    function line(text) {
      const p = document.createElement('p');
      p.textContent = text;
      message.append(p);
    }
    if (data.requested > 0 && data.succeeded != null) {
      const done = data.succeeded + data.failed + data.skipped;
      const meter = document.createElement('progress');
      meter.max = data.requested;
      meter.value = done;
      meter.setAttribute('aria-label','Generation progress');
      message.append(meter);
      line(done + ' of ' + data.requested + ' processed · ' + data.succeeded + ' generated · ' + data.failed + ' failed · ' + data.skipped + ' skipped · ' + Math.max(0,data.requested-done) + ' remaining');
      const issue = data.items?.find(item => item.error);
      if (issue) line(issue.error);
    } else {
      const counts = ['accepted','rejected','duplicates','unresolved','conflicts','record_count'].filter(k => data[k] != null);
      if (counts.length) line(counts.map(k => data[k] + ' ' + k.replace('record_count','records')).join(' · '));
      else if (!data.status) line(typeof data.detail === 'string' ? data.detail : 'Check technical details for the response.');
      if (data.errors?.length) {
        for (const err of data.errors.slice(0,3)) line(typeof err === 'string' ? err : err.message || JSON.stringify(err));
      }
    }
  }
  new MutationObserver(render).observe(output,{childList:true});
  render();
}
