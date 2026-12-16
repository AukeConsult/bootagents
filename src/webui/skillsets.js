// The Skillsets page: the skillsets in works/skillsets (and the built-in default), and a form to create, edit, duplicate and
// delete them. Everything the form offers (roles, tools, credentials, limits) comes from the server, so only things that exist can
// be ticked; the server checks every save again, like a file edited by hand.
//
// Secrets: for every credential a role the skillset lets run uses, the form has a masked input for its value. A value is sent to
// the server when saved and is written to the skillset file; it is never sent back (the page only learns that one is set), the
// field is emptied after every save, and a blank field keeps what is stored. Where a credential's value would come from otherwise
// (secrets.env, the environment) is shown as yes/no only.
import {$, h} from './dom.js';
import {getSkillsets, getSkillsetOptions, getSkillset, saveSkillset, deleteSkillset, newSession, getSettings} from './api.js';

let options = null;          // what the form offers
let form = null;             // the form's parts, once built: {fields..., fill(sk), read()}
let loadedName = null;       // the skillset being edited, null for a new one

const csv = text => text.split(',').map(s => s.trim()).filter(Boolean);

// A list the skillset allows: a select (everything / only the ticked) over a grid of checkboxes. get() is null for "everything".
function allowList(label, items, describe, onchange = () => {}) {
  const mode = h('select', {}, h('option', {value: 'all'}, 'everything'), h('option', {value: 'some'}, 'only the ticked'));
  const boxes = items.map(i => {
    const box = h('input', {type: 'checkbox', value: i.value});
    return {box, el: h('label', {class: 'chk'}, box, describe(i))};
  });
  const grid = h('div', {class: 'chks'}, ...boxes.map(b => b.el));
  const sync = () => { for (const b of boxes) b.box.disabled = mode.value === 'all'; grid.classList.toggle('off', mode.value === 'all'); };
  mode.onchange = () => { sync(); onchange(); };
  for (const b of boxes) b.box.onchange = onchange;
  sync();
  return {
    el: h('div', {}, h('label', {class: 'row'}, h('span', {}, label), mode), grid),
    get: () => mode.value === 'all' ? null : boxes.filter(b => b.box.checked).map(b => b.box.value),
    set: v => { mode.value = v == null ? 'all' : 'some'; for (const b of boxes) b.box.checked = v != null && v.includes(b.box.value); sync(); },
    lock: on => { mode.disabled = on; for (const b of boxes) b.box.disabled = on || mode.value === 'all'; },
  };
}

function number(min, max, placeholder) {
  return h('input', {type: 'number', min, max, placeholder, step: 1});
}

const numberOrNull = el => el.value === '' ? null : Number(el.value);

function buildForm() {
  const o = options;
  const f = {};
  f.name = h('input', {type: 'text', size: 30, maxLength: 80});
  f.description = h('input', {type: 'text', maxLength: 400});
  const changed = () => f.refreshSecrets && f.refreshSecrets();        // the secrets shown follow the roles and credentials ticked
  f.roles = allowList('Roles that may run', o.roles.map(r => ({value: r.name, ...r})),
    r => [h('span', {}, r.name, ' '), h('span', {class: 'tag' + (r.user ? ' user' : ''), title: r.description}, r.user ? `${r.kind} · yours` : r.kind)], changed);
  f.deny_roles = h('input', {type: 'text', placeholder: 'role, role (refused even if allowed above)', oninput: changed});
  f.tools = allowList('Tools that may be called', o.tools.map(t => ({value: t})), t => h('code', {}, t.value));
  f.deny_tools = h('input', {type: 'text', placeholder: 'tool, tool (refused even if allowed above)'});
  f.credentials = allowList('Credentials handed down', o.credentials.map(c => ({value: c})), c => h('code', {}, c.value), changed);
  f.stored = new Set();                                         // the credentials this skillset holds a value for (names only)
  f.secretRows = buildSecretRows(o, f);
  f.secretsEl = h('div', {class: 'c secretsbox'}, h('h3', {}, 'Secrets'),
    h('small', {}, 'Values for the credentials the roles above need. They are kept in this skillset\'s file (works/skillsets/), never shown again, and handed to the agents the way secrets.env values are. A blank field keeps what is stored; a value here wins over secrets.env.'),
    h('div', {}, ...f.secretRows.map(r => r.el)), h('small', {class: 'none'}, ''));
  f.max_depth = number(0, o.limits.max_depth, `${o.limits.max_depth} (standard)`);
  f.max_agents = number(0, o.limits.max_agents, `${o.limits.max_agents} (standard)`);
  f.max_children = number(0, o.limits.max_children, `${o.limits.max_children} (standard)`);
  f.max_tokens = number(o.limits.max_tokens[0], o.limits.max_tokens[1], 'no limit');
  f.text = h('textarea', {rows: 5, maxLength: o.text_chars, placeholder: 'Rules for the agents, added to the planner\'s prompt: for example "Research only. Cite a source for every claim."'});
  f.msg = h('span', {class: 'e'});
  f.file = h('pre', {class: 'l'});
  f.report = h('div', {class: 'report', hidden: true});
  f.save = h('button', {type: 'submit'}, 'Save');
  f.dup = h('button', {type: 'button'}, 'Duplicate');
  f.del = h('button', {type: 'button'}, 'Delete');
  f.fresh = h('button', {type: 'button'}, 'New');

  const row = (label, el, hint) => h('label', {class: 'row'}, h('span', {}, label), el, hint && h('small', {}, hint));
  $('skform').replaceChildren(
    row('Name', f.name, 'a file name: letters, digits, spaces, . - _'),
    row('Description', f.description),
    f.roles.el, row('Refused roles', f.deny_roles),
    f.tools.el, row('Refused tools', f.deny_tools),
    f.credentials.el, f.secretsEl,
    h('div', {class: 'nums'},
      row('Max depth', f.max_depth, 'levels of sub-agents below the root'),
      row('Max agents', f.max_agents, 'sub-agents for the whole request'),
      row('Max children', f.max_children, 'per spawn call'),
      row('Max tokens', f.max_tokens, 'per agent, its sub-agents counted as they report')),
    h('label', {}, 'Rules for the planner', f.text),
    h('div', {class: 'btns'}, f.save, f.dup, f.del, f.fresh, f.msg), f.report,
    h('details', {}, h('summary', {}, 'the file this makes'), f.file));

  const locked = on => {
    for (const el of [f.name, f.description, f.deny_roles, f.deny_tools, f.max_depth, f.max_agents, f.max_children, f.max_tokens, f.text, f.save]) el.disabled = on;
    f.roles.lock(on); f.tools.lock(on); f.credentials.lock(on);
    for (const r of f.secretRows) r.input.disabled = r.remove.disabled = on;
  };
  f.fill = sk => {                                              // sk: a skillset as the server gives it, or null for an empty form
    sk = sk || {name: '', description: '', roles: null, deny_roles: [], tools: null, deny_tools: [], credentials: null, text: ''};
    f.name.value = sk.name; f.description.value = sk.description || '';
    f.roles.set(sk.roles); f.deny_roles.value = (sk.deny_roles || []).join(', ');
    f.tools.set(sk.tools); f.deny_tools.value = (sk.deny_tools || []).join(', ');
    f.credentials.set(sk.credentials);
    for (const k of ['max_depth', 'max_agents', 'max_children', 'max_tokens']) f[k].value = sk[k] == null ? '' : sk[k];
    f.text.value = sk.text || '';
    f.file.textContent = sk.file || '';
    f.msg.className = 'e';
    f.msg.textContent = (sk.warnings || []).join(' · ');            // what it takes away from the roles it allows
    f.stored = new Set(sk.secret_names || []);
    for (const r of f.secretRows) { r.input.value = ''; r.remove.checked = false; }
    f.report.hidden = true;
    f.refreshSecrets();
    loadedName = sk.name || null;
    $('skhead').textContent = !sk.name ? 'New skillset' : sk.builtin ? `Skillset ${sk.name} (built in, read only)` : `Edit skillset ${sk.name}`;
    locked(!!sk.builtin);
    f.save.hidden = !!sk.builtin;
    f.del.hidden = !sk.name || !!sk.builtin;
    f.dup.hidden = !sk.name;
    f.builtin = !!sk.builtin;
  };
  f.read = () => ({
    name: f.name.value.trim(), description: f.description.value.trim(), text: f.text.value,
    roles: f.roles.get(), deny_roles: csv(f.deny_roles.value), tools: f.tools.get(), deny_tools: csv(f.deny_tools.value),
    credentials: f.credentials.get(), max_depth: numberOrNull(f.max_depth), max_agents: numberOrNull(f.max_agents),
    max_children: numberOrNull(f.max_children), max_tokens: numberOrNull(f.max_tokens),
  });

  $('skform').onsubmit = async ev => {
    ev.preventDefault();
    const secrets = f.readSecrets();
    const r = await saveSkillset({...f.read(), ...(Object.keys(secrets).length ? {secrets} : {})});
    f.msg.textContent = r.ok ? '' : r.error;
    if (r.ok) {
      await edit(r.data.name); await loadSkillsets();               // (the form is filled again: the secret fields are empty)
      f.msg.className = '';
      f.msg.textContent = 'saved';
      showReport(f, r.data);
    }
    else f.msg.className = 'e';
  };
  f.dup.onclick = () => {                                       // the same rules under a new name, still unsaved
    const sk = f.read();
    f.fill({...sk, name: ''});
    f.name.focus();
    f.msg.className = ''; f.msg.textContent = `copied from ${sk.name}: give it a name and save (the secrets are not copied: type them again)`;
  };
  f.del.onclick = async () => {
    if (!loadedName || !confirm(`Delete the skillset ${loadedName}? Sessions that used it keep their snapshot.`)) return;
    const r = await deleteSkillset(loadedName);
    f.msg.className = 'e'; f.msg.textContent = r.ok ? '' : r.error;
    if (r.ok) { f.fill(null); await loadSkillsets(); }
  };
  f.fresh.onclick = () => f.fill(null);
  return f;
}

// One row per credential of the catalog: its name, the roles that use it, where its value comes from, a masked input and, for a
// stored value, a remove tick. refresh() shows only the credentials a role this skillset lets run uses (plus any it stores).
function buildSecretRows(o, f) {
  const rows = Object.entries(o.credential_info).map(([name, info]) => {
    const input = h('input', {type: 'password', autocomplete: 'new-password', maxLength: 4096, 'aria-label': `value of ${name}`});   // masked; 'new-password': the browser must not fill or save it
    const remove = h('input', {type: 'checkbox', 'aria-label': `remove the stored value of ${name}`});
    const removeEl = h('label', {class: 'chk'}, remove, 'remove');
    const used = h('small', {}), state = h('small', {});
    return {name, info, input, remove, removeEl, used, state, el: h('div', {class: 'srow'}, h('code', {}, name), input, removeEl, used, state)};
  });
  f.refreshSecrets = () => {
    const rolesOn = f.roles.get(), denied = new Set(csv(f.deny_roles.value)), creds = f.credentials.get();
    const known = new Set(o.roles.map(r => r.name));
    const allowedRole = r => !known.has(r) || ((rolesOn == null || rolesOn.includes(r)) && !denied.has(r));   // (entry points are always there)
    let shown = 0;
    for (const r of rows) {
      const using = r.info.roles.filter(allowedRole), stored = f.stored.has(r.name), handed = creds == null || creds.includes(r.name);
      r.el.hidden = !using.length && !stored;
      if (!r.el.hidden) shown++;
      r.removeEl.hidden = !stored;
      r.input.placeholder = stored ? 'a value is stored: type to replace it' : 'value (optional)';
      r.used.textContent = using.length ? `used by ${using.join(', ')}${r.info.required_by.some(x => using.includes(x)) ? ' (required: it cannot run without it)' : ''}` : 'no role this skillset lets run uses it';
      let text, bad = false;
      if (stored) text = 'set in this skillset' + (r.info.file ? ' (replaces the value in secrets.env)' : r.info.environment ? ' (replaces the value in the environment)' : '');
      else if (r.info.file) text = 'no value here: the one in secrets.env is used';
      else if (r.info.environment) text = 'no value here: the environment (.env) has one, which every process inherits: prefer secrets.env';
      else { text = 'missing: ' + (r.info.required_by.some(x => using.includes(x)) ? `${r.info.required_by.filter(x => using.includes(x)).join(', ')} cannot run without it` : 'a tool that needs it will fail'); bad = true; }
      if (!handed) { text += ' · but it is not in "Credentials handed down" above, so it will not be handed to the roles'; bad = true; }
      r.state.textContent = text;
      r.state.className = bad ? 'e' : '';
    }
    f.secretsEl.querySelector('.none').textContent = shown ? '' : 'No role this skillset lets run needs a credential.';
  };
  f.readSecrets = () => {                                         // what the form changes: a typed value, or null to remove the stored one
    const out = {};
    for (const r of rows) {
      if (r.remove.checked && f.stored.has(r.name)) out[r.name] = null;
      else if (r.input.value.trim()) out[r.name] = r.input.value;
    }
    return out;
  };
  return rows;
}

// What a save did, said plainly and without a value: secrets added, changed, removed; what is still missing and what that costs.
function showReport(f, r) {
  const lines = [];
  const s = r.secrets || {};
  for (const [verb, names] of [['added', s.added], ['changed', s.changed], ['removed', s.removed]]) {
    if (names && names.length) lines.push(`Secrets ${verb}: ${names.join(', ')}.`);
  }
  if (!lines.length) lines.push('No secret was changed.');
  if (s.unused && s.unused.length) lines.push(`Stored but not used (no role that may run needs it, or the skillset does not hand it down): ${s.unused.join(', ')}.`);
  const items = [...lines.map(t => h('li', {}, t))];
  for (const c of r.status || []) {
    const where = c.source === 'missing' ? 'missing' : `from ${c.source}`;
    items.push(h('li', {class: c.source === 'missing' || !c.allowed ? 'e' : ''}, h('code', {}, c.name), ` ${where}, used by ${c.roles.join(', ')}.`, c.effect ? ` ${c.effect}.` : ''));
  }
  for (const w of r.warnings || []) items.push(h('li', {class: 'e'}, w));
  f.report.replaceChildren(h('b', {}, 'Saved.'), h('ul', {}, ...items));
  f.report.hidden = false;
}

async function edit(name) {
  const r = await getSkillset(name).catch(err => { form.msg.className = 'e'; form.msg.textContent = String(err.message); return null; });
  if (r) { form.fill(r); $('skform').scrollIntoView({behavior: 'smooth', block: 'start'}); }
}

function card(s, current) {
  const use = h('button', {type: 'button', title: 'start an empty session that runs under this skillset'}, 'start a session with it');
  use.onclick = async () => {
    const r = await newSession(null, s.name);
    use.nextSibling.textContent = r.ok ? ` now in session ${r.data.name}` : ' ' + r.error;
  };
  return h('div', {class: 'c'},
    h('h3', {}, s.name,
      s.builtin && h('span', {class: 'tag', title: 'part of the code: always there, cannot be changed or deleted'}, 'built in'),
      s.name === current && h('span', {class: 'tag root', title: 'the skillset of the current session'}, 'current session'),
      s.error && h('span', {class: 'tag root'}, 'cannot be used')),
    s.description && h('p', {class: 'desc'}, s.description),
    s.error ? h('p', {class: 'e'}, s.error) : h('small', {}, s.summary),
    h('div', {class: 'btns'}, h('button', {type: 'button', onclick: () => edit(s.name)}, s.builtin ? 'view' : 'edit'),
      !s.error && use, h('span', {})));
}

export async function loadSkillsets() {
  if (!options) {
    options = await getSkillsetOptions();
    form = buildForm();
    form.fill(null);
  }
  const [list, settings] = await Promise.all([getSkillsets(), getSettings()]);
  const current = settings.skillset && settings.skillset.name;
  $('sknow').textContent = current ? `The current session runs under the skillset ${current}.` : '';
  $('sklist').replaceChildren(...list.map(s => card(s, current)));
}
