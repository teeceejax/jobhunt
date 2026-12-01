"use strict";
const form = $('form');
const LISTS = ['target_titles', 'skills', 'focus_companies'];
const TEXT = ['name', 'email', 'headline', 'proof_url', 'proof_summary'];

function fill(values) {
  [...TEXT, ...LISTS].forEach((key) => {
    const value = values[key];
    if (value && value.length) {
      form.elements[key].value = Array.isArray(value) ? value.join(', ') : value;
    }
  });
}

async function load() {
  const [{ profile }, { companies }] = await Promise.all([api('/api/profile'), api('/api/companies')]);
  if (profile) fill(profile);
  const names = companies.filter((c) => c.active).map((c) => c.name);
  $('tracked').textContent = names.length ? `Tracked: ${names.join(', ')}` : 'No companies tracked yet.';
}

$('resume').addEventListener('change', async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  const body = new FormData();
  body.append('file', file);
  try {
    const parsed = await api('/api/resume/parse', { method: 'POST', body });
    fill({ ...parsed, proof_url: parsed.links.github || parsed.links.portfolio });
    message($('resumeMsg'), 'good', ['Imported. Review before saving.', ...parsed.warnings].join(' · '));
  } catch (error) {
    message($('resumeMsg'), 'bad', error.message);
  }
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const body = {};
  TEXT.forEach((key) => { body[key] = form.elements[key].value; });
  LISTS.forEach((key) => { body[key] = splitList(form.elements[key].value); });
  try {
    const saved = await api('/api/profile', { method: 'PUT', body });
    const unknown = saved.unknown_companies;
    message($('result'), unknown.length ? 'warn' : 'good', unknown.length
      ? `Saved, but these focus companies aren't tracked and were ignored: ${unknown.join(', ')}`
      : 'Saved. See your ranked roles under “My matches”.');
  } catch (error) {
    message($('result'), 'bad', error.message);
  }
});

load().catch((error) => message($('result'), 'bad', error.message));
