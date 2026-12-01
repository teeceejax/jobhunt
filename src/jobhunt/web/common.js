"use strict";
const $ = (id) => document.getElementById(id);

function esc(value) {
  const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  return String(value ?? '').replace(/[&<>"']/g, (c) => map[c]);
}

// Only ever link to web URLs; job feeds and imports are untrusted.
function safeUrl(value) {
  return /^https?:\/\//i.test(String(value ?? '')) ? esc(value) : '#';
}

async function api(path, options = {}) {
  if (options.body && !(options.body instanceof FormData)) {
    options.body = JSON.stringify(options.body);
    options.headers = { 'Content-Type': 'application/json' };
  }
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join('; ')
      : data.detail;
    throw new Error(detail || `request failed (${response.status})`);
  }
  return data;
}

function message(element, kind, text) {
  element.className = `msg ${kind}`;
  element.textContent = text;
}

const splitList = (text) => String(text || '').split(',').map((s) => s.trim()).filter(Boolean);
