// The Skillsets page: a clean page to suggest, edit and run a skillset (the saved ones are listed on the Saved skillsets page, saved.js).
// Three steps: draft one from a description, edit it (create, edit, duplicate, delete), use it (a link to the Tasks page, which has the session). Everything the form offers (roles, tools, credentials, limits) comes from the server, so only
// things that exist can be ticked; the server checks every save again, like a file edited by hand.
//
// The editor has three views of one skillset: the Form, the JSON document and the Markdown document. JSON and Markdown are shown as
// what a save would write (rendered by the server from the form); each can be edited, then applied to the form (the server reads it,
// nothing is saved until Save), copied and downloaded. The list has a download link per skillset, an import of a JSON or Markdown
// file, and a download of all of them. "Draft from a description" asks a model for a proposal and puts it in the form.
//
// A skillset holds no secret: a property takes a literal or @name, the name of a value in .env (set on the Setup page), and a secret
// one only @name. "Shared values" sets a property for every role that has it; a role of the skillset sets its own.
import {$, h} from './dom.js';
import {showRole} from './roleview.js';
import {getSkillsets, getSkillsetOptions, getSkillset, saveSkillset, deleteSkillset,
        previewSkillset, importSkillset, draftSkillset} from './api.js';

let options = null;          // what the form offers
let form = null;             // the form's parts, once built: {fields..., fill(sk), read()}
let loadedName = null;       // the skillset being edited, null for a new one
let knownNames = new Set();  // the names that are saved (the list)
let openSelect = null;       // the "open a saved skillset" select

const csv = text => text.split(',').map(s => s.trim()).filter(Boolean);

// A list the skillset allows: a select (everything / only the ticked) over a grid of checkboxes. get() is null for "everything".
function allowList(label, items, describe) {
  const mode = h('select', {}, h('option', {value: 'all'}, 'everything'), h('option', {value: 'some'}, 'only the ticked'));
  const boxes = items.map(i => {
    const box = h('input', {type: 'checkbox', value: i.value});
    return {box, el: h('label', {class: 'chk'}, box, describe(i))};
  });
  const grid = h('div', {class: 'chks'}, ...boxes.map(b => b.el));
  const sync = () => { for (const b of boxes) b.box.disabled = mode.value === 'all'; grid.classList.toggle('off', mode.value === 'all'); };
  mode.onchange = sync;
  sync();
  return {
    el: h('div', {}, h('label', {class: 'row'}, h('span', {}, label), mode), grid),
    get: () => mode.value === 'all' ? null : boxes.filter(b => b.box.checked).map(b => b.box.value),
    set: v => { mode.value = v == null ? 'all' : 'some'; for (const b of boxes) b.box.checked = v != null && v.includes(b.box.value); sync(); },
    lock: on => { mode.disabled = on; for (const b of boxes) b.box.disabled = on || mode.value === 'all'; },
  };
}

// The roles and the tools the skillset allows: a select (every one / only the ticked) over a search and a list with one row per
// item that says what it does. get() is null for "every one", and then the rows have no checkboxes and are only there to be read.
// An item is {name, tags: [[text, class]], description, acts: [buttons]}.
function pickList(label, noun, items) {
  const mode = h('select', {}, h('option', {value: 'all'}, `every ${noun}`), h('option', {value: 'some'}, 'only the ticked'));
  const search = h('input', {type: 'search', placeholder: `Find a ${noun}: name or what it does`, 'aria-label': `find a ${noun}`});
  const tickedOnly = h('input', {type: 'checkbox'});
  const tickedLabel = h('label', {class: 'chk'}, tickedOnly, 'show ticked only');
  const count = h('small', {'aria-live': 'polite'});
  const none = h('small', {class: 'none'}, `No ${noun} matches.`);
  const rows = items.map(i => {
    const box = h('input', {type: 'checkbox', value: i.name});
    const el = h('div', {class: 'pickrow'},
      h('label', {}, box,
        h('span', {class: 'pickname'}, i.name), ' ',
        h('span', {class: 'picktags'}, ...i.tags.map(([text, more]) => h('span', {class: 'tag' + (more ? ` ${more}` : '')}, text))),
        h('span', {class: 'pickdesc'}, i.description)),
      h('div', {class: 'pickacts'}, ...(i.acts || [])));
    return {box, el, text: [i.name, ...i.tags.map(t => t[0]), i.description].join(' ').toLowerCase()};
  });
  const list = h('div', {class: 'picklist'}, ...rows.map(r => r.el), none);
  const summary = () => {
    count.textContent = mode.value === 'all' ? `all ${rows.length} allowed` : `${rows.filter(r => r.box.checked).length} of ${rows.length} ticked`;
  };
  const filter = () => {                                        // not run by a tick: a row never vanishes under the pointer
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    const only = mode.value === 'some' && tickedOnly.checked;
    for (const r of rows) r.el.hidden = (only && !r.box.checked) || !words.every(w => r.text.includes(w));
    none.hidden = rows.some(r => !r.el.hidden);
  };
  const sync = () => {
    const all = mode.value === 'all';
    for (const r of rows) r.box.disabled = all;
    list.classList.toggle('all', all);
    tickedLabel.hidden = all;
    summary();
    filter();
  };
  mode.onchange = sync;
  search.oninput = tickedOnly.onchange = filter;
  search.onkeydown = ev => { if (ev.key === 'Enter') ev.preventDefault(); };      // Enter in the search must not save the skillset
  for (const r of rows) r.box.onchange = summary;
  sync();
  return {
    el: h('div', {}, h('label', {class: 'row'}, h('span', {}, label), mode),
      h('div', {class: 'pick'}, h('div', {class: 'pickbar'}, search, tickedLabel, count), list)),
    get: () => mode.value === 'all' ? null : rows.filter(r => r.box.checked).map(r => r.box.value),
    set: v => {
      mode.value = v == null ? 'all' : 'some';
      for (const r of rows) r.box.checked = v != null && v.includes(r.box.value);
      search.value = ''; tickedOnly.checked = false;
      sync();
    },
    lock: on => { mode.disabled = on; for (const r of rows) r.box.disabled = on || mode.value === 'all'; },
  };
}

// ---- roles defined in the skillset: each an overlay of a standard role (functions.properties). It names the role it is based on
// and only what differs: a subset of that role, pointed at its own database, API or token. Which fields a card has comes from
// the server, which reads them from the declaration of the base role's kind; it refuses anything more on save.
const TEXTS = ['name', 'description', 'use_when', 'avoid_when'];      // their own rows, the same for every kind
const LISTS = ['table', 'tools', 'sites', 'credentials', 'files', 'input_filter', 'result_filter'];
// An api role's own operations are an object of name and line, shown one per line; a list is names to keep.
const shown = v => Array.isArray(v) ? v.join(', ') : v == null ? ''
  : typeof v === 'object' ? Object.entries(v).map(([name, line]) => `${name}: ${line}`).join('\n') : String(v);

function operationsValue(text) {
  const lines = text.split('\n').map(l => l.trim()).filter(Boolean);
  if (!lines.some(l => l.includes(':'))) return csv(lines.join(','));
  return Object.fromEntries(lines.map(l => { const at = l.indexOf(':'); return at < 0 ? [l, ''] : [l.slice(0, at).trim(), l.slice(at + 1).trim()]; }));
}

function overlayCard(def, f) {
  const values = {...def};                                            // what was typed survives a change of base role
  const input = (key, label, placeholder = '') => {
    const el = h('input', {type: 'text', 'aria-label': label, placeholder, spellcheck: false});
    el.value = shown(values[key]);
    el.oninput = () => { values[key] = el.value; };
    return el;
  };
  const row = (label, el, hint) => h('label', {class: 'row'}, h('span', {}, label), el, hint && h('small', {}, hint));
  const lines = (key, label) => {                                      // one per line
    const el = h('textarea', {rows: 3, class: 'code', spellcheck: false, 'aria-label': label,
      placeholder: 'empty: as the standard role\nfind_customer: GET /customers?name={name}'});
    el.value = shown(values[key]);
    el.oninput = () => { values[key] = el.value; };
    return el;
  };
  const base = h('select', {'aria-label': 'based on'}, ...options.roles.map(r => h('option', {value: r.name}, `${r.name} (${r.kind})`)));
  if (def.role && !options.roles.some(r => r.name === def.role)) base.append(h('option', {value: def.role}, `${def.role} (not found)`));
  base.value = def.role || options.roles[0].name;
  const name = input('name', 'name of the role', 'lowercase_name');
  const notes = h('textarea', {rows: 4, class: 'code', spellcheck: false, 'aria-label': 'notes'});
  notes.value = values.notes || '';
  notes.oninput = () => { values.notes = notes.value; };
  const title = h('span', {}, '');
  const tag = h('span', {class: 'tag'}, '');
  const own = h('div', {});
  let keys = [];                                                      // the properties the base role lets a skillset set
  const build = () => {
    const role = options.roles.find(r => r.name === base.value);
    const fields = (role ? role.settable : []).filter(p => !TEXTS.includes(p.name) && p.name !== 'param')
      .sort((a, b) => (a.name === 'operations') - (b.name === 'operations'));          // the large box last
    keys = fields.map(p => p.name);
    const secret = p => (p.group === 'credential' && p.name !== 'credentials') || (role.kind === 'files' && p.name === 'endpoint');
    own.replaceChildren(...fields.map(p => row(p.label, p.name === 'operations' && role.kind === 'api' ? lines(p.name, p.label)
        : input(p.name, p.label, secret(p) ? '@name' : ''), p.text)),
      h('small', {}, 'Each field takes a value or @name, a value in .env; a secret one only @name.'));
    tag.textContent = `based on ${base.value}`;
    title.textContent = name.value.trim() || '(no name yet)';
  };
  base.onchange = () => { build(); };
  name.addEventListener('input', () => { title.textContent = name.value.trim() || '(no name yet)'; });
  const remove = h('button', {type: 'button', title: 'remove this role from the skillset'}, 'Remove');
  const card = {
    el: h('details', {class: 'owncard', open: !!def.open},
      h('summary', {}, title, ' ', tag),
      h('div', {class: 'ownbody'},
        row('Name', name), row('Based on', base),
        row('Description', input('description', 'description'), 'the planner picks between roles by it'),
        row('Use when', input('use_when', 'use when'), 'empty: as the standard role'),
        row('Avoid when', input('avoid_when', 'avoid when'), 'empty: as the standard role'),
        own,
        h('label', {}, 'Notes (added after the standard instructions, for example which paths an API has)', notes),
        h('div', {class: 'btns'}, remove))),
    name: () => name.value.trim(),
    read: () => {
      const out = {name: name.value.trim(), role: base.value};
      for (const key of ['description', 'use_when', 'avoid_when', ...keys, 'notes']) {
        const v = values[key];
        const text = shown(v).trim();
        if (text) out[key] = key === 'operations' ? operationsValue(text) : LISTS.includes(key) ? csv(text) : text;
      }
      if (def.params) out.params = def.params;                        // parameter values are kept as they are
      return out;
    },
  };
  remove.onclick = () => {
    f.own.splice(f.own.indexOf(card), 1);
    f.showOwn();
    f.msg.className = ''; f.msg.textContent = `removed the role ${card.name()} from the form: Save to keep the change`;
  };
  build();
  return card;
}

// A new role of the skillset, based on a standard role, under a name no role has yet.
function addRole(f, role) {
  const found = options.roles.find(r => r.name === role) || options.roles[0];
  const taken = new Set([...options.roles.map(x => x.name), ...f.own.map(c => c.name())]);
  const stem = ({web: 'my_site', api: 'my_api', files: 'my_files', sql: 'my_database'}[found.kind] || `my_${found.name}`).slice(0, 36);
  let name = stem;
  for (let i = 0; taken.has(name) && i < 26; i++) name = `${stem}_${String.fromCharCode(97 + i)}`;
  const card = overlayCard({name, role: found.name, open: true}, f);
  f.own.push(card);
  f.showOwn();
  f.msg.className = '';
  f.msg.textContent = `${name} is added, based on ${found.name}: describe it, point it at what it works with, then Save (untick ${found.name} above if only yours should be used)`;
  card.el.scrollIntoView({behavior: 'smooth', block: 'center'});
}

// The `values` of a skillset: a property set for every role that has it. The model and its key are always shown, with what is
// inherited greyed in the empty field; the rest is folded away unless one is set.
function sharedValues(shared) {
  const inputs = shared.map(v => {
    const el = h('input', {type: 'text', 'aria-label': `shared value ${v.name}`, spellcheck: false, maxLength: 2000,
      placeholder: v.default ? `${v.default} (inherited)` : v.secret ? '@name' : 'as each role has it'});
    const hint = `${v.text}${v.secret ? ' · only @name' : ''}${v.kinds.length ? ` · ${v.kinds.join(', ')}` : ''}`;
    return {name: v.name, el, row: h('label', {class: 'row'}, h('span', {}, v.label), el, h('small', {}, hint))};
  });
  const first = inputs.filter(i => i.name === 'llm_model' || i.name === 'llm_key');
  const more = h('details', {}, h('summary', {}, 'More shared values'), ...inputs.filter(i => !first.includes(i)).map(i => i.row));
  const link = h('a', {href: 'setup'}, 'Setup page');
  let unknown = {};                                              // values of the file that no field here stands for: kept
  return {
    el: h('div', {class: 'c'}, h('h3', {}, 'Shared values'),
      h('p', {class: 'desc'}, 'Set for every role that has the property, over its own. A value, or @name for a value in .env (', link, '). Empty: inherited.'),
      ...first.map(i => i.row), more),
    set: values => {
      for (const i of inputs) i.el.value = shown(values[i.name]);
      unknown = Object.fromEntries(Object.entries(values).filter(([k]) => !inputs.some(i => i.name === k)));
      more.open = inputs.some(i => !first.includes(i) && i.el.value);
    },
    get: () => ({...unknown, ...Object.fromEntries(inputs.filter(i => i.el.value.trim()).map(i => [i.name, i.el.value.trim()]))}),
  };
}

// What an imported skillset points at: the addresses, databases and values a person should read before saving it.
function showReaches(f, lines) {
  if (!lines || !lines.length) return;
  f.report.replaceChildren(h('b', {}, 'Before you save, check what this skillset points at:'), h('ul', {}, ...lines.map(t => h('li', {}, t))));
  f.report.hidden = false;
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
    f.fill(sk, true);
    f.msg.className = '';
    f.msg.textContent = 'applied to the form: review it and Save';
    if (r.data.problems.length) { f.msg.className = 'e'; f.msg.textContent += ' · ' + r.data.problems.join(' · '); }
    showReaches(f, r.data.reaches);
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
  f.roles = pickList('Roles that may run', 'role', o.roles.map(r => ({
    name: r.name, description: r.description, tags: [[r.user ? `${r.kind} · yours` : r.kind, r.user ? 'user' : '']],
    acts: [h('button', {type: 'button', class: 'embedbtn', title: `add your own role to this skillset, based on ${r.name}`, onclick: () => addRole(f, r.name)}, '+ own'),
           h('button', {type: 'button', title: `everything about ${r.name}: when to use it and its rules`, onclick: () => showRole(r.name)}, 'details')]})));
  f.deny_roles = h('input', {type: 'text', placeholder: 'role, role (refused even if allowed above)'});
  f.own = [];                                                   // the roles this skillset defines: cards, see overlayCard
  f.ownList = h('div', {});
  const addApi = h('button', {type: 'button'}, 'Add an API');
  addApi.onclick = () => addRole(f, 'api_reader');
  const addFiles = h('button', {type: 'button'}, 'Add a file share');
  addFiles.onclick = () => addRole(f, 'file_reader');
  const addDatabase = h('button', {type: 'button'}, 'Add a database');
  addDatabase.onclick = () => addRole(f, 'sql');
  f.ownEl = h('div', {class: 'c ownbox'}, h('h3', {}, 'Roles in this skillset'),
    h('small', {}, 'Your own roles, each based on a standard one and never able to do more than it: add several for several APIs, databases or folders. They exist only for sessions under this skillset, are stored in its file and are allowed by it (the refused-roles list still refuses them). The "+ own" button on a role above adds one based on it.'),
    h('div', {class: 'btns'}, addApi, addDatabase, addFiles),
    f.ownList);
  f.showOwn = () => { f.ownList.replaceChildren(...f.own.map(c => c.el), ...(f.own.length ? [] : [h('small', {class: 'none'}, 'None yet.')])); };
  f.tools = pickList('Tools that may be called', 'tool', o.tool_info.map(t => ({
    name: t.name, description: t.description, tags: [[t.source, ''], ...(t.writes ? [['changes data', 'warn']] : [])]})));
  f.deny_tools = h('input', {type: 'text', placeholder: 'tool, tool (refused even if allowed above)'});
  f.credentials = allowList('Credentials handed down', o.credentials.map(c => ({value: c})), c => h('code', {}, c.value));
  f.values = sharedValues(o.shared);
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
    f.credentials.el, f.values.el,
    h('div', {class: 'nums'},
      row('Max depth', f.max_depth, 'levels of sub-agents below the root'),
      row('Max agents', f.max_agents, 'sub-agents for the whole request'),
      row('Max children', f.max_children, 'per spawn call'),
      row('Max tokens', f.max_tokens, 'per agent, its sub-agents counted as they report')),
    h('label', {}, 'Rules for the planner', f.text));

  f.views = [textView(f, 'json', 'JSON', 'application/json', 'json',
                      'The skillset as the JSON document that is stored (works/skillsets/<name>.json). Edit it and press Apply to form, or copy or download it.'),
             textView(f, 'md', 'Markdown', 'text/markdown', 'md',
                      'The same skillset as a Markdown document (a frontmatter block, then the rules for the planner). Edit it and press Apply to form, or copy or download it.')];
  const tabs = [{key: 'form', label: 'Form', el: rows}, ...f.views.map(v => ({key: v.key, label: v.label, el: v.el}))];
  for (const t of tabs) t.btn = h('button', {type: 'button', role: 'tab'}, t.label);
  f.show = async key => {
    for (const t of tabs) { t.btn.classList.toggle('on', t.key === key); t.el.hidden = t.key !== key; }
    const view = f.views.find(v => v.key === key);
    if (view && !view.dirty) await view.refresh();               // show what a save would write now
  };
  for (const t of tabs) t.btn.onclick = () => f.show(t.key);
  f.body = () => f.read();
  f.syncSave = () => { f.save.disabled = f.builtin || f.views.some(v => v.dirty); f.save.title = f.views.some(v => v.dirty) ? 'apply or undo your edits in the JSON or Markdown view first' : ''; };

  $('skform').replaceChildren(h('div', {class: 'tabs', role: 'tablist'}, ...tabs.map(t => t.btn)), ...tabs.map(t => t.el),
    h('div', {class: 'btns'}, f.save, f.dup, f.del, f.fresh, f.msg), f.report);

  const locked = on => {
    for (const el of [f.name, f.description, f.deny_roles, f.deny_tools, f.max_depth, f.max_agents, f.max_children, f.max_tokens, f.text]) el.disabled = on;
    f.roles.lock(on); f.tools.lock(on); f.credentials.lock(on);
    for (const b of f.ownEl.querySelectorAll('button, input, select, textarea')) b.disabled = on;
    for (const b of f.values.el.querySelectorAll('input')) b.disabled = on;
  };
  f.fill = sk => {                                              // sk: a skillset as the server gives it, or null for an empty form
    sk = sk || {name: '', description: '', roles: null, deny_roles: [], tools: null, deny_tools: [], credentials: null, text: ''};
    f.name.value = sk.name; f.description.value = sk.description || '';
    f.roles.set(sk.roles); f.deny_roles.value = (sk.deny_roles || []).join(', ');
    f.tools.set(sk.tools); f.deny_tools.value = (sk.deny_tools || []).join(', ');
    f.credentials.set(sk.credentials);
    f.own = (sk.overlays || []).map(d => overlayCard(d, f));
    f.showOwn();
    for (const k of ['max_depth', 'max_agents', 'max_children', 'max_tokens']) f[k].value = sk[k] == null ? '' : sk[k];
    f.text.value = sk.text || '';
    f.msg.className = 'e';
    f.msg.textContent = (sk.warnings || []).join(' · ');            // what it takes away from the roles it allows
    f.values.set(sk.values || {});
    f.report.hidden = true;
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
    max_children: numberOrNull(f.max_children), max_tokens: numberOrNull(f.max_tokens), overlays: f.own.map(c => c.read()),
    values: f.values.get(),
  });

  $('skform').onsubmit = async ev => {
    ev.preventDefault();
    const r = await saveSkillset(f.body());
    f.msg.textContent = r.ok ? '' : r.error;
    if (r.ok) {
      await loadSkillsets(); await edit(r.data.name, false);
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
    f.msg.className = ''; f.msg.textContent = `copied from ${sk.name}: give it a name and save`;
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

// What a save left to do: the secrets the roles need that .env does not have, and what that costs.
function showReport(f, r) {
  const items = [];
  for (const c of r.status || []) {
    const where = c.set ? 'in .env' : 'not in .env';
    items.push(h('li', {class: (c.required && !c.set) || !c.allowed ? 'e' : ''}, h('code', {}, `@${c.name}`), ` ${where}, used by ${c.roles.join(', ')}`, c.effect ? `; ${c.effect}.` : '.'));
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
      (r.data.problems.length ? ' · ' + r.data.problems.join(' · ') : '');
    if (r.data.problems.length) form.msg.className = 'e';
    showReaches(form, r.data.reaches);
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
  if (first) options = await getSkillsetOptions();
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
