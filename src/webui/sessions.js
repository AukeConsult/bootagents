// The Sessions page: start a new session under a skillset (`?skillset=<name>` preselects one, which is how the Skillsets pages link here),
// and the list of saved sessions (works/sessions) to open and go on with. Opening or starting one makes it the current session and goes to
// the Tasks page, where the tasks are sent. A session that has tasks still running cannot be left (the server answers 409).
import {$, h} from './dom.js';
import {getSessions, openSession, newSession, getSkillsets} from './api.js';

let built = false;
let cards = [], filter = null, msg = null, skillSelect = null, nameInput = null, skillNames = '';

const when = at => at ? new Date(at * 1000).toLocaleString() : '';

function card(s) {
  if (s.error) return {el: h('div', {class: 'c'}, h('h3', {}, s.name, h('span', {class: 'tag root'}, 'cannot be opened')), h('p', {class: 'e'}, s.error)), text: s.name.toLowerCase()};
  const go = h('button', {type: 'button', title: s.current ? 'this is the current session: go on in it' : 'make it the current session and go to the Tasks page'}, s.current ? 'continue' : 'open and continue');
  go.onclick = async () => {
    msg.className = 'e'; msg.textContent = '';
    if (s.current) { location.href = './'; return; }
    go.disabled = true;
    const r = await openSession(s.name);
    go.disabled = false;
    if (r.ok) location.href = './'; else msg.textContent = r.error;
  };
  const el = h('div', {class: 'c'},
    h('h3', {}, s.name,
      s.current && h('span', {class: 'tag root', title: 'the session the Tasks page is working in'}, 'current'),
      h('span', {class: 'tag', title: 'the skillset the session runs under'}, s.skillset),
      s.unfinished > 0 && h('span', {class: 'tag warn', title: 'tasks without a result: they are still running, or were interrupted'}, `${s.unfinished} unfinished`),
      s.failed > 0 && h('span', {class: 'tag warn'}, `${s.failed} failed`)),
    h('small', {}, `${s.tasks} task${s.tasks === 1 ? '' : 's'} · last activity ${when(s.at)}` + (s.service_id ? ` · service ${s.service_id}` : '')),
    s.first && h('p', {class: 'desc', title: 'the first task'}, s.first),
    s.tasks > 1 && s.last && h('p', {class: 'desc', title: 'the latest task'}, '… ' + s.last),
    h('div', {class: 'btns'}, go, msg && h('span', {})));
  return {el, text: `${s.name} ${s.skillset} ${s.first} ${s.last}`.toLowerCase()};
}

// The "new session" form: an optional name, the skillset it runs under, and a button.
async function buildNew() {
  nameInput = h('input', {type: 'text', size: 28, maxLength: 80, placeholder: 'name (optional)', 'aria-label': 'name of the new session'});
  skillSelect = h('select', {'aria-label': 'the skillset of the new session'});
  const go = h('button', {type: 'button'}, 'Start session');
  const out = h('span', {class: 'e'});
  go.onclick = async () => {
    out.className = 'e'; out.textContent = '';
    go.disabled = true;
    const r = await newSession(nameInput.value.trim() || null, skillSelect.value);
    go.disabled = false;
    if (r.ok) location.href = './'; else out.textContent = r.error;
  };
  $('newsession').replaceChildren(
    h('div', {class: 'sendrow'}, h('label', {}, h('small', {}, 'skillset '), skillSelect), nameInput, go, out),
    h('small', {}, 'The new session starts empty; the saved sessions stay as they are. Make or change a skillset on the ', h('a', {href: 'skillsets'}, 'Skillsets'), ' page.'));
}

async function refreshSkillsets() {
  const names = (await getSkillsets()).filter(s => !s.error).map(s => s.name);
  if (names.join('\n') === skillNames) return;
  const keep = skillSelect.value || new URLSearchParams(location.search).get('skillset') || 'default';
  skillNames = names.join('\n');
  skillSelect.replaceChildren(...names.map(n => h('option', {value: n}, n)));
  skillSelect.value = names.includes(keep) ? keep : 'default';
}

function buildTools() {
  filter = h('input', {type: 'search', placeholder: 'filter the sessions', 'aria-label': 'filter the sessions'});
  filter.oninput = applyFilter;
  msg = h('span', {class: 'e'});
  $('sesstools').replaceChildren(filter, h('span', {class: 'grow'}), msg);
}

function applyFilter() {
  const q = filter.value.trim().toLowerCase();
  for (const c of cards) c.el.hidden = !!q && !c.text.includes(q);
}

export async function loadSessions() {
  if (!built) { built = true; buildTools(); await buildNew(); }
  await refreshSkillsets();
  const list = await getSessions();
  cards = list.map(card);
  $('sessionlist').replaceChildren(...cards.map(c => c.el));
  applyFilter();
  if (!list.length) $('sessionlist').replaceChildren(h('small', {}, 'No saved session yet.'));
}
