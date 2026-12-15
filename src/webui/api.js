// The monitor's JSON API: every endpoint the page uses is here. Paths are relative so the page works on whatever port the
// monitor got. Reads return the parsed JSON (and throw on a failure); writes return {ok, error, data}.

async function get(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: ${r.status}`);
  return r.json();
}

async function post(url, body) {
  const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const data = await r.json().catch(() => ({}));
  return {ok: r.ok, error: data.error || (r.ok ? '' : `${url}: ${r.status}`), data};
}

export const getAgents = () => get('api/agents');          // every agent process: registry entry + live status + input/output formats
export const getSkills = () => get('api/skills');          // every role of the skill catalog with its definition
export const getWorkers = () => get('api/workers');          // the worker implementations, each with the text that explains it
export const getInterfaces = () => get('api/interfaces');  // limits and metadata keys quoted on the Interfaces page
export const getSettings = () => get('api/settings');        // {service_id}: what the stack runs for (BOOTAGENTS_SERVICE_ID), or null
export const getTasks = () => get('api/tasks');            // the runs: {id, state, question, ...}
export const getSession = () => get('api/session');      // {name, file, steps: [input, log, result, context ...]}

export const sendTask = (port, text) => post('api/tasks', {port, text});
export const answerTask = (id, text) => post(`api/tasks/${encodeURIComponent(id)}/answer`, {text});
export const renameSession = name => post('api/session/name', {name});
export const newSession = name => post('api/session/new', name ? {name} : {});
