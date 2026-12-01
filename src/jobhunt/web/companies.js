"use strict";
const form = $('form');
const result = $('result');

async function load() {
  const { companies } = await api('/api/companies');
  const active = companies.filter((c) => c.active);
  const el = $('table');
  if (!active.length) { el.innerHTML = '<div class="empty">No companies tracked yet.</div>'; return; }
  el.innerHTML = `<table><thead><tr><th>Company</th><th>Job system</th><th>Open roles</th><th>Last check</th><th></th></tr></thead><tbody>${
    active.map((c) => `<tr>
      <td>${esc(c.name)}${c.focus ? '<span class="badge good">focus</span>' : ''}</td>
      <td class="muted">${esc(c.ats_provider)}</td>
      <td>${Number(c.open_jobs)}</td>
      <td class="muted">${c.last_error ? `<span class="badge bad">failed: ${esc(c.last_error.slice(0, 80))}</span>`
        : c.last_success_at ? new Date(c.last_success_at).toLocaleString() : 'not yet'}</td>
      <td><button data-id="${Number(c.id)}" data-name="${esc(c.name)}">Remove</button></td>
    </tr>`).join('')}</tbody></table>`;
  el.querySelectorAll('button[data-id]').forEach((button) => {
    button.addEventListener('click', async () => {
      if (!window.confirm(`Stop tracking ${button.dataset.name}?`)) return;
      try {
        await api(`/api/companies/${button.dataset.id}`, { method: 'DELETE' });
        await load();
      } catch (error) { message(result, 'bad', error.message); }
    });
  });
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const button = form.querySelector('button');
  button.disabled = true;
  message(result, 'warn', 'Looking for the job board…');
  try {
    const found = await api('/api/companies', { method: 'POST', body: Object.fromEntries(new FormData(form)) });
    message(result, 'good', `Added ${found.name} (${found.provider}). Press “Sync now” on the Jobs page to fetch its roles.`);
    form.reset();
    await load();
  } catch (error) { message(result, 'bad', error.message); }
  button.disabled = false;
});

load().catch((error) => message(result, 'bad', error.message));
