// Entry point of every page: mount the menu, then wire and poll what this page has (the Tasks page has the form and the
// session, the Agents page the process list, the Skills page the role definitions; all have the mode banner). The monitor is polled once a second.
import {$} from './dom.js';
import {getAgents, sendTask} from './api.js';
import {mountMenu} from './menu.js';
import {initAgents, updateAgents} from './agents.js';
import {initSession, refreshSession} from './session.js';
import {loadSkills, loadWorkers} from './skills.js';
import {loadInterfaces} from './interfaces.js';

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
initAgents();
every(async () => updateAgents(await getAgents()), 1000);

if ($('sendform')) {
  $('sendform').onsubmit = async ev => {
    ev.preventDefault();
    const text = $('txt').value.trim(), who = $('who').value, msg = $('msg');
    msg.textContent = '';
    if (!text || !who) { msg.textContent = 'pick a running agent and write a task'; return; }
    const r = await sendTask(+who, text);
    if (r.ok) { $('txt').value = ''; refreshSession(); } else msg.textContent = r.error;
  };
}

if ($('skills')) { loadWorkers(); loadSkills(); }
if ($('interfaces')) loadInterfaces();             // the definitions are files, so they are read once, not polled

if ($('doc')) {
  initSession();
  every(refreshSession, 1000);
}
