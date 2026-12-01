"use strict";
const form = $('form');
const result = $('result');

async function load() {
  const { contacts } = await api('/api/contacts');
  const el = $('table');
  if (!contacts.length) { el.innerHTML = '<div class="empty">No contacts yet.</div>'; return; }
  el.innerHTML = `<table><thead><tr><th>Name</th><th>Company</th><th>Relationship</th><th></th></tr></thead><tbody>${
    contacts.map((c) => `<tr>
      <td>${esc(c.name)}<div class="muted">${esc(c.email)}</div></td>
      <td>${c.company_id ? esc(c.company_name)
        : `${esc(c.company_guess)}<span class="badge warn">not tracked</span>`}</td>
      <td class="muted">${esc(c.relationship)}</td>
      <td><button data-id="${Number(c.id)}" data-name="${esc(c.name)}">Delete</button></td>
    </tr>`).join('')}</tbody></table>`;
  el.querySelectorAll('button[data-id]').forEach((button) => {
    button.addEventListener('click', async () => {
      if (!window.confirm(`Delete ${button.dataset.name}?`)) return;
      try {
        await api(`/api/contacts/${button.dataset.id}`, { method: 'DELETE' });
        await load();
      } catch (error) { message(result, 'bad', error.message); }
    });
  });
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  try {
    const saved = await api('/api/contacts', { method: 'POST', body: Object.fromEntries(new FormData(form)) });
    if (saved.status === 'resolved') {
      message(result, 'good', `Saved ${saved.name} at ${saved.company.name}.`);
    } else {
      message(result, 'warn', `Saved ${saved.name}. Their company isn't tracked yet; it will be linked if you add it.`);
    }
    form.reset();
    await load();
  } catch (error) { message(result, 'bad', error.message); }
});

$('linkedin').addEventListener('change', async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    const summary = await api('/api/contacts/linkedin', { method: 'POST', body: { csv: await file.text() } });
    message(result, 'good', `Read ${summary.rows_parsed} rows and saved ${summary.kept} contacts.`);
    await load();
  } catch (error) { message(result, 'bad', error.message); }
  event.target.value = '';
});

load().catch((error) => message(result, 'bad', error.message));
