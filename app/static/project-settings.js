(() => {
  const button = document.getElementById('save-candidate');
  const select = document.getElementById('candidate-reviewer');
  const result = document.getElementById('settings-result');
  button.addEventListener('click', async () => {
    button.disabled = true; result.textContent = 'Saving…';
    try {
      const response = await fetch('/api/v1/settings/project', {method:'PATCH',headers:{'Content-Type':'application/json','X-CSRF-Token':document.cookie.split('; ').find(x=>x.startsWith('rtrs_csrf='))?.split('=').slice(1).join('=') || ''},body:JSON.stringify({candidate_reviewer_user_id:select.value || null})});
      const payload = await response.json();
      if (!response.ok) throw new Error(payload.detail || 'Could not save designation.');
      result.textContent = payload.candidate_reviewer ? `Candidate reviewer: ${payload.candidate_reviewer.label}` : 'Candidate reviewer designation cleared.';
    } catch (error) { result.textContent = error.message; }
    finally { button.disabled = false; }
  });
})();
