// The Skillsets page: a clean page to suggest, edit and run a skillset (the saved ones are listed on the Saved skillsets page, saved.js).
// Three steps: draft one from a description, edit it (create, edit, duplicate, delete), use it (a link to the Tasks page, which has the session). Everything the form offers (roles, tools, credentials, limits) comes from the server, so only
// things that exist can be ticked; the server checks every save again, like a file edited by hand.
//
// The editor has three views of one skillset: the Form, the JSON document and the Markdown document. JSON and Markdown are shown as
// what a save would write (rendered by the server from the form); each can be edited, then applied to the form (the server reads it,
// nothing is saved until Save), copied and downloaded. The list has a download link per skillset, an import of a JSON or Markdown
// file, and a download of all of them. "Draft from a description" asks a model for a proposal and puts it in the form.
//
// Secrets: for every credential a role the skillset lets run uses, the form has a masked input for its value. A value is sent to
// the server when saved and is written to the skillset file; it is never sent back (the page only learns that one is set), so no
// view, download or import has a value, the field is emptied after every save, and a blank field keeps what is stored. Where a
// credential's value would come from otherwise (secrets.env, the environment) is shown as yes/no only.
import {$, h} from './dom.js';
import {getSkillsets, getSkillsetOptions, getSkillset, saveSkillset, deleteSkillset,
        previewSkillset, importSkillset, draftSkillset, getSkillOptions, getSkillTemplate} from './api.js';

let options = null;          // what the form offers
let skillOptions = null;     // what the form of a role offers (kinds, runnables, ...), for the roles a skillset defines
let form = null;             // the form's parts, once built: {fields..., fill(sk), read()}
let loadedName = null;       // the skillset being edited, null for a new one
let knownNames = new Set();  // the names that are saved (the list)
let openSelect = null;       // the "open a saved skillset" select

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
    uncheck: v => { for (const b of boxes) if (b.box.value === v) b.box.checked = false; },
    lock: on => { mode.disabled = on; for (const b of boxes) b.box.disabled = on || mode.value === 'all'; },
  };
}

// ---- roles defined in the skillset ("embedded"): a copy of a catalog role, kept in the skillset's file and edited here. The role
// exists only for sessions under this skillset; a role the skillset defines is allowed by it (the refused-roles list still refuses it).
const OWN_KEYS = [['name', 'Name'], ['description', 'Description'], ['use_when', 'Use when'], ['avoid_when', 'Avoid when'],
  ['asks_user', 'Asks the user'], ['input', 'Input'], ['output', 'Output'], ['runnable', 'Runnable'], ['handler', 'Function (handler)'],
  ['tools', 'Tools'], ['worker', 'Worker role'], ['check', 'Checker role'], ['max_rounds', 'Max rounds'], ['database', 'Database file'],
  ['connection', 'Connection (credential name)'], ['table', 'Table(s)'], ['sites', 'Sites'], ['search', 'Search'], ['max_requests', 'Max requests'],
  ['credentials', 'Credentials']];
const ONLY = {handler: ['plain'], worker: ['repeat'], check: ['repeat'], max_rounds: ['repeat'], database: ['sql'], connection: ['sql'], table: ['sql'],
  sites: ['web'], search: ['web'], max_requests: ['web']};          // the fields only one kind has

function ownCard(def, f) {
  const fl = def.fields || {};
  const so = skillOptions;
  const els = {};
  const rows = [];
  const kind = h('select', {'aria-label': 'kind'}, ...so.kinds.map(k => h('option', {value: k.kind}, k.label)));
  kind.value = fl.kind || 'llm';
  for (const [key, label] of OWN_KEYS) {
    let el;
    if (key === 'asks_user') el = h('select', {}, ...so.asks_user.map(a => h('option', {value: a}, a)));
    else if (key === 'runnable') el = h('select', {}, ...so.runnables.map(r => h('option', {value: r}, r)));
    else if (key === 'search') el = h('select', {}, h('option', {value: ''}, 'none'), ...so.search.map(s => h('option', {value: s}, s)));
    else el = h('input', {type: 'text'});
    const v = fl[key];
    el.value = Array.isArray(v) ? v.join(', ') : v == null ? '' : String(v);
    if (key === 'asks_user' && !el.value) el.value = so.asks_user[0];
    els[key] = el;
    rows.push({key, row: h('label', {class: 'row'}, h('span', {}, label), el)});
    if (key === 'description') rows.push({key: 'kind', row: h('label', {class: 'row'}, h('span', {}, 'Kind'), kind)});
  }
  const instructions = h('textarea', {rows: 10, class: 'code', spellcheck: false, 'aria-label': 'instructions'});
  instructions.value = def.instructions || '';
  const title = h('span', {}, '');
  const tag = h('span', {class: 'tag'}, '');
  const sync = () => {
    for (const r of rows) r.row.hidden = !!ONLY[r.key] && !ONLY[r.key].includes(kind.value);
    const fixed = so.kind_runnable[kind.value];                    // sql and web roles run in their own executables
    if (fixed) { els.runnable.value = fixed; els.runnable.disabled = true; }
    else { els.runnable.disabled = false; if (Object.values(so.kind_runnable).includes(els.runnable.value)) els.runnable.value = 'bootagents.worker:Worker'; }
    title.textContent = els.name.value.trim() || '(no name yet)';
    tag.textContent = kind.value;
  };
  kind.onchange = sync; els.name.oninput = sync;
  sync();
  const remove = h('button', {type: 'button', title: 'remove this role from the skillset'}, 'Remove');
  const card = {
    el: h('details', {class: 'owncard', open: !!def.open},
      h('summary', {}, title, ' ', tag),
      h('div', {class: 'ownbody'}, ...rows.map(r => r.row), h('label', {}, 'Instructions (what the agent is told)', instructions), h('div', {class: 'btns'}, remove))),
    name: () => els.name.value.trim(),
    read: () => {
      const out = {kind: kind.value};
      for (const [key] of OWN_KEYS) {
        const row = rows.find(r => r.key === key);
        const value = els[key].value.trim();
        if (value && !(row && row.row.hidden)) out[key] = value;
      }
      return {fields: out, instructions: instructions.value};
    },
  };
  remove.onclick = () => {
    f.own.splice(f.own.indexOf(card), 1);
    f.showOwn();
    f.msg.className = ''; f.msg.textContent = `removed the role ${card.name()} from the form: Save to keep the change`;
  };
  return card;
}

// A copy of a catalog role goes into the skillset under a new name (a role cannot take the name of another), and the original is no
// longer ticked: the copy replaces it for this skillset.
async function embedRole(f, role) {
  const r = await getSkillTemplate(role).catch(err => { f.msg.className = 'e'; f.msg.textContent = String(err.message); return null; });
  if (!r) return;
  const taken = new Set([...options.roles.map(x => x.name), ...f.own.map(c => c.name())]);
  const base = `custom_${role}`.slice(0, 36);
  let name = base;
  for (let i = 0; taken.has(name) && i < 26; i++) name = `${base}_${String.fromCharCode(97 + i)}`;
  const fields = {...r.fields, name};
  delete fields.spawnable;
  const card = ownCard({fields, instructions: r.instructions, open: true}, f);
  f.own.push(card);
  f.roles.uncheck(role);
  f.showOwn();
  f.refreshSecrets();
  f.msg.className = '';
  f.msg.textContent = `${role} is copied into this skillset as ${name} and is no longer ticked: edit the copy below, then Save`;
  card.el.scrollIntoView({behavior: 'smooth', block: 'center'});
}

function number(min, max, placeholder) {
  return h('input', {type: 'number', min, max, placeholder, step: 1});
}

const numberOrNull = el => el.value === '' ? null : Number(el.value);

// A view of the skillset as a document: a text area with what a save would write, and buttons to apply an edit of it to the form,
// undo the edit, copy it and download it. `key` is the field of the server's preview that holds the text.
function textView(f, key, label, media, extension, intro) {
  const area = h('textarea', {class: 'code', rows: 22, spellcheck: false, 'aria-label': label});
  const note = h('small', {});
  const apply = h('button', {type: 'button', disabled: true}, 'Apply to form');
  const reset = h('button', {type: 'button', disabled: true}, 'Undo my edits');
  const copy = h('button', {type: 'button'}, 'Copy');
  const down = h('button', {type: 'button'}, 'Download');
  const view = {key, label, shown: '', dirty: false, el: h('div', {}, h('p', {class: 'note'}, intro), area, h('div', {class: 'btns'}, apply, reset, copy, down, note))};
  const mark = () => { view.dirty = area.value !== view.shown; apply.disabled = reset.disabled = !view.dirty; f.syncSave(); };
  area.oninput = () => { note.className = ''; note.textContent = view.dirty || area.value !== view.shown ? 'edited: Apply to form to use it' : ''; mark(); };
  view.refresh = async () => {                                  // what saving the form now would write
    note.className = ''; note.textContent = '';
    if (!f.name.value.trim()) { area.value = view.shown = ''; mark(); note.textContent = 'give the skillset a name (in the Form view) to see its document'; return; }
    const r = await previewSkillset(f.body());
    if (!r.ok) { area.value = view.shown = ''; note.className = 'e'; note.textContent = r.error; mark(); return; }
    area.value = view.shown = r.data[key];
    mark();
    if (r.data.problems.length) { note.className = 'e'; note.textContent = 'cannot be saved yet: ' + r.data.problems.join(' · '); }
  };
  view.reset = () => { area.value = view.shown; note.textContent = ''; mark(); };
  reset.onclick = view.reset;
  apply.onclick = async () => {
    const r = await importSkillset(area.value);
    if (!r.ok) { note.className = 'e'; note.textContent = r.error; return; }
    const sk = r.data.skillset;
    f.fill({...sk, secret_names: sk.name === loadedName ? [...f.stored] : []});    // (the stored secrets of the skillset being edited stay)
    f.msg.className = '';
    f.msg.textContent = 'applied to the form: review it and Save' + (r.data.secret_names_in_document.length ? ` · values for ${r.data.secret_names_in_document.join(', ')} are never loaded from a document: type them in the form` : '');
    if (r.data.problems.length) { f.msg.className = 'e'; f.msg.textContent += ' · ' + r.data.problems.join(' · '); }
  };
  copy.onclick = async () => { try { await navigator.clipboard.writeText(area.value); note.className = ''; note.textContent = 'copied'; } catch { note.className = 'e'; note.textContent = 'the browser did not allow copying: select the text and copy it'; } };
  down.onclick = () => saveText(area.value, media, `${f.name.value.trim() || 'skillset'}.${extension}`);
  return view;
}

// Download a text the page holds (what the editor shows) as a file.
function saveText(text, media, filename) {
  const url = URL.createObjectURL(new Blob([text], {type: `${media};charset=utf-8`}));
  const a = h('a', {href: url, download: filename});
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

function buildForm() {
  const o = options;
  const f = {};
  f.name = h('input', {type: 'text', size: 30, maxLength: 80});
  f.description = h('input', {type: 'text', maxLength: 400});
  const changed = () => f.refreshSecrets && f.refreshSecrets();        // the secrets shown follow the roles and credentials ticked
  f.roles = allowList('Roles that may run', o.roles.map(r => ({value: r.name, ...r})),
    r => [h('span', {}, r.name, ' '), h('span', {class: 'tag' + (r.user ? ' user' : ''), title: r.description}, r.user ? `${r.kind} · yours` : r.kind),
          h('button', {type: 'button', class: 'embedbtn', title: `copy ${r.name} into this skillset, to edit it there`, onclick: () => embedRole(f, r.name)}, 'embed')], changed);
  f.deny_roles = h('input', {type: 'text', placeholder: 'role, role (refused even if allowed above)', oninput: changed});
  f.own = [];                                                   // the roles this skillset defines: cards, see ownCard
  f.ownList = h('div', {});
  f.ownEl = h('div', {class: 'c ownbox'}, h('h3', {}, 'Roles in this skillset'),
    h('small', {}, 'Tick a role above and press its embed button to copy it into this skillset and edit it here. A role defined here exists only for sessions under this skillset, is stored in its file and is always allowed by it (the refused-roles list still refuses it). It brings no code: only the instructions and settings of a skill.'),
    f.ownList);
  f.showOwn = () => { f.ownList.replaceChildren(...f.own.map(c => c.el), ...(f.own.length ? [] : [h('small', {class: 'none'}, 'None yet.')])); };
  f.tools = allowList('Tools that may be called', o.tools.map(t => ({value: t})), t => h('code', {}, t.value));
  f.deny_tools = h('input', {type: 'text', placeholder: 'tool, tool (refused even if allowed above)'});
  f.credentials = allowList('Credentials handed down', o.credentials.map(c => ({value: c})), c => h('code', {}, c.value), changed);
  f.stored = new Set();                                         // the credentials this skillset holds a value for (names only)
  f.secretRows = buildSecretRows(o, f);
  f.secretsEl = h('div', {class: 'c secretsbox'}, h('h3', {}, 'Secrets'),
    h('small', {}, 'Values for the credentials the roles above need. They are kept in this skillset\'s file (works/skillsets/), never shown again (not in the JSON or Markdown view, a download or an export), and handed to the agents the way secrets.env values are. A blank field keeps what is stored; a value here wins over secrets.env.'),
    h('div', {}, ...f.secretRows.map(r => r.el)), h('small', {class: 'none'}, ''));
  f.max_depth = number(0, o.limits.max_depth, `${o.limits.max_depth} (standard)`);
  f.max_agents = number(0, o.limits.max_agents, `${o.limits.max_agents} (standard)`);
  f.max_children = number(0, o.limits.max_children, `${o.limits.max_children} (standard)`);
  f.max_tokens = number(o.limits.max_tokens[0], o.limits.max_tokens[1], 'no limit');
  f.text = h('textarea', {rows: 5, maxLength: o.text_chars, placeholder: 'Rules for the agents, added to the planner\'s prompt: for example "Research only. Cite a source for every claim."'});
  f.msg = h('span', {class: 'e'});
  f.report = h('div', {class: 'report', hidden: true});
  f.save = h('button', {type: 'submit'}, 'Save');
  f.dup = h('button', {type: 'button'}, 'Duplicate');
  f.del = h('button', {type: 'button'}, 'Delete');
  f.fresh = h('button', {type: 'button'}, 'New');

  const row = (label, el, hint) => h('label', {class: 'row'}, h('span', {}, label), el, hint && h('small', {}, hint));
  const rows = h('div', {},
    row('Name', f.name, 'a file name: letters, digits, spaces, . - _'),
    row('Description', f.description),
    f.roles.el, f.ownEl, row('Refused roles', f.deny_roles),
    f.tools.el, row('Refused tools', f.deny_tools),
    f.credentials.el, f.secretsEl,
    h('div', {class: 'nums'},
      row('Max depth', f.max_depth, 'levels of sub-agents below the root'),
      row('Max agents', f.max_agents, 'sub-agents for the whole request'),
      row('Max children', f.max_children, 'per spawn call'),
      row('Max tokens', f.max_tokens, 'per agent, its sub-agents counted as they report')),
    h('label', {}, 'Rules for the planner', f.text));

  f.views = [textView(f, 'json', 'JSON', 'application/json', 'json',
                      'The skillset as the JSON document that is stored (works/skillsets/<name>.json), without secret values. Edit it and press Apply to form, or copy or download it.'),
             textView(f, 'md', 'Markdown', 'text/markdown', 'md',
                      'The same skillset as a Markdown document (a frontmatter block, then the rules for the planner), without secret values. Edit it and press Apply to form, or copy or download it.')];
  const tabs = [{key: 'form', label: 'Form', el: rows}, ...f.views.map(v => ({key: v.key, label: v.label, el: v.el}))];
  for (const t of tabs) t.btn = h('button', {type: 'button', role: 'tab'}, t.label);
  f.show = async key => {
    for (const t of tabs) { t.btn.classList.toggle('on', t.key === key); t.el.hidden = t.key !== key; }
    const view = f.views.find(v => v.key === key);
    if (view && !view.dirty) await view.refresh();               // show what a save would write now
  };
  for (const t of tabs) t.btn.onclick = () => f.show(t.key);
  f.body = () => { const secrets = f.readSecrets(); return {...f.read(), ...(Object.keys(secrets).length ? {secrets} : {})}; };
  f.syncSave = () => { f.save.disabled = f.builtin || f.views.some(v => v.dirty); f.save.title = f.views.some(v => v.dirty) ? 'apply or undo your edits in the JSON or Markdown view first' : ''; };

  $('skform').replaceChildren(h('div', {class: 'tabs', role: 'tablist'}, ...tabs.map(t => t.btn)), ...tabs.map(t => t.el),
    h('div', {class: 'btns'}, f.save, f.dup, f.del, f.fresh, f.msg), f.report);

  const locked = on => {
    for (const el of [f.name, f.description, f.deny_roles, f.deny_tools, f.max_depth, f.max_agents, f.max_children, f.max_tokens, f.text]) el.disabled = on;
    f.roles.lock(on); f.tools.lock(on); f.credentials.lock(on);
    for (const b of f.ownEl.querySelectorAll('button, input, select, textarea')) b.disabled = on;
    for (const r of f.secretRows) r.input.disabled = r.remove.disabled = on;
  };
  f.fill = sk => {                                              // sk: a skillset as the server gives it, or null for an empty form
    sk = sk || {name: '', description: '', roles: null, deny_roles: [], tools: null, deny_tools: [], credentials: null, text: ''};
    f.name.value = sk.name; f.description.value = sk.description || '';
    f.roles.set(sk.roles); f.deny_roles.value = (sk.deny_roles || []).join(', ');
    f.tools.set(sk.tools); f.deny_tools.value = (sk.deny_tools || []).join(', ');
    f.credentials.set(sk.credentials);
    f.own = (sk.skills || []).map(d => ownCard(d, f));
    f.showOwn();
    for (const k of ['max_depth', 'max_agents', 'max_children', 'max_tokens']) f[k].value = sk[k] == null ? '' : sk[k];
    f.text.value = sk.text || '';
    f.msg.className = 'e';
    f.msg.textContent = (sk.warnings || []).join(' · ');            // what it takes away from the roles it allows
    f.stored = new Set(sk.secret_names || []);
    for (const r of f.secretRows) { r.input.value = ''; r.remove.checked = false; }
    f.report.hidden = true;
    f.refreshSecrets();
    const exists = knownNames.has(sk.name);
    loadedName = exists ? sk.name : null;
    $('skhead').textContent = '2. Edit: ' + (!sk.name ? 'a new skillset' : sk.builtin ? `${sk.name} (built in, read only)` : exists ? sk.name : `${sk.name} (not saved yet)`);
    history.replaceState(null, '', exists ? `skillsets?name=${encodeURIComponent(sk.name)}` : 'skillsets');
    showUse(sk.name, exists);
    f.builtin = !!sk.builtin;
    locked(f.builtin);
    for (const v of f.views) { v.dirty = false; v.shown = ''; }
    f.syncSave();
    f.save.hidden = f.builtin;
    f.del.hidden = !exists || f.builtin;
    f.dup.hidden = !sk.name;
    f.show('form');
  };
  f.read = () => ({
    name: f.name.value.trim(), description: f.description.value.trim(), text: f.text.value,
    roles: f.roles.get(), deny_roles: csv(f.deny_roles.value), tools: f.tools.get(), deny_tools: csv(f.deny_tools.value),
    credentials: f.credentials.get(), max_depth: numberOrNull(f.max_depth), max_agents: numberOrNull(f.max_agents),
    max_children: numberOrNull(f.max_children), max_tokens: numberOrNull(f.max_tokens), skills: f.own.map(c => c.read()),
  });

  $('skform').onsubmit = async ev => {
    ev.preventDefault();
    const r = await saveSkillset(f.body());
    f.msg.textContent = r.ok ? '' : r.error;
    if (r.ok) {
      await loadSkillsets(); await edit(r.data.name, false);               // (the form is filled again: the secret fields are empty)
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
    if (r.ok) { await loadSkillsets(); f.fill(null); }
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

async function edit(name, scroll = true) {
  const r = await getSkillset(name).catch(err => { form.msg.className = 'e'; form.msg.textContent = String(err.message); return null; });
  if (r) { form.fill(r); if (scroll) $('skhead').scrollIntoView({behavior: 'smooth', block: 'start'}); }
}

// "Draft a skillset from a description": the model's proposal goes into the form (unsaved), with its explanation and what it changed.
function buildDraft() {
  const area = h('textarea', {rows: 4, maxLength: 2000, 'aria-label': 'what the skillset is for',
    placeholder: 'What are sessions under this skillset for? For example: "A read-only research assistant that looks things up on the web and summarizes what it finds, and never changes any data."'});
  const go = h('button', {type: 'button'}, 'Suggest a skillset');
  const status = h('span', {class: 'e'});
  const out = h('div', {class: 'report', hidden: true});
  go.onclick = async () => {
    if (!area.value.trim()) { status.className = 'e'; status.textContent = 'describe what the skillset is for'; return; }
    go.disabled = true; status.className = ''; status.textContent = 'asking the model... (this can take half a minute)'; out.hidden = true;
    const r = await draftSkillset(area.value);
    go.disabled = false;
    if (!r.ok) { status.className = 'e'; status.textContent = r.error; return; }
    const d = r.data;
    status.textContent = '';
    form.fill(d.skillset);
    form.msg.className = ''; form.msg.textContent = 'a draft: not saved yet. Read it, change what you want, then Save';
    const items = [];
    if (d.explanation) items.push(h('p', {}, d.explanation));
    const list = (title, texts, bad) => texts.length && items.push(h('div', {}, h('b', {}, title), h('ul', {class: bad ? 'e' : ''}, ...texts.map(t => h('li', {}, t)))));
    list('Cannot be saved yet', d.problems, true);
    list('Worth checking', d.warnings, false);
    list('Changed from the model\'s answer', d.notes, false);
    out.replaceChildren(h('b', {}, d.source === 'model' ? 'Draft from the model, loaded in the form below.' : 'Draft from the offline stand-in (no API key), loaded in the form below.'), ...items);
    out.hidden = false;
    $('skform').scrollIntoView({behavior: 'smooth', block: 'start'});
  };
  $('skdraftbody').replaceChildren(area, h('div', {class: 'btns'}, go, status), out);
}

// The toolbar: open a saved skillset, start a new one, import a file.
function buildTools() {
  openSelect = h('select', {'aria-label': 'open a saved skillset', title: 'open a saved skillset in the editor below'});
  openSelect.onchange = () => { if (openSelect.value) edit(openSelect.value); };
  const fresh = h('button', {type: 'button'}, 'New skillset');
  fresh.onclick = () => { form.fill(null); openSelect.value = ''; $('skhead').scrollIntoView({behavior: 'smooth', block: 'start'}); form.name.focus(); };
  const msg = h('span', {class: 'e'});
  const file = h('input', {type: 'file', accept: '.json,.md,.txt,application/json,text/markdown', hidden: true, 'aria-label': 'a skillset file to import'});
  const imp = h('button', {type: 'button', title: 'read a skillset from a JSON or Markdown file into the form; nothing is saved until you press Save'}, 'Import a file...');
  imp.onclick = () => file.click();
  file.onchange = async () => {
    const chosen = file.files[0];
    file.value = '';
    if (!chosen) return;
    if (chosen.size > 200000) { msg.className = 'e'; msg.textContent = 'the file is too large for a skillset'; return; }
    const r = await importSkillset(await chosen.text());
    if (!r.ok) { msg.className = 'e'; msg.textContent = `${chosen.name}: ${r.error}`; return; }
    form.fill(r.data.skillset);
    form.msg.className = ''; form.msg.textContent = `read from ${chosen.name} (${r.data.format}): not saved yet` +
      (r.data.secret_names_in_document.length ? ` · values for ${r.data.secret_names_in_document.join(', ')} are not loaded from a file: type them in the form` : '') +
      (r.data.problems.length ? ' · ' + r.data.problems.join(' · ') : '');
    if (r.data.problems.length) form.msg.className = 'e';
    msg.textContent = '';
    $('skhead').scrollIntoView({behavior: 'smooth', block: 'start'});
  };
  $('sktools').replaceChildren(h('label', {}, h('small', {}, 'Open '), openSelect), fresh, imp, file, msg);
}

// The last step: a saved skillset is used from the Tasks page, where the session (which stores its skillset) is set up and tasks are sent.
function showUse(name, exists) {
  const box = $('skuse');
  if (!name || !exists) { box.replaceChildren(h('small', {}, name ? 'Save the skillset to use it in a session.' : '')); return; }
  box.replaceChildren(h('a', {class: 'btn', href: `./?skillset=${encodeURIComponent(name)}`}, `Use ${name} in a session`),
                      h('small', {}, ' opens the Tasks page with it picked as the skillset of the session.'));
}

export async function loadSkillsets() {
  const first = !options;
  if (first) { options = await getSkillsetOptions(); skillOptions = await getSkillOptions(); }
  const list = await getSkillsets();
  knownNames = new Set(list.filter(s => !s.error).map(s => s.name));
  const names = list.filter(s => !s.error).map(s => s.name);
  if (first) {
    form = buildForm();
    buildTools();
    buildDraft();
    const wanted = new URLSearchParams(location.search).get('name');
    if (wanted && knownNames.has(wanted)) await edit(wanted, false); else form.fill(null);
  }
  const mine = loadedName || '';
  if (openSelect.dataset.names !== names.join('\n')) {                    // only rebuilt when the files changed (the page is read again now and then)
    openSelect.dataset.names = names.join('\n');
    openSelect.replaceChildren(h('option', {value: ''}, 'a saved skillset...'), ...names.map(n => h('option', {value: n}, n)));
  }
  if (document.activeElement !== openSelect) openSelect.value = names.includes(mine) ? mine : '';
}
