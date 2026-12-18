// The agent side of the pages: the target <select> of the form, the LIVE/OFFLINE banner, the context-summary hint and the
// "Agent processes" list. Each part is only updated on the page that has it (the form and hint on Tasks, the list on Agents).
import {$, h} from './dom.js';
import {roleLink} from './roleview.js';

let agents = [];
const aboutOpen = new Set();   // ports whose "About" the user opened (the list is rebuilt every second)
let targetKey = '';          // which agents the <select> was built for; it is only rebuilt when they change

const topLevel = a => a.up && !a.parent_port;

function updateTargets() {
  if (!$('who')) return;
  const who = $('who'), targets = agents.filter(topLevel), key = targets.map(a => a.port + a.name).join();
  if (key !== targetKey) {
    targetKey = key;
    const current = who.value;
    who.replaceChildren(...targets.map(a => h('option', {value: a.port}, `${a.name} · ${a.kind || ''} · :${a.port}`)));
    if (targets.some(a => String(a.port) === current)) who.value = current;                     // keep the pick
    else { const lead = targets.find(a => a.name === 'lead'); if (lead) who.value = lead.port; }  // else the lead
  }
  const a = agents.find(x => String(x.port) === who.value);
  $('hint').textContent = a && a.input ? `Input: ${a.input} Output: ${a.output}` : '';
}

function updateBanner() {
  const mode = $('mode'), llm = agents.filter(a => topLevel(a) && a.kind !== 'plain' && typeof a.live === 'boolean');
  const off = llm.filter(a => !a.live);
  const show = (kind, text, title) => { mode.className = kind; mode.textContent = text; mode.title = title; };
  if (off.length) {                             // the header is narrow: what to do about it is in the tooltip
    show('off', 'OFFLINE stand-in: canned replies',
         `${off.map(a => a.name).join(', ')} reply with canned text, not real answers. Set LLM_KEY in .env and restart the server to use Claude.`);
  } else if (llm.length) {
    show('on', `LIVE Claude · ${llm[0].model}`, 'the agents answer with this model');
  } else {
    show('', '', '');
  }
}

function updateContextHint() {
  if (!$('dctx')) return;
  const on = agents.some(a => topLevel(a) && a.role === 'context');
  $('dctx').textContent = on
    ? 'context summaries: on (the context agent writes one after each step)'
    : 'context summaries: off (no context agent is running; bootagents-server starts one)';
}

function agentCard(a) {
  const dot = !a.up ? 'down' : a.active ? 'busy' : 'up';
  const kids = [h('h3', {}, h('span', {class: 'd ' + dot}), a.name, h('small', {}, a.kind || ''))];
  if ((a.credentials || []).length) {
    kids.push(h('small', {title: 'the names of the credentials this agent holds, never their values'},
                'credentials: ' + a.credentials.join(', '), h('br')));
  }
  if ((a.problems || []).length) {                      // what stops or limits this agent here (functions.requirements)
    kids.push(h('div', {class: a.ready === false ? 'e' : 'note', title: 'the agent refuses tasks while it is not ready'},
                a.ready === false ? 'not ready: ' : 'note: ', ...a.problems.flatMap(p => [p.replace(/^(error|warning): /, ''), h('br')])));
  }
  if (a.about) {
    kids.push(h('details', {dataset: {port: a.port}, open: aboutOpen.has(String(a.port))},
                h('summary', {}, 'About this agent'), h('p', {class: 'desc'}, a.about)));
  }
  kids.push(h('small', {}, a.up
    ? [`pid ${a.pid} · :${a.port} · up ${a.uptime_s}s · `, h('a', {href: `http://127.0.0.1:${a.port}/dashboard`}, 'detail')]
    : `:${a.port} · not responding`));
  if (a.up) {
    kids.push(
      h('div', {class: 'counts'}, 'active ', h('b', {}, a.active), ' · done ', h('b', {}, a.completed), ' · errors ', h('b', {}, a.errors)),
      h('table', {}, ...a.recent.slice(0, 6).map(r => h('tr', {},
        h('td', {}, r.id.slice(0, 6)),
        h('td', {}, r.input),
        h('td', {class: r.state === 'running' || r.state === 'input-required' ? 'r' : r.state === 'error' ? 'e' : ''}, r.state),
        h('td', {}, r.secs + 's')))),
      h('pre', {class: 'l'}, (a.logs || []).slice(-4).join('\n')));
  }
  return h('div', {class: 'c', style: {marginLeft: (a.depth || 0) * 28 + 'px'}}, ...kids);
}

// The live status of the agent processes, compact: one line per agent (sub-agents indented under the one that started them) with what
// it is working on and for how long. A busy agent is marked, so a run can be followed here. Empty text when no agent is up.
function statusRow(a) {
  const running = (a.recent || []).find(r => r.state === 'running' || r.state === 'input-required');
  const asking = running && running.state === 'input-required';
  const dot = !a.up ? 'down' : a.active ? 'busy' : 'up';
  const what = !a.up ? 'not responding' : running ? `${asking ? 'waiting for an answer' : 'working'} (${running.secs}s): ${running.input}` : 'idle';
  return h('div', {class: 'arow' + (a.active ? ' working' : ''), style: {marginLeft: (a.depth || 0) * 22 + 'px'}},
    h('span', {class: 'd ' + dot}), h('b', {}, roleLink(a.role || a.name, a.name)), h('small', {}, a.kind || ''),
    h('span', {class: 'what' + (asking ? ' r' : '')}, what),
    h('small', {class: 'cnt'}, `done ${a.completed || 0}` + (a.errors ? ` · errors ${a.errors}` : '') + ` · :${a.port}`));
}

function updateStatus() {
  const box = $('astatus');
  if (!box) return;
  const busy = agents.filter(a => a.active).length;
  box.replaceChildren(
    h('small', {}, agents.length ? `${agents.length} agent${agents.length === 1 ? '' : 's'} up, ${busy} busy` : 'no agent is running: start bootagents-server'),
    ...agents.map(statusRow));
}

export function initAgents() {
  if ($('g')) {
    $('g').addEventListener('toggle', ev => {             // toggle does not bubble; remember what the user opened
      const port = ev.target.dataset && ev.target.dataset.port;
      if (port) ev.target.open ? aboutOpen.add(port) : aboutOpen.delete(port);
    }, true);
  }
  if ($('who')) $('who').onchange = updateTargets;
}

export function updateAgents(list) {
  agents = list;
  updateTargets();
  updateBanner();
  updateContextHint();
  updateStatus();
  if ($('g')) $('g').replaceChildren(...agents.map(agentCard));
}
