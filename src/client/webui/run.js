// The Run page: one run of the current session, live: its input, the log as the agents work, a question to answer when an agent asks one,
// and the result with its tokens. `run?id=<task id>` opens a run; without an id it shows the newest run of the session. The page polls
// the monitor, like the Tasks page, and shows the same card (session.js).
import {$, h} from './dom.js';
import {getSession, getTasks} from './api.js';
import {groupSteps, fillCard, wireCards} from './session.js';
import {showSession} from './sessionview.js';

let card = null;
let wired = false;

export async function refreshRun() {
  const [doc, runs] = await Promise.all([getSession(), getTasks()]);
  const {groups, order} = groupSteps(doc.steps);
  const wanted = new URLSearchParams(location.search).get('id');
  const id = wanted || order[order.length - 1];
  const g = id && groups[id];
  const view = $('runview');
  if (!wired) { wireCards(view, refreshRun); wired = true; }

  $('runempty').hidden = !!g;
  $('runempty').textContent = wanted && !g ? 'This run is not in the current session (a newer session was started since). Its session is saved in works/sessions.' : 'There is no run yet. Start one from the Skillsets page.';
  $('runhead').hidden = !g;
  if (!g) { if (card) { card.remove(); card = null; } return; }

  const run = runs.find(r => r.id === id);
  const rules = doc.settings && doc.settings.skillset ? doc.settings.skillset.name : 'default';
  const state = g.result ? (g.result.ok ? 'completed' : 'failed') : (run ? run.state : 'running');
  $('runhead').replaceChildren(
    h('span', {class: 'd ' + (state === 'completed' ? 'up' : state === 'failed' ? 'down' : 'busy')}), h('b', {}, state),
    h('span', {}, ' · session ', h('b', {}, doc.name)),
    h('span', {}, ' · skillset ', h('a', {href: `skillsets?name=${encodeURIComponent(rules)}`}, rules)),
    h('span', {class: 'grow'}),
    h('button', {type: 'button', onclick: () => showSession(null, doc.name), title: 'read the session as Markdown or JSON, copy it or download it'}, 'view session'));
  document.title = `Agent monitor · Run · ${state}`;
  if (!card) { card = h('div', {class: 'c'}); view.prepend(card); }
  fillCard(card, g, run);
}
