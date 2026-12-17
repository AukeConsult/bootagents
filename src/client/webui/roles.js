// The Roles page: every agent role of the skill catalog (src/skills/*.md, and the files of the user) with what it takes, returns, may use and does.
// The definitions are files, so they are fetched once; the filter and the kind select only hide and show the cards.
import {$, h} from './dom.js';
import {getSkills, getSkillsets} from './api.js';

const cards = [];            // {el, kind, text} per role, in catalog order

const list = items => h('ul', {}, ...items.map(i => h('li', {}, ...i)));

// The <dt>/<dd> rows of a role; a row with no value is left out.
function rows(s) {
  const r = [];
  const add = (label, value) => { if (value && value.length !== 0) r.push(h('dt', {}, label), h('dd', {}, value)); };
  add('Runnable', h('code', {}, s.runnable));
  add('Input', s.input);
  add('Output', s.output);
  add('Returns', s.returns === 'json' && 'JSON, checked before it is sent');
  add('Result size', s.max_result_tokens ? `at most about ${s.max_result_tokens} tokens` : '');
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
               (s.search === 'site' ? 'searches the one site the task names; ' : s.search ? `may search the web (${s.search}); ` : 'cannot search; ') + `at most ${s.max_requests} requests per task; read only`);
  }
  if (s.kind === 'api' || s.kind === 'files') {
    add(s.kind === 'api' ? 'API' : 'Folder', s.endpoint ? [h('code', {}, s.endpoint), ' (read only)'] : 'not set up yet: give it an address or a role of a skillset');
    add('Operations', list(s.operations.map(o => [h('code', {}, o)])));
    if (s.kind === 'api') add('Authentication', s.auth);
    if (s.kind === 'files') add('Files', s.files.join(', '));
  }
  if (s.kind === 'sql') {
    add('Database', s.connection
      ? ['the connection string in .env as ', h('code', {}, `@${s.connection}`), h('small', {}, ' (SQLite; the value is never shown)')]
      : [h('code', {}, s.database), ' (SQLite)']);
    add('Table(s)', (s.table || []).length ? s.table.join(', ') : 'any table of the database');
    add('SQL tools', (s.sql_tools || []).length && list(s.sql_tools.map(n => [h('code', {}, n)])));
  }
  add('MCP tools', s.mcp && s.mcp.length && list(s.mcp.map(m => [h('code', {}, m.server), ' ' + m.tools.join(', ')])));
  add('Tools', s.tools.length && list(s.tools.map(t => [h('code', {}, t.name), ' ' + t.description])));
  add('Credentials', s.credentials.length && [s.credentials.join(', '), h('small', {}, ' (names only; never in a task or a model query)')]);
  add('Values', s.values.length && h('table', {class: 'roledef'}, h('tr', {}, h('th', {}, 'Property'), h('th', {}, 'Value'), h('th', {}, 'Set by')),
    ...s.values.map(v => h('tr', {}, h('td', {}, h('code', {}, v.name)),
      h('td', {}, v.value || '(not set)', v.ref && v.ref !== v.value && h('small', {}, ` from ${v.ref}`),
        v.secret && h('small', {class: v.set ? '' : 'e'}, v.set ? ' · in .env' : ' · not in .env')),
      h('td', {}, v.level)))));
  return r;
}

function skillCard(s) {
  return h('div', {class: 'c'},
    h('h3', {}, s.name, h('span', {class: 'tag', title: s.kind_label}, s.kind),
      s.user && h('span', {class: 'tag user', title: 'added by you, in works/skills'}, 'yours'),
      s.user && h('button', {type: 'button', onclick: () => { location.href = `skills?edit=${encodeURIComponent(s.name)}`; }}, 'edit'),
      !s.spawnable && h('span', {class: 'tag root', title: 'runs only as a top-level agent; a loop agent never starts it'}, 'top-level only')),
    h('p', {class: 'desc'}, s.description),
    h('dl', {class: 'def'}, ...rows(s)),
    h('details', {}, h('summary', {}, s.kind === 'plain' ? 'What it does' : 'Instructions'), h('pre', {class: 'l'}, s.instructions)));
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

// The roles with their values as they are under the chosen skillset ('' : no skillset).
async function show(under) {
  let skills;
  try { skills = await getSkills(under); } catch (err) { $('skcount').textContent = 'could not load the roles'; throw err; }
  cards.length = 0;
  for (const s of skills) {
    const text = [s.name, s.description, s.use_when, s.avoid_when, s.kind, ...s.tools.map(t => t.name), ...(s.mcp || []).map(m => m.server)].join(' ').toLowerCase();
    cards.push({el: skillCard(s), kind: s.kind, text});
  }
  $('skills').replaceChildren(...cards.map(c => c.el));
  const kinds = [...new Set(skills.map(s => s.kind))], kept = $('skkind').value;
  $('skkind').replaceChildren(h('option', {value: ''}, 'all kinds'), ...kinds.map(k => h('option', {value: k}, `${k} (${skills.filter(s => s.kind === k).length})`)));
  if (kinds.includes(kept)) $('skkind').value = kept;
  applyFilter();
}

export async function loadRoles() {
  const list = await getSkillsets().catch(() => []);
  $('skunder').replaceChildren(h('option', {value: ''}, 'values: no skillset'),
    ...list.filter(s => !s.builtin && !s.error).map(s => h('option', {value: s.name}, `values: ${s.name}`)));
  await show('');
  const kind = new URLSearchParams(location.search).get('kind');           // a link from the Workers page: /roles?kind=plain shows that kind
  if ([...$('skkind').options].some(o => o.value === kind)) $('skkind').value = kind;
  $('skfilter').oninput = $('skkind').onchange = applyFilter;
  $('skunder').onchange = () => show($('skunder').value);
  applyFilter();
}
