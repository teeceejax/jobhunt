"use strict";
const form = $('form');
const LISTS = ['target_titles', 'skills'];
const TEXT = ['name', 'email', 'headline', 'proof_url', 'proof_summary'];
const NUMBER = 'years_experience';

function fill(values) {
  [...TEXT, ...LISTS, NUMBER].forEach((key) => {
    const value = values[key];
    if (value !== null && value !== undefined && value !== '' && value.length !== 0) {
      form.elements[key].value = Array.isArray(value) ? value.join(', ') : value;
    }
  });
}

async function load() {
  const { profile } = await api('/api/profile');
  if (profile) fill(profile);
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
  const years = form.elements[NUMBER].value;
  body[NUMBER] = years === '' ? null : Number(years);
  try {
    await api('/api/profile', { method: 'PUT', body });
    message($('result'), 'good', 'Saved. See your ranked roles under “My matches”.');
  } catch (error) {
    message($('result'), 'bad', error.message);
  }
});

load().catch((error) => message($('result'), 'bad', error.message));
