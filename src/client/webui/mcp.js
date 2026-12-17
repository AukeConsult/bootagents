// The MCP page: ask a server what it offers, mark the tools agents may use and save it; open or delete the saved ones.
// Everything a server says is untrusted text, so it is put in the page as text only (dom.js).
import {$, h} from './dom.js';
import {inspectMcp, getMcpServers, getMcpServer, saveMcpServer, deleteMcpServer} from './api.js';

// What is on screen: a server as read or as saved. `saved` is the definition that was opened or just saved, if any; its
// tool texts and marks are what a new reading is compared with.
let shown = null, saved = null;

export function initMcp() {
  $('mcpform').onsubmit = ev => { ev.preventDefault(); read(); };
  listSaved();
}

async function read() {
  const button = $('mcpread'), msg = $('mcpmsg');
  const at = {url: $('mcpurl').value.trim(), auth_key: $('mcpkey').value.trim(), auth_header: $('mcpheader').value.trim()};
  button.disabled = true;
  msg.textContent = 'asking the server...';
  shown = null;
  $('mcpresult').replaceChildren();
  try {
    const r = await inspectMcp({url: at.url, key: at.auth_key, header: at.auth_header});
    msg.textContent = r.ok ? '' : r.error;
    if (!r.ok) return;
    if (saved && saved.url !== at.url) saved = null;            // another server than the one that was opened
    shown = fromReading(at, r.data);
    render();
  } catch (err) {
    console.error(err);
    msg.textContent = 'the monitor did not answer';
  } finally {
    button.disabled = false;
  }
}

// A reading as the page holds it. A tool keeps its mark only if the server still says the same about it.
function fromReading(at, d) {
  const before = saved ? saved.tools : {};
  const tools = d.tools.map(t => {
    const old = Object.hasOwn(before, t.name) ? before[t.name] : null;
    const same = old && stable([old.title, old.description, old.input_schema]) === stable([t.title, t.description, t.input_schema]);
    const note = !saved ? '' : !old ? 'new since it was saved' : same ? '' : 'changed since it was saved: mark it again';
    return {...t, access: same ? old.access : '', note};
  });
  const names = new Set(d.tools.map(t => t.name));
  return {...at, protocol: d.protocol, server: d.server, capabilities: d.capabilities, instructions: d.instructions,
    incomplete: d.incomplete, rejected: d.rejected, gone: Object.keys(before).filter(n => !names.has(n)), tools,
    name: saved ? saved.name : suggest(d.server.name), mode: saved ? saved.mode : 'client'};
}

function fromSaved(doc) {
  return {...doc, capabilities: null, instructions: '', incomplete: false, gone: [],
    tools: Object.entries(doc.tools).map(([name, t]) => ({name, ...t, note: ''}))};
}

const suggest = name => String(name || '').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 32);

// JSON with the keys in order, so that two equal descriptions compare equal whatever order a server writes them in.
const stable = v => JSON.stringify(v, (key, value) => value && typeof value === 'object' && !Array.isArray(value)
  ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : 1)) : value);

function render() {
  const d = shown;
  const name = d.server.title || d.server.name || '(no name)';
  const count = `${d.tools.length} ${d.tools.length === 1 ? 'tool' : 'tools'}`;
  $('mcpresult').replaceChildren(
    h('h2', {}, name),
    h('table', {class: 'roledef'},
      row('Version', d.server.version || '-'),
      row('MCP protocol', d.protocol || '-'),
      d.capabilities && row('Capabilities', d.capabilities.join(', ') || '-'),
      row('Tools', d.incomplete ? `${count} (the server has more, which were not read)` : count)),
    ...(d.instructions ? [h('h3', {}, 'Instructions'), h('pre', {class: 'rules'}, d.instructions)] : []),
    ...(d.rejected && d.rejected.length ? [h('p', {class: 'note'},
      `Left out, because the protocol does not allow how they are declared: ${d.rejected.join(', ')}`)] : []),
    ...(d.gone.length ? [h('p', {class: 'note'}, `No longer offered by the server: ${d.gone.join(', ')}`)] : []),
    savePanel(),
    ...d.tools.map(tool));
}

const row = (label, value) => h('tr', {}, h('th', {}, label), h('td', {}, value));

function savePanel() {
  const msg = h('span', {role: 'status'});
  const name = h('input', {type: 'text', id: 'mcpname', value: shown.name, oninput: () => { shown.name = name.value.trim(); }});
  const mode = h('select', {id: 'mcpmode', onchange: () => { shown.mode = mode.value; render(); }},
    h('option', {value: 'client'}, 'client: the agent calls the server'),
    h('option', {value: 'api'}, 'api: the Claude API calls it (read tools only)'));
  mode.value = shown.mode;
  const button = h('button', {type: 'button', onclick: async () => {
    button.disabled = true;
    msg.textContent = 'saving...';
    try {
      const r = await saveMcpServer(definition(), Boolean(saved) && saved.name === shown.name);
      msg.textContent = r.ok ? `saved as ${r.data.name}` : r.error;
      if (r.ok) {
        saved = r.data;
        shown.tools.forEach(t => { t.note = ''; });
        shown.gone = [];
        await listSaved();
      }
    } catch (err) {
      console.error(err);
      msg.textContent = 'the monitor did not answer';
    } finally {
      button.disabled = false;
    }
  }}, 'Save server');
  return h('div', {class: 'f'},
    h('h3', {}, 'Save this server'),
    h('p', {class: 'note'}, 'Mark below what each tool may be used for. A tool that is not marked is never offered to an agent. '
      + 'A tool marked write is called only after you have approved that call. What you see is what is kept. '
      + 'A role attaches the tools on the Skills page.'),
    h('label', {}, 'Name ', name),
    h('label', {}, 'Mode ', mode),
    h('div', {class: 'btns'}, button, ' ', msg));
}

function definition() {
  if (shown.mode === 'api') shown.tools.forEach(t => { if (t.access === 'write') t.access = ''; });
  return {name: shown.name, mode: shown.mode, url: shown.url, auth_key: shown.auth_key, auth_header: shown.auth_header,
    protocol: shown.protocol, server: shown.server,
    tools: Object.fromEntries(shown.tools.map(t => [t.name,
      {title: t.title, description: t.description, input_schema: t.input_schema, annotations: t.annotations, access: t.access}]))};
}

function tool(t) {
  const schema = t.input_schema, required = new Set(Array.isArray(schema.required) ? schema.required : []);
  const fields = Object.entries(schema.properties || {});
  const access = h('select', {'aria-label': `what ${t.name} may be used for`, onchange: () => { t.access = access.value; }},
    h('option', {value: ''}, 'not offered'),
    h('option', {value: 'read'}, 'read'),
    shown.mode !== 'api' && h('option', {value: 'write'}, 'write'));
  access.value = shown.mode === 'api' && t.access === 'write' ? '' : t.access || '';
  return h('section', {},
    h('h3', {}, h('code', {}, t.name), t.title && ` ${t.title}`, ' ', access),
    t.note && h('p', {class: 'note'}, h('b', {}, t.note)),
    // the server's own claim: it is not checked, so it is worded as one
    'readOnlyHint' in t.annotations &&
      h('small', {}, t.annotations.readOnlyHint ? 'the server says it only reads' : 'the server says it can change things'),
    h('p', {class: 'note'}, t.description || 'no description'),
    fields.length
      ? h('table', {class: 't'},
          h('tr', {}, h('th', {}, 'Argument'), h('th', {}, 'Type'), h('th', {}, 'Description')),
          ...fields.map(([name, f]) => h('tr', {},
            h('td', {}, h('code', {}, name), required.has(name) ? ' (required)' : ''),
            h('td', {}, typeOf(f)),
            h('td', {}, String((f && f.description) || '')))))
      : h('small', {}, 'no arguments'),
    h('details', {}, h('summary', {}, 'Schema'), h('pre', {class: 'rules'}, JSON.stringify(schema, null, 2))));
}

function typeOf(f) {
  if (!f || typeof f !== 'object') return 'any';
  if (Array.isArray(f.type)) return f.type.join(' or ');
  const choices = f.anyOf || f.oneOf;
  if (Array.isArray(choices)) return [...new Set(choices.map(typeOf))].join(' or ');
  if (f.type === 'array' && f.items && f.items.type) return `array of ${f.items.type}`;
  return String(f.type || (f.enum ? 'one of a list' : 'any'));
}

// ---------------------------------------------------------------- the saved servers

async function listSaved() {
  let rows;
  try { rows = await getMcpServers(); } catch (err) { console.error(err); return; }
  $('mcpsaved').replaceChildren(rows.length
    ? h('table', {class: 't'},
        h('tr', {}, h('th', {}, 'Saved server'), h('th', {}, 'Mode'), h('th', {}, 'Address'), h('th', {}, 'Tools offered'), h('th', {}, '')),
        ...rows.map(savedRow))
    : h('small', {}, 'No server is saved yet.'));
}

function savedRow(s) {
  return h('tr', {},
    h('td', {}, h('code', {}, s.name)),
    h('td', {}, s.mode || '-'),
    h('td', {}, s.error || s.url),
    h('td', {}, s.error ? '-' : `${s.read} read, ${s.write} write, of ${s.tools}`),
    h('td', {},
      !s.error && h('button', {type: 'button', onclick: () => open(s.name)}, 'Open'), ' ',
      h('button', {type: 'button', onclick: () => remove(s.name)}, 'Delete')));
}

async function open(name) {
  const msg = $('mcpmsg');
  try {
    saved = await getMcpServer(name);
  } catch (err) {
    console.error(err);
    msg.textContent = `${name} could not be opened`;
    return;
  }
  $('mcpurl').value = saved.url;
  $('mcpkey').value = saved.auth_key;
  $('mcpheader').value = saved.auth_header;
  msg.textContent = 'as saved; "Read server" compares it with what the server says now';
  shown = fromSaved(saved);
  render();
}

async function remove(name) {
  if (!confirm(`Delete the saved server ${name}?`)) return;
  const r = await deleteMcpServer(name);
  $('mcpmsg').textContent = r.ok ? '' : r.error;
  if (r.ok && saved && saved.name === name) { saved = null; shown = null; $('mcpresult').replaceChildren(); }
  await listSaved();
}
