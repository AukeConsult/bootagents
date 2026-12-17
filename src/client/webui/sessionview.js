// A session in a popup: its Markdown or its JSON, to read, copy or download. `name` is a saved session (from the Sessions page), or null for the
// current one. The text is shown as text (never as markup); the downloads are the same text saved as a file.
import {h} from './dom.js';
import {sessionFileUrl} from './api.js';

let dialog = null;

function ensureDialog() {
  if (dialog) return dialog;
  dialog = h('dialog', {class: 'roledlg sessiondlg', 'aria-label': 'session'});
  dialog.addEventListener('click', ev => { if (ev.target === dialog) dialog.close(); });      // a click on the backdrop closes it (Escape does too)
  document.body.append(dialog);
  return dialog;
}

function saveText(text, media, filename) {
  const url = URL.createObjectURL(new Blob([text], {type: `${media};charset=utf-8`}));
  const a = h('a', {href: url, download: filename});
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

const KINDS = [{key: 'md', label: 'Markdown', media: 'text/markdown'}, {key: 'json', label: 'JSON', media: 'application/json'}];

export async function showSession(name, label) {
  const box = ensureDialog();
  const title = h('h3', {}, 'Session ', h('b', {}, label || name || 'current'));
  const text = h('pre', {class: 'rules sessiontext'}, 'loading...');
  const note = h('small', {});
  const tabs = KINDS.map(k => h('button', {type: 'button', role: 'tab'}, k.label));
  let shown = '', kind = KINDS[0];
  const load = async k => {
    kind = k;
    tabs.forEach((t, i) => t.classList.toggle('on', KINDS[i] === k));
    note.textContent = ''; text.textContent = 'loading...';
    try {
      const r = await fetch(sessionFileUrl(name, k.key));
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `${r.status}`);
      shown = await r.text();
      text.textContent = shown;
    } catch (err) { shown = ''; text.textContent = ''; note.className = 'e'; note.textContent = String(err.message || err); }
  };
  tabs.forEach((t, i) => { t.onclick = () => load(KINDS[i]); });
  const download = h('button', {type: 'button'}, 'Download');
  download.onclick = () => { if (shown) saveText(shown, kind.media, `${label || name || 'session'}.${kind.key}`); };
  const copy = h('button', {type: 'button'}, 'Copy');
  copy.onclick = async () => { try { await navigator.clipboard.writeText(shown); note.className = ''; note.textContent = 'copied'; } catch { note.className = 'e'; note.textContent = 'the browser did not allow copying: select the text and copy it'; } };
  box.replaceChildren(title, h('div', {class: 'tabs', role: 'tablist'}, ...tabs), text,
    h('div', {class: 'btns'}, download, copy, h('button', {type: 'button', onclick: () => box.close()}, 'Close'), note));
  if (!box.open) box.showModal();
  await load(KINDS[0]);
}
