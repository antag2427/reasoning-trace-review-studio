(() => {
  const revisionId = document.querySelector('#revision-id');
  if (!revisionId) return;
  const $ = (selector) => document.querySelector(selector);
  const state = $('#save-state'), errorBox = $('#annotation-error');
  const outcomeInputs = [...document.querySelectorAll('input[name="outcome"]')];
  const categoryInputs = [...document.querySelectorAll('input[name="category"]')];
  const stepSelect = $('#selected-step'), noteInput = $('#review-note');
  const saveButton = $('#save-draft'), submitButton = $('#submit-annotation');
  const dialog = $('#submit-dialog');
  let dirty = false, saving = false, pendingDraftKey = null, pendingSubmitKey = null;

  const selected = (name) => document.querySelector(`input[name="${name}"]:checked`)?.value || null;
  const csrf = () => document.cookie.split('; ').find(x => x.startsWith('rtrs_csrf='))?.split('=').slice(1).join('=') || '';
  const setDirty = () => { dirty = true; submitButton.disabled = false; pendingDraftKey = null; pendingSubmitKey = null; state.textContent = 'Unsaved changes'; };
  const showError = (message) => { errorBox.hidden = false; errorBox.textContent = message; };
  const clearError = () => { errorBox.hidden = true; errorBox.textContent = ''; };
  const syncControls = () => {
    const outcome = selected('outcome');
    const enabled = outcome === 'wrong_step';
    stepSelect.disabled = !enabled;
    categoryInputs.forEach(x => x.disabled = !enabled);
    if (!enabled) { stepSelect.value = ''; categoryInputs.forEach(x => x.checked = false); }
    document.querySelectorAll('.annotation-step').forEach(el => { const active = enabled && el.dataset.stepId === stepSelect.value; el.classList.toggle('selected-step', active); el.setAttribute('aria-pressed', String(active)); });
  };
  const payload = () => ({outcome: selected('outcome'), first_wrong_step_id: selected('outcome') === 'wrong_step' ? (stepSelect.value || null) : null,
    error_category: selected('outcome') === 'wrong_step' ? selected('category') : null,
    review_note: noteInput.value || null,
    expected_version: $('#annotation-version').value ? Number($('#annotation-version').value) : null,
    idempotency_key: pendingDraftKey || (pendingDraftKey = crypto.randomUUID())});

  async function request(url, method, body) {
    const response = await fetch(url, {method, headers: {'Content-Type':'application/json','X-CSRF-Token':csrf()}, body: JSON.stringify(body)});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || data.error?.message || `Request failed (${response.status}).`);
    return data;
  }
  async function saveDraft() {
    if (saving) return;
    saving = true; clearError(); saveButton.disabled = true; state.textContent = 'Saving…';
    try {
      const snapshot = payload();
      const data = await request(`/api/v1/revisions/${revisionId.value}/my-annotation`, 'PUT', snapshot);
      $('#annotation-version').value = data.annotation.version;
      $('#annotation-id').value = data.annotation.id;
      if (pendingDraftKey !== snapshot.idempotency_key) return;
      dirty = false; pendingDraftKey = null; state.textContent = `Draft saved · version ${data.annotation.version}`;
      return data;
    } catch (err) { state.textContent = 'Save failed'; showError(err.message); throw err; }
    finally { saving = false; saveButton.disabled = false; }
  }
  function summary() {
    const outcome = selected('outcome');
    if (outcome === 'wrong_step') {
      const option = stepSelect.selectedOptions[0];
      return `You are submitting Wrong Step: ${option?.textContent || 'no step selected'} · ${selected('category') || 'no category selected'}. This will record a definitive human label.`;
    }
    if (outcome === 'no_error') return 'You are marking the complete trace as containing no detected error. This will record a definitive human label.';
    return 'Unclear and Unannotatable are non-definitive dispositions and cannot be submitted. Save them as a draft instead.';
  }
  submitButton.addEventListener('click', async () => {
    clearError();
    if (dirty) { try { if (!await saveDraft()) return; } catch { return; } }
    $('#submit-summary').textContent = summary();
    dialog.showModal();
  });
  $('#cancel-submit').addEventListener('click', () => dialog.close());
  $('#confirm-submit').addEventListener('click', async () => {
    const confirm = $('#confirm-submit');
    if (confirm.disabled) return;
    const version = Number($('#annotation-version').value);
    if (!version) { dialog.close(); showError('Save a draft before submitting.'); return; }
    confirm.disabled = true;
    $('#cancel-submit').disabled = true;
    try {
      const data = await request(`/api/v1/revisions/${revisionId.value}/my-annotation/submit`, 'POST', {expected_version:version,idempotency_key:pendingSubmitKey || (pendingSubmitKey = crypto.randomUUID())});
      $('#annotation-version').value = data.annotation.version;
      pendingSubmitKey = null; state.textContent = 'Submitted · human label recorded';
      dialog.close(); clearError();
      submitButton.disabled = true; saveButton.disabled = false;
    } catch (err) { dialog.close(); showError(err.message); }
    finally { confirm.disabled = false; $('#cancel-submit').disabled = false; }
  });
  dialog.addEventListener('cancel', e => { if ($('#confirm-submit').disabled) e.preventDefault(); });
  const reflectState = () => {
    state.dataset.mode = /failed/i.test(state.textContent) ? 'error' : /unsaved|saving|not saved/i.test(state.textContent) ? 'pending' : 'saved';
  };
  new MutationObserver(reflectState).observe(state, {childList:true});
  reflectState();
  saveButton.addEventListener('click', () => saveDraft().catch(() => {}));
  outcomeInputs.forEach(x => x.addEventListener('change', () => { syncControls(); setDirty(); }));
  categoryInputs.forEach(x => x.addEventListener('change', setDirty));
  stepSelect.addEventListener('change', () => { syncControls(); setDirty(); });
  noteInput.addEventListener('input', setDirty);
  document.querySelectorAll('.annotation-step').forEach(el => {
    const choose = () => { document.querySelector('input[name="outcome"][value="wrong_step"]').checked = true; syncControls(); stepSelect.value = el.dataset.stepId; syncControls(); setDirty(); };
    el.addEventListener('click', choose);
    el.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(); } });
  });
  function focusStep(direction) {
    const steps = [...document.querySelectorAll('.annotation-step')];
    if (!steps.length) return;
    const index = steps.findIndex(x => x.dataset.stepId === stepSelect.value);
    const targetIndex = index < 0 ? 0 : index + direction;
    const next = steps[Math.max(0, Math.min(steps.length - 1, targetIndex))];
    document.querySelector('input[name="outcome"][value="wrong_step"]').checked = true; syncControls();
    stepSelect.value = next.dataset.stepId; syncControls(); next.scrollIntoView({block:'nearest'}); setDirty();
  }
  document.addEventListener('keydown', e => {
    if (dialog.open || navDialog.open) return;
    if (e.ctrlKey && e.key.toLowerCase() === 's') { e.preventDefault(); saveDraft().catch(() => {}); return; }
    if (e.ctrlKey && e.key === 'Enter') { e.preventDefault(); submitButton.click(); return; }
    if (e.target.closest('input, textarea, select, [contenteditable="true"]')) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); focusStep(e.key === 'ArrowDown' ? 1 : -1); return; }
    if (/^[1-4]$/.test(e.key)) { const category = ['arithmetic','unit','logic','misread'][Number(e.key)-1]; document.querySelector(`input[name="category"][value="${category}"]`).checked = true; document.querySelector('input[name="outcome"][value="wrong_step"]').checked = true; syncControls(); setDirty(); }
    if (e.key.toLowerCase() === 'n') { document.querySelector('input[name="outcome"][value="no_error"]').checked = true; syncControls(); setDirty(); }
    if (e.key === 'ArrowRight' && !dirty) { const next = $('#next-trace-link'); if (next) { e.preventDefault(); window.location.assign(next.href); } }
  });
  const referenceDetails = $('#reference-answer-details');
  referenceDetails?.addEventListener('toggle', async () => {
    if (!referenceDetails.open || referenceDetails.dataset.loaded === 'true') return;
    const content = $('#reference-answer-content');
    content.hidden = false; content.textContent = 'Loading reference answer…';
    try {
      const response = await fetch(`/api/v1/revisions/${revisionId.value}/reference-answer`);
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || 'Could not load reference answer.');
      content.textContent = data.reference_answer || 'No reference answer was supplied for this problem.';
      referenceDetails.dataset.loaded = 'true';
    } catch (err) { content.textContent = err.message; }
  });
  const navDialog = document.createElement('dialog');
  navDialog.id = 'unsaved-dialog';
  const dialogTitle = document.createElement('h2'); dialogTitle.textContent = 'Unsaved annotation changes';
  const dialogMessage = document.createElement('p'); dialogMessage.textContent = 'Your changes have not been saved.';
  const dialogActions = document.createElement('div'); dialogActions.className = 'annotation-actions';
  const stayButton = document.createElement('button'); stayButton.type = 'button'; stayButton.className = 'secondary-button'; stayButton.id = 'nav-stay'; stayButton.textContent = 'Stay here';
  const discardButton = document.createElement('button'); discardButton.type = 'button'; discardButton.className = 'secondary-button'; discardButton.id = 'nav-discard'; discardButton.textContent = 'Discard and leave';
  const dialogSaveButton = document.createElement('button'); dialogSaveButton.type = 'button'; dialogSaveButton.className = 'primary'; dialogSaveButton.id = 'nav-save'; dialogSaveButton.textContent = 'Save and leave';
  dialogActions.append(stayButton, discardButton, dialogSaveButton);
  navDialog.append(dialogTitle, dialogMessage, dialogActions);
  document.body.append(navDialog);
  let pendingNavigation = null;
  document.addEventListener('click', e => {
    const link = e.target.closest('a[href]');
    if (navDialog.open || !link || !dirty || link.target === '_blank' || link.href.startsWith('javascript:')) return;
    const target = new URL(link.href, window.location.href);
    if (target.origin !== window.location.origin) return;
    e.preventDefault(); pendingNavigation = link.href; navDialog.showModal();
  });
  $('#nav-stay').addEventListener('click', () => { pendingNavigation = null; navDialog.close(); });
  $('#nav-discard').addEventListener('click', () => { dirty = false; const target = pendingNavigation; pendingNavigation = null; navDialog.close(); if (target) window.location.assign(target); });
  $('#nav-save').addEventListener('click', async () => { const target = pendingNavigation; try { if (!await saveDraft()) return; navDialog.close(); pendingNavigation = null; if (target) window.location.assign(target); } catch {} });
  window.addEventListener('beforeunload', e => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
  syncControls();
  if (selected('outcome') === 'wrong_step') syncControls();

})();
