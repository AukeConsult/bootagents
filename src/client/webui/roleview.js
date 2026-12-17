// A role's definition in a popup: the role name in a log line (`[web_researcher] ...`) or in the agent list is a link, and clicking it shows
// the skill the agent runs under: what it is for, how it is built, and the rules (the instructions) it is given. Read only: the Skills page
// is where roles are written. The text comes from GET /api/skills/<name>/template, the same for built-in and your own roles.
import {h} from './dom.js';
import {getSkillTemplate} from './api.js';

const SHOWN = [['description', 'What it is for'], ['use_when', 'Use when'], ['avoid_when', 'Avoid when'], ['kind', 'Kind'], ['runnable', 'Runs as'],
               ['asks_user', 'Asks the user'], ['input', 'Input'], ['output', 'Output'], ['returns', 'Returns'], ['tools', 'Tools'], ['mcp', 'MCP tools'], ['handler', 'Handler'],
               ['database', 'Database'], ['connection', 'Connection'], ['table', 'Table(s)'], ['sites', 'Sites'], ['search', 'Search'],
               ['worker', 'Worker role'], ['check', 'Check role'], ['max_rounds', 'Max rounds'], ['max_requests', 'Max requests'], ['endpoint', 'Endpoint'], ['auth_header', 'Token header'],
               ['auth', 'Authentication'], ['auth_name', 'Key name'], ['auth_user', 'User name'], ['operations', 'Operations'],
               ['store', 'Store'], ['files', 'Files'], ['max_bytes', 'Max bytes'],
               ['llm_model', 'Model'], ['llm_key', 'Model key'], ['max_result_tokens', 'Max result size (tokens)'],
               ['credentials', 'Credentials (names only)'], ['spawnable', 'May be a sub-agent']];

let dialog = null;

function ensureDialog() {
  if (dialog) return dialog;
  dialog = h('dialog', {class: 'roledlg', 'aria-label': 'role definition'});
  dialog.addEventListener('click', ev => { if (ev.target === dialog) dialog.close(); });      // a click on the backdrop closes it (Escape does too)
  document.body.append(dialog);
  return dialog;
}

// "web_researcher_2" is a copy of a role made while a run was going: show the role it is a copy of when there is no skill of that name.
async function find(name) {
  const first = await getSkillTemplate(name).catch(() => null);
  const base = name.replace(/_\d+$/, '');
  return first || (base !== name ? await getSkillTemplate(base).catch(() => null) : null);
}

export async function showRole(name) {
  const box = ensureDialog();
  const close = h('button', {type: 'button', onclick: () => box.close()}, 'Close');
  box.replaceChildren(h('h3', {}, name), h('small', {}, 'loading...'));
  if (!box.open) box.showModal();
  const sk = await find(name);
  if (!sk) { box.replaceChildren(h('h3', {}, name), h('p', {class: 'e'}, 'There is no skill with this name (it may be an agent that is not a role of the catalog).'), close); return; }
  const f = {...sk.fields};
  const calls = Object.entries(f).filter(([k]) => k.startsWith('operation.')).map(([k, v]) => `${k.slice(10)}: ${v}`);
  if (calls.length) f.operations = calls;
  const remote = Object.entries(f).filter(([k]) => k.startsWith('mcp.')).map(([k, v]) => `${k.slice(4)}: ${v}`);
  if (remote.length) f.mcp = remote;
  const rows = SHOWN.filter(([key]) => f[key] !== undefined && f[key] !== '' && f[key] !== null && !(Array.isArray(f[key]) && !f[key].length))
    .map(([key, label]) => h('tr', {}, h('th', {}, label), h('td', {}, Array.isArray(f[key]) ? f[key].join(key === 'mcp' || (key === 'operations' && calls.length) ? '\n' : ', ') : String(f[key]))));
  box.replaceChildren(
    h('h3', {}, f.name || name, f.kind && h('span', {class: 'tag'}, f.kind)),
    h('table', {class: 'roledef'}, ...rows),
    h('b', {}, 'Rules (the instructions the agent is given)'),
    h('pre', {class: 'rules'}, sk.instructions || '(none)'),
    h('div', {class: 'btns'}, close));
}

// The nodes of one log line: the role in its leading `[role]` is a link that opens the definition; the rest is text, never markup.
const LEAD = /^((?:ask: |you: )?\s*)\[([A-Za-z0-9_-]{1,60})\]/;
export function logLine(text) {
  const m = LEAD.exec(text);
  if (!m) return [text];
  return [m[1] + '[', h('a', {class: 'rolelink', href: '#', dataset: {role: m[2]}, title: `show the rules of ${m[2]}`}, m[2]), ']' + text.slice(m[0].length)];
}

// One clickable role name (for the agent list).
export const roleLink = (name, label = name) => h('a', {class: 'rolelink', href: '#', dataset: {role: name}, title: `show the rules of ${name}`}, label);

// A click anywhere inside `root` on a role link opens the popup.
export function wireRoleLinks(root) {
  root.addEventListener('click', ev => {
    const link = ev.target.closest && ev.target.closest('a.rolelink');
    if (!link) return;
    ev.preventDefault();
    showRole(link.dataset.role);
  });
}
