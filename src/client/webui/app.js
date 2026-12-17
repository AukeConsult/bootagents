// Entry point of every page: mount the menu, then wire and poll what this page has (the Tasks page has the form and the
// session, the Agents page the process list, the Skills page the role definitions; all have the mode banner). The monitor is polled once a second.
import {$} from './dom.js';
import {getAgents, sendTask} from './api.js';
import {mountMenu} from './menu.js';
import {wireRoleLinks} from './roleview.js';
import {initAgents, updateAgents} from './agents.js';
import {initSendOptions, sendOptions} from './sendoptions.js';
import {initSession, refreshSession} from './session.js';
import {loadSkills} from './skills.js';
import {loadRoles} from './roles.js';
import {loadWorkers} from './workers.js';
import {loadSkillsets} from './skillsets.js';
import {loadSaved} from './saved.js';
import {loadSessions} from './sessions.js';
import {refreshRun} from './run.js';
import {refreshDebug} from './debug.js';
import {loadInterfaces} from './interfaces.js';
import {loadSetup} from './setup.js';
import {initMcp} from './mcp.js';
import {loadDocs} from './docs.js';

// Run fn now and then every `ms`, never two at once (a slow answer must not pile requests up); a failure is logged, not fatal.
function every(fn, ms) {
  let running = false;
  const tick = async () => {
    if (running) return;
    running = true;
    try { await fn(); } catch (err) { console.error(err); } finally { running = false; }
  };
  tick();
  setInterval(tick, ms);
}

mountMenu();
wireRoleLinks(document);                       // a role name in a log or the agent list opens its rules
initAgents();
every(async () => updateAgents(await getAgents()), 1000);

if ($('sendform')) {
  initSendOptions();
  $('sendform').onsubmit = async ev => {
    ev.preventDefault();
    const text = $('txt').value.trim(), who = $('who').value, msg = $('msg');
    msg.textContent = '';
    if (!text || !who) { msg.textContent = 'pick a running agent and write a task'; return; }
    const r = await sendTask(+who, text, sendOptions());
    if (r.ok) { $('txt').value = ''; $('chat').scrollTop = $('chat').scrollHeight; refreshSession(); } else msg.textContent = r.error;
  };
  $('txt').onkeydown = ev => {                       // Enter sends, Shift+Enter is a new line (not while an input method composes)
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); $('sendform').requestSubmit(); }
  };
}

if ($('skmine')) loadSkills();
if ($('setuplist')) loadSetup();                   // a form: read once and after a save, never polled over what is typed
if ($('mcpform')) initMcp();                       // asks a server only when the button is pressed
if ($('skills')) loadRoles();
if ($('workers')) loadWorkers();                  // the classes come from the code, so they are read once, not polled
if ($('skillsets')) every(loadSkillsets, 5000);       // the files can change on disk, so this page is read again now and then
if ($('sessionlist')) every(loadSessions, 3000);
if ($('savedskillsets')) every(loadSaved, 5000);
if ($('runview')) every(refreshRun, 1000);             // a run is live
if ($('debugview')) every(refreshDebug, 1000);         // records arrive as the agents work
if ($('doclist')) loadDocs();
if ($('interfaces')) loadInterfaces();             // the definitions are files, so they are read once, not polled

// The ruler between the Tasks page's main and right section: dragged (or moved with the arrow keys) it sizes the right
// section, and the browser remembers the width. A double click gives the default back.
function initSplitter() {
  const bar = $('splitter'), frames = bar.parentElement, side = frames.querySelector('aside'), KEY = 'bootagents.sideWidth';
  const set = width => frames.style.setProperty('--side', `${Math.round(Math.max(220, Math.min(width, innerWidth / 2)))}px`);
  const keep = () => { try { localStorage.setItem(KEY, side.offsetWidth); } catch (err) { /* storage may be off: not fatal */ } };
  let from = null, moved = false;                         // where the drag started: the pointer and the width
  try { const saved = Number(localStorage.getItem(KEY)); if (saved) set(saved); } catch (err) { /* the default */ }
  bar.onpointerdown = ev => {
    ev.preventDefault();
    from = {x: ev.clientX, width: side.offsetWidth}; moved = false;
    bar.setPointerCapture(ev.pointerId);
    bar.classList.add('dragging');
  };
  bar.onpointermove = ev => { if (from) { moved = true; set(from.width + from.x - ev.clientX); } };
  bar.onlostpointercapture = () => { bar.classList.remove('dragging'); from = null; if (moved) keep(); };
  bar.onkeydown = ev => {
    const step = {ArrowLeft: 20, ArrowRight: -20}[ev.key];
    if (step) { ev.preventDefault(); set(side.offsetWidth + step); keep(); }
  };
  bar.ondblclick = () => {
    frames.style.removeProperty('--side');
    try { localStorage.removeItem(KEY); } catch (err) { /* nothing was kept */ }
  };
}

if ($('splitter')) initSplitter();
if ($('doc')) {
  initSession();
  every(refreshSession, 1000);
}
