// The Skillsets page: a clean page to suggest, edit and run a skillset (the saved ones are listed on the Saved skillsets page, saved.js).
// A bar that stays in view names the skillset and holds Save, Use (a link to the Tasks page, which has the session), Duplicate and
// Delete; under it, a draft from a description, and the form in folding sections that each say what is set in them. Everything the form offers (roles, tools, credentials, limits) comes from the server, so only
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
        previewSkillset, importSkillset, draftSkillset, getSkillsetTools} from './api.js';

let options = null;          // what the form offers
let form = null;             // the form's parts, once built: {fields..., fill(sk), read()}
let loadedName = null;       // the skillset being edited, null for a new one
let knownNames = new Set();  // the names that are saved (the list)
let openSelect = null;       // the "open a saved skillset" select

const csv = text => text.split(',').map(s => s.trim()).filter(Boolean);

// what the marks of a role or a tool (from the server) read as
const MARKS = {network: ['network', ''], writes: ['changes data', 'warn'], setup: ['needs setup', '']};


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

// The roles and the tools the skillset allows, each in two parts. `field` stands in the form: a select (every one / only the
// ticked) and under it a badge for each one chosen. `panel` stands in the column beside the form: a search over a list with one
// row per item that says what it does, and the boxes that choose. A tick while "every one" or "what the ticked roles need" is
// selected turns the select to "only the ticked". get() is null for "every one".
// An item is {name, tags: [[text, class]], description, acts: [buttons], group, needs: [names it cannot work without],
// uses: [names in the other list, `other`], find}. Ticking an item ticks what it needs and uses; unticking one takes nothing
// along, and a chosen item says what it is then without. With `groups` ({code, name, folded}) the rows stand under headings,
// each of which folds its rows and ticks all of them. With `follows` there is a third choice, "what the ticked roles need":
// `follow(names)` says what it stands for (null: every one) and get() is 'roles'.
function pickList(label, noun, items, groups = [], other = null, follows = false) {
  const mode = h('select', {}, follows && h('option', {value: 'roles'}, 'what the ticked roles need'),
                 h('option', {value: 'all'}, `every ${noun}`), h('option', {value: 'some'}, 'only the ticked'));
  let was = 'all';                                              // the choice before this one
  let followed = null;                                          // what 'roles' stands for now
  let kept = [];                                                // the ticks "every one" put away
  let extra = [];                                               // badges of what is chosen elsewhere (the skillset's own roles)
  let locked = false;
  const search = h('input', {type: 'search', placeholder: `Find a ${noun}: name or what it does`, 'aria-label': `find a ${noun}`});
  const tickedOnly = h('input', {type: 'checkbox'});
  const tickedLabel = h('label', {class: 'chk'}, tickedOnly, 'show ticked only');
  const count = h('small', {'aria-live': 'polite'});
  const none = h('small', {class: 'none'}, `No ${noun} matches.`);
  const badges = h('div', {class: 'badges'});
  const rows = items.map(i => {
    const box = h('input', {type: 'checkbox', value: i.name});
    const note = (i.needs || []).length || (i.uses || []).length ? h('small', {class: 'picknote'}) : null;
    const el = h('div', {class: 'pickrow'},
      h('label', {}, box,
        h('span', {class: 'pickname'}, i.name), ' ',
        h('span', {class: 'picktags'}, ...i.tags.map(([text, more]) => h('span', {class: 'tag' + (more ? ` ${more}` : '')}, text))),
        h('span', {class: 'pickdesc'}, i.description), note),
      h('div', {class: 'pickacts'}, ...(i.acts || [])));
    return {box, el, note, item: i, text: [i.name, ...i.tags.map(t => t[0]), i.description, i.find].join(' ').toLowerCase()};
  });
  const byName = new Map(rows.map(r => [r.item.name, r]));
  const sections = groups.map(g => {
    const mine = rows.filter(r => r.item.group === g.code);
    if (!mine.length) return null;
    const all = h('input', {type: 'checkbox', 'aria-label': `tick all of ${g.name}`});
    const fold = h('button', {type: 'button', class: 'pickfold'}, g.name);
    const size = h('small', {});
    const body = h('div', {}, ...mine.map(r => r.el));
    const section = {rows: mine, all, fold, size, body, start: !!g.folded, folded: !!g.folded,
                     el: h('div', {class: 'pickgroup'}, h('div', {class: 'pickhead'}, all, fold, size), body)};
    fold.onclick = () => { section.folded = !section.body.hidden; filter(); };
    all.onchange = () => {                                      // what a search hides is left as it is
      const on = all.checked;                                   // read once: ticking redraws this box while the loop runs
      choose();
      for (const r of mine.filter(r => !r.el.hidden)) { r.box.checked = on; tickNeeded(r); }
      changed();
    };
    return section;
  }).filter(Boolean);
  const list = h('div', {class: 'picklist'}, ...(sections.length ? sections.map(s => s.el) : rows.map(r => r.el)), none);
  const inOrder = sections.length ? sections.flatMap(s => s.rows) : rows;
  const check = wanted => { for (const r of rows) r.box.checked = wanted(r); };
  const isFollowed = r => followed !== null && followed.includes(r.item.name);
  const choose = () => { if (mode.value !== 'some') { mode.value = 'some'; kept = []; } };
  const tickNeeded = r => {
    if (!r.box.checked) return;
    for (const name of r.item.needs || []) {
      const needed = byName.get(name);
      if (needed && !needed.box.checked) { needed.box.checked = true; tickNeeded(needed); }
    }
    if (other && r.item.uses) other.tick(r.item.uses);
  };
  let watcher = () => {};                                       // told after every change of what is ticked
  const unticked = names => mode.value !== 'some' ? [] : names.filter(n => byName.has(n) && !byName.get(n).box.checked);
  const problems = r => {                                       // what a chosen one is without
    if (mode.value !== 'some' || !r.box.checked) return [];
    const missing = unticked(r.item.needs || []), without = other ? other.unticked(r.item.uses || []) : [];
    return [missing.length && `will fail: ${missing.join(' and ')} is not ticked`,
            without.length && `without ${without.join(', ')}: not ticked under Tools`].filter(Boolean);
  };
  const noteLines = r => {
    const bad = problems(r), {needs = [], uses = []} = r.item;
    if (bad.length) return bad.map(t => h('span', {class: 'e'}, t));
    return [needs.length && h('span', {}, `needs ${needs.join(' and ')}`), uses.length && h('span', {}, `uses ${uses.join(', ')}`)].filter(Boolean);
  };
  const drawBadges = () => {
    const said = text => h('small', {}, text);
    if (mode.value === 'all') return badges.replaceChildren(said(`Every ${noun}. Tick one in the list to allow only some.`), ...extra);
    if (mode.value === 'roles' && followed === null) return badges.replaceChildren(said(`Every role is allowed, so every ${noun} is.`));
    const chosen = inOrder.filter(r => r.box.checked).map(r => {
      const bad = problems(r), name = r.item.name;
      const remove = mode.value === 'some' && !locked &&
        h('button', {type: 'button', 'aria-label': `remove ${name}`, title: 'remove', onclick: () => { r.box.checked = false; changed(); }}, '×');
      return h('span', {class: bad.length ? 'badge bad' : 'badge', title: bad.join(' · ') || r.item.description}, name, remove);
    });
    badges.replaceChildren(...chosen, ...extra, ...(chosen.length || extra.length ? [] : [said(`No ${noun} is chosen yet.`)]));
  };
  const summary = () => {
    const all = mode.value === 'all';
    count.textContent = all ? `all ${rows.length} allowed` : `${rows.filter(r => r.box.checked).length} of ${rows.length} ticked`;
    for (const r of rows.filter(r => r.note)) r.note.replaceChildren(...noteLines(r));
    for (const s of sections) {
      const ticked = s.rows.filter(r => r.box.checked).length;
      s.all.checked = ticked === s.rows.length;
      s.all.indeterminate = ticked > 0 && ticked < s.rows.length;
      s.size.textContent = all ? String(s.rows.length) : `${ticked} of ${s.rows.length}`;
    }
    drawBadges();
    watcher();
  };
  const filter = () => {                                        // not run by a tick: a row never vanishes under the pointer
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    const only = mode.value !== 'all' && tickedOnly.checked;
    for (const r of rows) r.el.hidden = (only && !r.box.checked) || !words.every(w => r.text.includes(w));
    for (const s of sections) {
      s.el.hidden = s.rows.every(r => r.el.hidden);
      s.body.hidden = s.folded && !words.length && !only;       // a search looks into a closed group too
      s.fold.setAttribute('aria-expanded', String(!s.body.hidden));
    }
    none.hidden = rows.some(r => !r.el.hidden);
  };
  const changed = () => { was = mode.value; tickedLabel.hidden = was === 'all'; summary(); };
  const unfold = () => { for (const s of sections) s.folded = s.start && !s.rows.some(r => r.box.checked); };
  mode.onchange = () => {
    if (mode.value === 'all') {
      if (was === 'some') kept = rows.filter(r => r.box.checked).map(r => r.item.name);
      check(() => false);
    } else if (mode.value === 'roles') check(isFollowed);
    else if (was === 'all') check(r => kept.includes(r.item.name));
    else if (followed === null) check(() => true);              // from "what the roles need", which was every one
    unfold();
    changed();
    filter();
  };
  search.oninput = tickedOnly.onchange = filter;
  search.onkeydown = ev => { if (ev.key === 'Enter') ev.preventDefault(); };      // Enter in the search must not save the skillset
  for (const r of rows) r.box.onchange = () => { choose(); tickNeeded(r); changed(); };
  changed();
  filter();
  return {
    field: h('div', {}, h('label', {class: 'row'}, h('span', {}, label), mode), badges),
    panel: h('div', {class: 'pick'}, h('div', {class: 'pickbar'}, search, tickedLabel, count), list),
    get: () => mode.value === 'roles' ? 'roles' : mode.value === 'all' ? null : rows.filter(r => r.box.checked).map(r => r.box.value),
    set: v => {
      mode.value = v === 'roles' ? 'roles' : v == null ? 'all' : 'some';
      check(v === 'roles' ? isFollowed : r => Array.isArray(v) && v.includes(r.item.name));
      kept = [];
      unfold();
      search.value = ''; tickedOnly.checked = false;
      changed();
      filter();
    },
    lock: on => { locked = on; mode.disabled = on; for (const b of [...rows.map(r => r.box), ...sections.map(s => s.all)]) b.disabled = on; drawBadges(); },
    tick: names => {                                            // what a role uses, ticked with it
      if (mode.value === 'all') kept = [...new Set([...kept, ...names])];
      else if (mode.value === 'some') for (const n of names) if (byName.has(n)) byName.get(n).box.checked = true;
      summary();
    },
    follow: names => { followed = names; if (mode.value === 'roles') check(isFollowed); summary(); },
    extra: els => { extra = els; drawBadges(); },
    state: () => mode.value === 'all' ? `every ${noun}`
      : mode.value === 'roles' ? `follows the roles: ${followed === null ? `every ${noun}` : followed.length}`
      : `${rows.filter(r => r.box.checked).length} of ${rows.length} ticked`,
    unticked,
    refresh: summary,
    watch: fn => { watcher = fn; },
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
    const group = role && options.catalog_groups.find(g => g.code === role.group);
    tag.textContent = ['custom', group && group.name, `based on ${base.value}`].filter(Boolean).join(' · ');
    title.textContent = name.value.trim() || '(no name yet)';
  };
  base.onchange = () => { build(); f.tools.tick((options.roles.find(r => r.name === base.value) || {}).tools || []); };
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
  f.tools.tick(found.tools);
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
  f.tools = pickList('Tools that may be called', 'tool', o.tool_info.map(t => ({
    name: t.name, description: t.description, group: t.group, tags: t.marks.map(m => MARKS[m])})), o.tool_groups, null, true);
  f.roles = pickList('Roles that may run', 'role', o.roles.map(r => ({
    name: r.name, description: r.description, group: r.group, needs: r.needs, uses: r.tools, find: r.kind,
    tags: [...(r.user ? [['custom', 'user']] : []), ...r.marks.map(m => MARKS[m])],
    acts: [h('button', {type: 'button', class: 'embedbtn', title: `add your own role to this skillset, based on ${r.name}`, onclick: () => { f.openRoles(); addRole(f, r.name); }}, '+ own'),
           h('button', {type: 'button', title: `everything about ${r.name}: when to use it and its rules`, onclick: () => showRole(r.name)}, 'details')]})), o.catalog_groups, f.tools);
  f.tools.watch(f.roles.refresh);
  f.deny_roles = h('input', {type: 'text', placeholder: 'role, role (refused even if allowed above)'});
  f.own = [];                                                   // the roles this skillset defines: cards, see overlayCard
  f.ownList = h('div', {});
  f.ownEl = h('div', {class: 'c ownbox'}, h('h3', {}, 'Roles in this skillset'),
    h('small', {}, 'Your own roles, each based on a standard one and never able to do more than it: add several for several APIs, databases or folders. They exist only for sessions under this skillset, are stored in its file and are allowed by it (the refused-roles list still refuses them). To add one, tick a role and press "+ own" on its row in the Roles list.'),
    f.ownList);
  f.showOwn = () => { f.ownList.replaceChildren(...f.own.map(c => c.el), ...(f.own.length ? [] : [h('small', {class: 'none'}, 'None yet.')])); };
  f.deny_tools = h('input', {type: 'text', placeholder: 'tool, tool (refused even if allowed above)'});
  f.credentials = allowList('Credentials handed down', o.credentials.map(c => ({value: c})), c => h('code', {}, c.value));
  f.values = sharedValues(o.shared);
  f.max_depth = number(0, o.limits.max_depth, `${o.limits.max_depth} (standard)`);
  f.max_agents = number(0, o.limits.max_agents, `${o.limits.max_agents} (standard)`);
  f.max_children = number(0, o.limits.max_children, `${o.limits.max_children} (standard)`);
  f.max_tokens = number(o.limits.max_tokens[0], o.limits.max_tokens[1], 'no limit');
  f.text = h('textarea', {rows: 5, maxLength: o.text_chars, placeholder: 'Rules for the agents, added to the planner\'s prompt: for example "Research only. Cite a source for every claim."'});
  f.msg = h('span', {class: 'e', role: 'status'});
  f.report = h('div', {class: 'report', hidden: true});
  f.save = h('button', {type: 'submit'}, 'Save');
  f.save.setAttribute('form', 'skform');                        // it stands in the bar, outside the form
  f.use = h('a', {class: 'btn'}, 'Use');
  f.dup = h('button', {type: 'button'}, 'Duplicate');
  f.del = h('button', {type: 'button'}, 'Delete');
  f.more = h('details', {class: 'more'},
    h('summary', {'aria-label': 'more actions', title: 'duplicate or delete'}, '\u22ef'), h('div', {}, f.dup, f.del));
  document.addEventListener('click', ev => { if (ev.target.tagName === 'BUTTON' || !f.more.contains(ev.target)) f.more.open = false; });
  f.title = h('strong', {class: 'skname'});
  f.state = h('span', {class: 'tag'});
  $('skbar').replaceChildren(h('div', {class: 'skhead'}, f.title, f.state, h('span', {class: 'grow'}), f.save, f.use, f.more),
                             h('div', {class: 'skmsg'}, f.msg), f.report);

  const row = (label, el, hint) => h('label', {class: 'row'}, h('span', {}, label), el, hint && h('small', {}, hint));
  const basics = section('Basics', true,
    row('Name', f.name, 'a file name: letters, digits, spaces, . - _'),
    row('Description', f.description),
    h('label', {}, 'Rules for the planner', f.text));
  const roles = section('Roles', true, f.roles.field, f.ownEl);
  const tools = section('Tools', false, f.tools.field);
  const advanced = section('Advanced', false,
    row('Refused roles', f.deny_roles), row('Refused tools', f.deny_tools),
    f.credentials.el, f.values.el,
    h('div', {class: 'nums'},
      row('Max depth', f.max_depth, 'levels of sub-agents below the root'),
      row('Max agents', f.max_agents, 'sub-agents for the whole request'),
      row('Max children', f.max_children, 'per spawn call'),
      row('Max tokens', f.max_tokens, 'per agent, its sub-agents counted as they report')));
  const rows = h('div', {}, basics.el, roles.el, tools.el, advanced.el);

  // ---- the column beside the form: what there is to choose from, roles or tools
  const picks = [{key: 'roles', label: 'Roles', list: f.roles}, {key: 'tools', label: 'Tools', list: f.tools}];
  for (const p of picks) p.btn = h('button', {type: 'button', role: 'tab', onclick: () => showPick(p.key)}, p.label);
  const showPick = key => { for (const p of picks) { p.btn.classList.toggle('on', p.key === key); p.list.panel.hidden = p.key !== key; } };
  $('skpick').replaceChildren(h('div', {class: 'tabs', role: 'tablist'}, ...picks.map(p => p.btn)), ...picks.map(p => p.list.panel));
  for (const type of ['click', 'focusin']) {                    // working on one part of the form brings up its list
    roles.el.addEventListener(type, () => showPick('roles'));
    tools.el.addEventListener(type, () => showPick('tools'));
  }
  showPick('roles');
  f.openRoles = () => { roles.el.open = true; f.show('form'); };

  f.views = [textView(f, 'json', 'JSON', 'application/json', 'json',
                      'The skillset as the JSON document that is stored (works/skillsets/<name>.json). Edit it and press Apply to form, or copy or download it.'),
             textView(f, 'md', 'Markdown', 'text/markdown', 'md',
                      'The same skillset as a Markdown document (a frontmatter block, then the rules for the planner). Edit it and press Apply to form, or copy or download it.')];
  const tabs = [{key: 'form', label: 'Form', el: rows}, ...f.views.map(v => ({key: v.key, label: v.label, el: v.el}))];
  for (const t of tabs) t.btn = h('button', {type: 'button', role: 'tab'}, t.label);
  f.show = async key => {
    for (const t of tabs) { t.btn.classList.toggle('on', t.key === key); t.el.hidden = t.key !== key; }
    $('skpick').classList.toggle('away', key !== 'form');       // a tick would not show in a document view
    const view = f.views.find(v => v.key === key);
    if (view && !view.dirty) await view.refresh();               // show what a save would write now
  };
  for (const t of tabs) t.btn.onclick = () => f.show(t.key);
  f.body = () => f.read();
  f.syncSave = () => { f.save.disabled = f.builtin || f.views.some(v => v.dirty); f.save.title = f.views.some(v => v.dirty) ? 'apply or undo your edits in the JSON or Markdown view first' : ''; };

  $('skform').replaceChildren(h('div', {class: 'tabs', role: 'tablist'}, ...tabs.map(t => t.btn)), ...tabs.map(t => t.el));

  // ---- what the bar and the headings of the sections say, after every change
  const short = t => t.length > 70 ? `${t.slice(0, 68)}\u2026` : t;
  f.snapshot = () => JSON.stringify(f.read());
  f.blank = () => !loadedName && !f.unsaved && !f.builtin && f.snapshot() === f.clean;      // a new form nobody has touched
  f.saved = () => !!loadedName && !f.builtin && !f.unsaved && f.snapshot() === f.clean;
  f.refresh = () => {
    const changed = f.snapshot() !== f.clean;
    const saved = !!loadedName && !changed && !f.unsaved;     // unsaved: a draft, an import or a change filled in
    f.title.textContent = f.name.value.trim() || 'New skillset';
    f.state.textContent = f.builtin ? 'built in, read only' : saved ? 'saved' : changed || f.unsaved || loadedName ? 'not saved' : 'new';
    f.state.className = f.state.textContent === 'not saved' ? 'tag warn' : 'tag';
    if (saved) f.use.href = `./?skillset=${encodeURIComponent(loadedName)}`; else f.use.removeAttribute('href');
    f.use.title = saved ? 'open the Tasks page with this skillset picked for the session' : 'save it first: a session uses the saved file';
    if (f.report.dataset.saved) f.report.hidden = changed;      // what a save reported is stale after a change
    const go = $('skgo');
    if (go && !go.disabled) go.textContent = f.blank() ? 'Suggest a skillset' : 'Update the skillset';
    basics.sum.textContent = [short(f.description.value.trim()) || 'no description', f.text.value.trim() && 'rules set'].filter(Boolean).join(' \u00b7 ');
    f.roles.extra(f.own.map(card => h('button', {type: 'button', class: 'badge own', title: 'your own role: show it',
      onclick: () => { card.el.open = true; card.el.scrollIntoView({behavior: 'smooth', block: 'center'}); }}, card.name() || '(no name yet)')));
    roles.sum.textContent = [f.roles.state(), f.own.length && `${f.own.length} of your own`].filter(Boolean).join(' \u00b7 ');
    tools.sum.textContent = f.tools.state();
    const limits = [f.max_depth, f.max_agents, f.max_children, f.max_tokens].filter(el => el.value !== '').length;
    advanced.sum.textContent = [f.deny_roles.value.trim() && 'refused roles', f.deny_tools.value.trim() && 'refused tools',
      f.credentials.get() && 'only some credentials', Object.keys(f.values.get()).length && 'shared values',
      limits && `${limits} limit${limits > 1 ? 's' : ''}`].filter(Boolean).join(' \u00b7 ') || 'nothing set';
  };

  // ---- "what the ticked roles need": the server says what that is (its own roles and shared values can add to it)
  const needed = async sk => {                                  // names, null for every tool, undefined when it could not say
    if (sk.roles === null) return null;
    const r = await getSkillsetTools({...sk, name: sk.name || 'draft', tools: null});
    return r.ok ? r.data.tools : undefined;
  };
  let asked = '', timer = 0;                                    // asked: what the last question was about
  const follow = async () => {
    const sk = f.read();
    const key = JSON.stringify([sk.roles, sk.overlays, sk.values]);
    if (key === asked) return;
    asked = key;
    const names = await needed(sk);
    if (key !== asked || names === undefined) return;           // changed meanwhile: that question is on its way
    f.tools.follow(names);
    f.refresh();
  };
  // a stored list that is just what its roles need is shown as following them
  const recognize = async () => {
    const sk = f.read(), was = JSON.stringify(sk);
    if (!Array.isArray(sk.tools) || sk.roles === null) return;
    const names = await needed(sk);
    if (!names || f.snapshot() !== was || names.join() !== [...sk.tools].sort().join()) return;
    const untouched = f.clean === was;
    f.tools.follow(names);
    f.tools.set('roles');
    if (untouched) f.clean = f.snapshot();
    f.refresh();
  };
  f.changed = () => { f.refresh(); clearTimeout(timer); timer = setTimeout(follow, 150); };
  for (const el of [$('skform'), $('skpick')]) for (const type of ['input', 'change', 'click']) el.addEventListener(type, () => f.changed());
  new ResizeObserver(() => document.documentElement.style.setProperty('--skbar', `${$('skbar').offsetHeight}px`)).observe($('skbar'));
  $('skform').addEventListener('invalid', () => { advanced.el.open = true; }, true);   // a limit out of range must be seen

  const locked = on => {
    for (const el of [f.name, f.description, f.deny_roles, f.deny_tools, f.max_depth, f.max_agents, f.max_children, f.max_tokens, f.text]) el.disabled = on;
    f.roles.lock(on); f.tools.lock(on); f.credentials.lock(on);
    for (const b of f.ownEl.querySelectorAll('button, input, select, textarea')) b.disabled = on;
    for (const b of f.values.el.querySelectorAll('input')) b.disabled = on;
  };
  f.fill = (sk, unsaved = false) => {                           // sk: a skillset as the server gives it, or null for an empty form
    sk = sk || {name: '', description: '', roles: null, deny_roles: [], tools: null, deny_tools: [], credentials: null, text: ''};
    f.name.value = sk.name; f.description.value = sk.description || '';
    f.roles.set(sk.roles); f.deny_roles.value = (sk.deny_roles || []).join(', ');
    f.tools.set(sk.tools == null && sk.roles == null ? 'roles' : sk.tools); f.deny_tools.value = (sk.deny_tools || []).join(', ');
    f.credentials.set(sk.credentials);
    f.own = (sk.overlays || []).map(d => overlayCard(d, f));
    f.showOwn();
    for (const k of ['max_depth', 'max_agents', 'max_children', 'max_tokens']) f[k].value = sk[k] == null ? '' : sk[k];
    f.text.value = sk.text || '';
    f.msg.className = 'e';
    f.msg.textContent = '';
    f.values.set(sk.values || {});
    delete f.report.dataset.saved;
    const warnings = sk.warnings || [];                             // what it takes away from the roles it allows
    f.report.replaceChildren(h('b', {}, 'What it takes away from the roles it allows:'), h('ul', {}, ...warnings.map(w => h('li', {class: 'e'}, w))));
    f.report.hidden = !warnings.length;
    const exists = knownNames.has(sk.name);
    loadedName = exists ? sk.name : null;
    history.replaceState(null, '', exists ? `skillsets?name=${encodeURIComponent(sk.name)}` : 'skillsets');
    f.builtin = !!sk.builtin;
    locked(f.builtin);
    for (const v of f.views) { v.dirty = false; v.shown = ''; }
    f.syncSave();
    f.save.hidden = f.builtin;
    f.del.hidden = !exists || f.builtin;
    f.dup.hidden = !sk.name;
    f.more.hidden = f.del.hidden && f.dup.hidden;
    f.show('form');
    f.unsaved = unsaved;
    f.clean = f.snapshot();
    asked = '';
    if (sk.roles == null) f.tools.follow(null);
    f.changed();
    return recognize();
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
    if (!f.name.value.trim()) {
      f.msg.className = 'e'; f.msg.textContent = 'give the skillset a name';
      f.show('form'); basics.el.open = true; f.name.focus();
      return;
    }
    const r = await saveSkillset(f.body());
    f.msg.textContent = r.ok ? '' : r.error;
    if (r.ok) {
      await loadSkillsets(); await edit(r.data.name);
      showReport(f, r.data);
    }
    else f.msg.className = 'e';
  };
  f.dup.onclick = () => {                                       // the same rules under a new name, still unsaved
    const sk = f.read();
    f.fill({...sk, name: ''}, true);
    basics.el.open = true;
    f.name.focus();
    f.msg.className = ''; f.msg.textContent = `copied from ${sk.name}: give it a name and save`;
  };
  f.del.onclick = async () => {
    if (!loadedName || !confirm(`Delete the skillset ${loadedName}? Sessions that used it keep their snapshot.`)) return;
    const r = await deleteSkillset(loadedName);
    f.msg.className = 'e'; f.msg.textContent = r.ok ? '' : r.error;
    if (r.ok) { await loadSkillsets(); f.fill(null); }
  };
  f.fresh = () => { f.fill(null); basics.el.open = roles.el.open = true; tools.el.open = advanced.el.open = false; showPick('roles'); f.name.focus(); };
  return f;
}

// A part of the form that folds, with what is set in it on its heading.
function section(title, open, ...body) {
  const sum = h('small', {class: 'foldsum'});
  return {el: h('details', {class: 'fold', open}, h('summary', {}, title, sum), ...body), sum};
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
  f.report.dataset.saved = 'yes';
  f.report.hidden = false;
}

async function edit(name) {
  const r = await getSkillset(name).catch(err => { form.msg.className = 'e'; form.msg.textContent = String(err.message); return null; });
  if (r) await form.fill(r);
}

// The description box. For a new, untouched form the model drafts a skillset from the description. Otherwise it changes the
// skillset in the form as the description says: one that was saved and unchanged is saved again with the change, and Undo puts
// back what was there; any other is left in the form for Save.
function buildDraft() {
  const area = h('textarea', {rows: 4, maxLength: 2000, 'aria-label': 'what the skillset is for, or what should change',
    placeholder: 'What is the skillset for, or what should change? For example: "add web search", or "never change any data".'});
  const go = h('button', {type: 'button', id: 'skgo'}, 'Suggest a skillset');
  const status = h('span', {class: 'e', role: 'status'});
  const out = h('div', {class: 'report', hidden: true});
  const say = (text, bad) => { status.className = bad ? 'e' : ''; status.textContent = text; };
  const report = (title, d, ...more) => {
    const list = (heading, texts, bad) => texts && texts.length && h('div', {}, h('b', {}, heading), h('ul', {class: bad ? 'e' : ''}, ...texts.map(t => h('li', {}, t))));
    const rest = [list('Worth checking', d.warnings), list('Changed from the model\'s answer', d.notes)].filter(Boolean);
    out.replaceChildren(...[h('b', {}, title), d.explanation && h('p', {}, d.explanation), list('Changed', d.changes),
      list('Cannot be saved yet', d.problems, true), rest.length && h('details', {}, h('summary', {}, 'Details'), ...rest), ...more].filter(Boolean));
    out.hidden = false;
  };

  const suggest = async () => {
    const r = await draftSkillset(area.value);
    if (!r.ok) return say(r.error, true);
    const d = r.data;
    say('');
    form.fill(d.skillset, true);
    form.msg.className = ''; form.msg.textContent = 'a draft: not saved yet. Read it, change what you want, then Save';
    report(d.source === 'model' ? 'Draft from the model, loaded in the form below.' : 'Draft from the offline stand-in (no API key), loaded in the form below.', d);
  };

  const change = async () => {
    const before = form.read(), was = form.snapshot(), saved = form.saved(), builtin = form.builtin;
    const r = await draftSkillset(area.value, builtin ? {...before, name: ''} : before);      // a copy of default gets its own name
    if (!r.ok) return say(r.error, true);
    if (form.snapshot() !== was) return say('the skillset was changed while the model worked: ask again', true);
    const d = r.data;
    say('');
    if (!d.changes.length) return report('Nothing was changed.', d);
    const next = d.skillset;
    // what throws much away is not written to the file by itself: the person presses Save
    const none = v => Array.isArray(v) && !v.length;
    const drastic = (before.overlays.length > next.overlays.length) || (Object.keys(before.values).length > Object.keys(next.values).length)
      || (none(next.roles) && !none(before.roles) && !next.overlays.length);
    let stored = saved && !d.problems.length && !drastic;
    if (stored) {
      const s = await saveSkillset(next);
      if (!s.ok) { stored = false; say(s.error, true); }
    }
    if (stored) { await loadSkillsets(); await edit(next.name); }
    else await form.fill(next, true);
    const after = form.snapshot();
    const undo = h('button', {type: 'button'}, 'Undo');
    undo.onclick = async () => {                                 // only what this did, never what came after
      if (form.snapshot() !== after) return say('it was changed since: Undo would drop that', true);
      if (stored) {
        const s = await saveSkillset(before);
        if (!s.ok) return say(s.error, true);
        await edit(before.name);
      } else await form.fill(before, !saved);
      out.hidden = true;
      say('undone');
    };
    report(stored ? `${next.name} is updated and saved.`
           : builtin ? 'The built-in skillset is read only: this is a copy. Press Save to keep it.' : 'Updated in the form. Press Save to keep it.',
           d, h('div', {class: 'btns'}, undo));
  };

  go.onclick = async () => {
    if (!area.value.trim()) return say('describe what the skillset is for, or what should change', true);
    go.disabled = true; say('asking the model... (this can take half a minute)'); out.hidden = true;
    try { await (form.blank() ? suggest() : change()); }
    finally { go.disabled = false; form.refresh(); }
  };
  $('skdraftbody').replaceChildren(area, h('div', {class: 'btns'}, go, status), out);
}

// The toolbar: open a saved skillset, start a new one, import a file.
function buildTools() {
  openSelect = h('select', {'aria-label': 'open a saved skillset', title: 'open a saved skillset in the editor below'});
  openSelect.onchange = () => { if (openSelect.value) edit(openSelect.value); };
  const fresh = h('button', {type: 'button'}, 'New skillset');
  fresh.onclick = () => { form.fresh(); openSelect.value = ''; };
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
    form.fill(r.data.skillset, true);
    form.msg.className = ''; form.msg.textContent = `read from ${chosen.name} (${r.data.format}): not saved yet` +
      (r.data.problems.length ? ' · ' + r.data.problems.join(' · ') : '');
    if (r.data.problems.length) form.msg.className = 'e';
    showReaches(form, r.data.reaches);
    msg.textContent = '';
  };
  $('sktools').replaceChildren(h('label', {}, h('small', {}, 'Open '), openSelect), fresh, imp, file, msg);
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
    if (wanted && knownNames.has(wanted)) await edit(wanted); else form.fill(null);
  }
  const mine = loadedName || '';
  if (openSelect.dataset.names !== names.join('\n')) {                    // only rebuilt when the files changed (the page is read again now and then)
    openSelect.dataset.names = names.join('\n');
    openSelect.replaceChildren(h('option', {value: ''}, 'a saved skillset...'), ...names.map(n => h('option', {value: n}, n)));
  }
  if (document.activeElement !== openSelect) openSelect.value = names.includes(mine) ? mine : '';
}
