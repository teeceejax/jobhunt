"use strict";
const state = { q:'', company:'', remote:'', minSalary:'', status:'open', sort:'newest', offset:0, limit:50, total:0 };

async function loadStats() {
  const r = await fetch('/api/stats'); const s = await r.json();
  document.getElementById('stats').innerHTML =
    `<b>${esc(s.jobs.open)}</b> open roles · <b>${esc(s.jobs.total)}</b> seen · ` +
    `<b>${esc(s.companies)}</b> companies`;
  $('welcome').innerHTML = !s.has_profile
    ? 'Welcome! Start by <a href="/profile">setting up your profile</a>, then press “Sync now” to fetch open roles.'
    : s.jobs.total ? '' : 'Press “Sync now” to fetch open roles.';
}

async function loadCompanies() {
  const r = await fetch('/api/companies'); const d = await r.json();
  const sel = document.getElementById('company');
  d.companies.forEach(c => {
    const o = document.createElement('option'); o.value = c.slug; o.textContent = c.name;
    sel.appendChild(o);
  });
}

function ageLabel(iso) {
  if (!iso) return '—';
  const ms = Date.now() - new Date(iso).getTime();
  const m = Math.floor(ms / 60000);
  if (m < 1) return 'just now';
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

function salaryLabel(j) {
  if (j.salary_min && j.salary_max) return `${esc(j.currency||'USD')} ${fmt(j.salary_min)}–${fmt(j.salary_max)}`;
  if (j.salary_min) return `${esc(j.currency||'USD')} ${fmt(j.salary_min)}+`;
  return '<span class="muted">undisclosed</span>';
}
function fmt(n) { return n.toLocaleString(); }

async function loadJobs() {
  const p = new URLSearchParams({
    q: state.q, company: state.company, remote: state.remote, min_salary: state.minSalary,
    status: state.status, sort: state.sort,
    limit: state.limit, offset: state.offset,
  });
  ['q','company','remote','min_salary','status','sort'].forEach(k => { if(!p.get(k)) p.delete(k); });
  const r = await fetch('/api/jobs?' + p.toString());
  const d = await r.json();
  state.total = d.total;
  const rows = document.getElementById('rows');
  rows.innerHTML = '';
  if (!d.jobs.length) {
    rows.innerHTML = '<tr><td colspan="6" class="muted">No roles match.</td></tr>';
  }
  d.jobs.forEach(j => {
    const tr = document.createElement('tr');
    const fresh = ageLabel(j.first_seen_at).includes('just now') || ageLabel(j.first_seen_at).includes('m ago');
    const badges = [];
    if (j.status === 'closed') badges.push('<span class="badge bad">closed</span>');
    if (j.repost_count > 0) badges.push(`<span class="badge warn">repost ×${j.repost_count}</span>`);
    else if (fresh) badges.push('<span class="badge good">fresh</span>');
    const loc = j.is_remote ? `Remote` : `<span class="muted">${esc(j.location)}</span>`;
    tr.innerHTML = `
      <td class="title">${esc(j.title)}${badges.join('')}
        <div class="muted">${(j.tags||[]).slice(0,6).map(esc).join(' · ')}</div></td>
      <td>${esc(j.company)}<div class="muted">${esc(j.ats_provider)}</div></td>
      <td>${loc}</td>
      <td class="nowrap">${salaryLabel(j)}</td>
      <td class="muted">${ageLabel(j.first_seen_at)}</td>
      <td><a class="apply" href="${safeUrl(j.apply_url)}" target="_blank" rel="noopener noreferrer">Apply ↗</a></td>`;
    rows.appendChild(tr);
  });
  document.getElementById('pageInfo').textContent =
    `${state.offset + 1}–${state.offset + d.jobs.length} of ${d.total}`;
  document.getElementById('prev').disabled = state.offset === 0;
  document.getElementById('next').disabled = state.offset + d.jobs.length >= d.total;
  document.getElementById('note').textContent = `Updated ${new Date().toLocaleTimeString()}`;
}

function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

document.getElementById('q').addEventListener('input', debounce(e => { state.q = e.target.value; state.offset = 0; loadJobs(); }, 250));
document.getElementById('company').addEventListener('change', e => { state.company = e.target.value; state.offset = 0; loadJobs(); });
document.getElementById('remote').addEventListener('change', e => { state.remote = e.target.value; state.offset = 0; loadJobs(); });
document.getElementById('minSalary').addEventListener('input', debounce(e => { state.minSalary = e.target.value; state.offset = 0; loadJobs(); }, 400));
document.getElementById('status').addEventListener('change', e => { state.status = e.target.value; state.offset = 0; loadJobs(); });
document.getElementById('sort').addEventListener('change', e => { state.sort = e.target.value; state.offset = 0; loadJobs(); });
document.getElementById('prev').addEventListener('click', () => { state.offset = Math.max(0, state.offset - state.limit); loadJobs(); });
document.getElementById('next').addEventListener('click', () => { state.offset += state.limit; loadJobs(); });

// --- Sync button: grayed out for the whole run, not just the POST ---
const syncBtn = document.getElementById('syncBtn');
let syncTimer = null;
let wasRunning = false;
let syncErr = 0;

function renderSync(running) {
  syncBtn.disabled = running;
  syncBtn.textContent = running ? 'Syncing…' : 'Sync now';
}

async function pollSync() {
  clearTimeout(syncTimer);
  syncTimer = null;
  try {
    const r = await fetch('/api/sync/status');
    const s = await r.json();
    syncErr = 0;
    const was = wasRunning;
    wasRunning = s.running;
    renderSync(s.running);
    if (s.running) {
      syncTimer = setTimeout(pollSync, 3000);
    } else if (was) {              // finished → refresh the board
      document.getElementById('note').textContent = 'Sync complete.';
      loadJobs(); loadStats();
    }
  } catch (e) {
    // The server can be briefly busy while a sync chews through boards. Keep the
    // button disabled and retry (~2 min) instead of assuming the run is over.
    if (wasRunning && syncErr < 40) {
      syncErr++;
      syncTimer = setTimeout(pollSync, 3000);
    } else {
      renderSync(false);
    }
  }
}

syncBtn.addEventListener('click', async () => {
  renderSync(true);                // optimistic gray-out while the POST lands
  document.getElementById('note').textContent = 'Starting sync…';
  try {
    const r = await fetch('/api/sync', { method: 'POST' });
    const j = await r.json();
    if (j.started) {
      wasRunning = true;
      document.getElementById('note').textContent = 'Sync started — pulling fresh roles…';
      pollSync();
    } else {
      // Already running elsewhere; reflect the truth.
      pollSync();
    }
  } catch (e) {
    document.getElementById('note').textContent = 'Sync failed: ' + e;
    renderSync(false);
  }
});

loadStats(); loadCompanies(); loadJobs();
pollSync();                        // reflect an in-flight run on page load
setInterval(() => { loadJobs(); loadStats(); }, 30000);
