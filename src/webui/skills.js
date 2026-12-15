// The Skills page: every agent role of the skill catalog (src/skills/*.md) with what it takes, returns, may use and does.
// The definitions are files, so they are fetched once; the filter and the kind select only hide and show the cards.
import {$, h} from './dom.js';
import {getSkills, getWorkers} from './api.js';

const cards = [];            // {el, kind, text} per role, in catalog order

const list = items => h('ul', {}, ...items.map(i => h('li', {}, ...i)));

// The <dt>/<dd> rows of a role; a row with no value is left out.
function rows(s) {
  const r = [];
  const add = (label, value) => { if (value && value.length !== 0) r.push(h('dt', {}, label), h('dd', {}, value)); };
  add('Runnable', h('code', {}, s.runnable));
  add('Input', s.input);
  add('Output', s.output);
  add('Use when', s.use_when);
  add('Avoid when', s.avoid_when);
  add('Asks the user', s.asks_user);
  add('Handler', s.handler && h('code', {}, s.handler));
  if (s.kind === 'repeat') {
    add('Repeats', [`runs `, h('code', {}, s.worker), ', then ', h('code', {}, s.check),
                    ` to check it, up to ${s.max_rounds} times, until the check says it is done`]);
  }
  if (s.kind === 'web') {
    add('Web', `may read ${s.sites.includes('*') ? 'any public site' : s.sites.join(', ')}; ` +
               (s.search ? `may search the web (${s.search}); ` : 'cannot search; ') + `at most ${s.max_requests} requests per task; read only`);
  }
  if (s.kind === 'sql') {
    add('Database', [h('code', {}, s.database), ' (SQLite)']);
    add('Tables', list(s.tables.map(t => [h('b', {}, t.name), ` · may ${t.allow.join(', ')} · `,
      t.columns.map(c => `${c.name} (${c.type}${c.key ? ', key' : ''}${c.required ? ', required' : ''})`).join(', ')])));
  }
  add('Tools', s.tools.length && list(s.tools.map(t => [h('code', {}, t.name), ' ' + t.description])));
  add('Credentials', s.credentials.length && [s.credentials.join(', '), h('small', {}, ' (names only; never in a task or a model query)')]);
  return r;
}

function skillCard(s) {
  return h('div', {class: 'c'},
    h('h3', {}, s.name, h('span', {class: 'tag', title: s.kind_label}, s.kind),
      !s.spawnable && h('span', {class: 'tag root', title: 'runs only as a top-level agent; a loop agent never starts it'}, 'top-level only')),
    h('p', {class: 'desc'}, s.description),
    h('dl', {class: 'def'}, ...rows(s)),
    h('details', {}, h('summary', {}, s.kind === 'plain' ? 'What it does' : 'Instructions'), h('pre', {class: 'l'}, s.instructions)));
}

function workerCard(w) {
  const show = () => { $('skkind').value = w.kind; applyFilter(); $('skfilter').scrollIntoView({behavior: 'smooth', block: 'center'}); };
  return h('div', {class: 'c'},
    h('h3', {}, w.cls.split(':')[1],
      h('button', {class: 'tag', type: 'button', title: `show the ${w.roles.length} ${w.kind} roles below`, onclick: show}, w.kind)),
    h('p', {class: 'desc'}, w.about),
    h('dl', {class: 'def'},
      h('dt', {}, 'Extends'), h('dd', {}, h('code', {}, w.base)),
      h('dt', {}, 'Class'), h('dd', {}, h('code', {}, w.cls)),
      h('dt', {}, 'Started as'), h('dd', {}, [h('code', {}, w.runnable), ` in the ${w.build} build`]),
      h('dt', {}, 'Roles'), h('dd', {}, w.roles.length ? w.roles.join(', ') : 'none yet')));
}

export async function loadWorkers() {
  $('workers').replaceChildren(...(await getWorkers()).map(workerCard));
}

function applyFilter() {
  const words = $('skfilter').value.toLowerCase().split(/\s+/).filter(Boolean), kind = $('skkind').value;
  let shown = 0;
  for (const c of cards) {
    c.el.hidden = !((!kind || c.kind === kind) && words.every(w => c.text.includes(w)));
    if (!c.el.hidden) shown++;
  }
  $('skcount').textContent = `${shown} of ${cards.length} roles`;
}

export async function loadSkills() {
  let skills;
  try { skills = await getSkills(); } catch (err) { $('skcount').textContent = 'could not load the skills'; throw err; }
  for (const s of skills) {
    const text = [s.name, s.description, s.use_when, s.avoid_when, s.kind, ...s.tools.map(t => t.name)].join(' ').toLowerCase();
    cards.push({el: skillCard(s), kind: s.kind, text});
  }
  $('skills').replaceChildren(...cards.map(c => c.el));
  const kinds = [...new Set(skills.map(s => s.kind))];
  $('skkind').append(...kinds.map(k => h('option', {value: k}, `${k} (${skills.filter(s => s.kind === k).length})`)));
  $('skfilter').oninput = $('skkind').onchange = applyFilter;
  applyFilter();
}
