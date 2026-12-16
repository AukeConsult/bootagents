// The Setup page: the values in .env that the roles and skillsets refer to as @name. The server says which names are used, by what,
// and whether each is secret (functions.setup). A secret's value goes in only: it is never sent back, so its field is empty after
// every save and a blank field keeps what is there. Only what was changed is sent, and the server writes all or nothing.
import {$, h} from './dom.js';
import {getSetup, saveSetup} from './api.js';

let inputs = [];             // [{name, input, start, remove}]
let added = null;            // {name, value}: the row that adds a new value

const say = (text, bad) => { $('setupmsg').className = bad ? 'e' : ''; $('setupmsg').textContent = text; };

function card(v) {
  const input = v.secret
    ? h('input', {type: 'password', autocomplete: 'new-password', maxLength: 4096, 'aria-label': `value of ${v.name}`,   // masked; 'new-password': the browser must not fill or save it
        placeholder: v.set ? 'it has a value: type to replace it' : 'new value'})
    : h('input', {type: 'text', 'aria-label': `value of ${v.name}`, value: v.value || '', maxLength: 4096, placeholder: 'not set', spellcheck: false});
  const remove = v.set ? h('input', {type: 'checkbox', 'aria-label': `remove ${v.name} from .env`}) : null;
  inputs.push({name: v.name, input, start: input.value, remove});
  return h('div', {class: 'c'},
    h('h3', {}, `@${v.name}`, v.secret && h('span', {class: 'tag'}, 'secret'), v.required && h('span', {class: 'tag root'}, 'required')),
    input,
    remove && h('label', {class: 'chk'}, remove, 'remove it on Save'),
    h('small', {}, `used by ${v.used_by.join(', ')}`),
    !v.set && v.required && h('p', {class: 'e'}, 'not set: what needs it cannot run'));
}

function addCard() {
  const name = h('input', {type: 'text', 'aria-label': 'name of a new value', maxLength: 64, placeholder: 'name, e.g. cheap_model', spellcheck: false});
  const value = h('input', {type: 'password', autocomplete: 'new-password', maxLength: 4096, 'aria-label': 'its value', placeholder: 'value'});
  added = {name, value};
  return h('div', {class: 'c'},
    h('h3', {}, 'Add a value'),
    h('p', {class: 'desc'}, 'A name a skill or a skillset is going to refer to. It is shown here once something does.'),
    name, value);
}

function show(data) {
  inputs = [];
  $('setupfile').textContent = data.file ? `saved in ${data.file}` : 'there is no .env yet: saving creates it';
  $('setuplist').replaceChildren(h('div', {class: 'g'}, ...data.names.map(card), addCard()));
}

function changes() {
  const values = {};
  for (const i of inputs) {
    if (i.remove && i.remove.checked) values[i.name] = null;
    else if (i.input.value.trim() && i.input.value !== i.start) values[i.name] = i.input.value.trim();
    else if (!i.input.value.trim() && i.start) values[i.name] = null;         // a plain value that was cleared
  }
  const name = added.name.value.trim().replace(/^@/, '');
  if (name && added.value.value.trim()) values[name] = added.value.value.trim();
  return values;
}

export async function loadSetup() {
  $('setupform').onsubmit = async ev => {
    ev.preventDefault();
    const values = changes();
    const names = Object.keys(values);
    if (!names.length) { say('nothing changed'); return; }
    const r = await saveSetup({values});
    if (!r.ok) { say(r.error, true); return; }              // (what was typed stays, to be corrected)
    show(r.data);                                           // (filled again: the masked fields are empty)
    say(`saved: ${names.join(', ')}`);
  };
  try { show(await getSetup()); say(''); } catch (err) { say(err.message, true); }
}
