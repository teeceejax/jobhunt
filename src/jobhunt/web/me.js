"use strict";
const LABELS = { saved: 'saved', applied: 'applied', intro_requested: 'intro requested',
  intro_sent: 'intro sent', replied: 'replied', interviewing: 'interviewing', offer: 'offer',
  rejected: 'rejected', withdrawn: 'withdrawn' };
let toastTimer;

function toast(text, ms = 5000) {
  clearTimeout(toastTimer);
  $('toast').textContent = text;
  toastTimer = setTimeout(() => { $('toast').textContent = ''; }, ms);
}

function stageSelect(attribute, current) {
  const options = Object.entries(LABELS).map(([value, label]) =>
    `<option value="${value}" ${value === current ? 'selected' : ''}>${label}</option>`);
  const blank = current ? '' : '<option value="">not tracked</option>';
  return `<select aria-label="Stage" ${attribute}>${blank}${options.join('')}</select>`;
}

async function loadMatches() {
  const { profile } = await api('/api/profile');
  const el = $('matches');
  if (!profile) {
    el.innerHTML = '<div class="empty"><a href="/profile">Set up your profile</a> to see matches.</div>';
    return;
  }
  const { matches } = await api('/api/matches?limit=60');
  $('matchCount').textContent = `(${matches.length})`;
  if (!matches.length) {
    el.innerHTML = '<div class="empty">No matches yet. Run a sync from the Jobs page, or broaden your target titles and focus companies.</div>';
    return;
  }
  el.innerHTML = `<table><thead><tr><th>Role</th><th>Company</th><th>Fit</th><th>Stage</th><th></th></tr></thead><tbody>${
    matches.map((m) => `<tr>
      <td><span class="title">${esc(m.title)}</span><div class="muted">${esc(m.is_remote ? 'Remote' : m.location)}</div></td>
      <td>${esc(m.company)}${m.has_connector ? '<span class="badge good">you know someone</span>' : ''}</td>
      <td class="score">${Math.round(m.score * 100)}%</td>
      <td>${stageSelect(`data-job="${esc(m.job_uid)}"`, m.application && m.application.stage)}</td>
      <td class="nowrap"><a class="apply" href="${safeUrl(m.apply_url)}" target="_blank" rel="noopener noreferrer">Apply ↗</a>
        ${m.has_connector ? `<button data-intro="${esc(m.job_uid)}">Draft intro</button>` : ''}</td>
    </tr>`).join('')}</tbody></table>`;

  el.querySelectorAll('select[data-job]').forEach((select) => {
    select.addEventListener('change', async () => {
      if (!select.value) return;
      try {
        await api('/api/applications', { method: 'POST', body: { job_uid: select.dataset.job, stage: select.value } });
        toast(`Marked ${LABELS[select.value]}.`);
        await loadTracker();
      } catch (error) { toast(error.message); }
    });
  });
  el.querySelectorAll('button[data-intro]').forEach((button) => {
    button.addEventListener('click', async () => {
      try {
        const intro = await api(`/api/intro?job_uid=${encodeURIComponent(button.dataset.intro)}`);
        if (!intro.available) { toast(intro.reason); return; }
        try {
          await navigator.clipboard.writeText(intro.draft);
          toast(`Draft to ${intro.contact.name} copied. Edit it before you send it.`);
        } catch {
          toast(intro.draft, 30000);
        }
      } catch (error) { toast(error.message); }
    });
  });
}

async function loadTracker() {
  const { applications } = await api('/api/applications');
  const el = $('tracker');
  if (!applications.length) { el.innerHTML = '<div class="empty">Nothing tracked yet.</div>'; return; }
  el.innerHTML = `<table><thead><tr><th>Role</th><th>Company</th><th>Stage</th><th>Updated</th></tr></thead><tbody>${
    applications.map((a) => `<tr>
      <td><a href="${safeUrl(a.apply_url)}" target="_blank" rel="noopener noreferrer">${esc(a.title)}</a>
        ${a.job_status === 'closed' ? '<span class="badge bad">closed</span>' : ''}</td>
      <td>${esc(a.company)}</td>
      <td>${stageSelect(`data-app="${Number(a.id)}"`, a.stage)}</td>
      <td class="muted">${new Date(a.updated_at).toLocaleString()}</td>
    </tr>`).join('')}</tbody></table>`;
  el.querySelectorAll('select[data-app]').forEach((select) => {
    select.addEventListener('change', async () => {
      try {
        await api(`/api/applications/${select.dataset.app}`, { method: 'PATCH', body: { stage: select.value } });
        await Promise.all([loadMatches(), loadTracker()]);
      } catch (error) { toast(error.message); }
    });
  });
}

Promise.all([loadMatches(), loadTracker()]).catch((error) => toast(error.message));
