// The Workers page: the bare implementations (one class per kind of agent), each with the text it explains itself with.
// What a class is and which roles use it comes from the code (GET /api/workers), so it is fetched once.
import {$, h} from './dom.js';
import {getWorkers} from './api.js';

// What the class needs and accepts, and what it gets from the classes above it (functions.properties).
function propertyList(w) {
  const line = p => h('li', {}, h('code', {}, p.name === 'param' ? 'param.<name>' : p.name),
    h('span', {class: 'tag'}, p.group), p.shared && h('span', {class: 'tag', title: "a skillset's shared values may set it"}, 'shared'), p.needed && h('span', {class: 'tag root'}, 'needed'), p.one_of && h('span', {class: 'tag root'}, 'one of'),
    ` ${p.text}`, p.default && h('small', {}, ` · default: ${p.default}`), p.skillset !== 'fixed' && h('small', {}, ` · a skillset may ${p.skillset} it`));
  const classes = [...new Set(w.properties.map(p => p.from))];
  return h('details', {}, h('summary', {}, `Properties and credentials (${w.properties.length})`),
    ...classes.map(c => h('div', {}, h('b', {}, `from ${c}`), h('ul', {}, ...w.properties.filter(p => p.from === c).map(line)))));
}

function workerCard(w) {
  return h('div', {class: 'c'},
    h('h3', {}, w.cls.split(':')[1],
      h('a', {class: 'tag', href: `roles?kind=${encodeURIComponent(w.kind)}`, title: `show the ${w.roles.length} ${w.kind} roles on the Roles page`}, w.kind)),
    h('p', {class: 'desc'}, w.about),
    h('dl', {class: 'def'},
      h('dt', {}, 'Extends'), h('dd', {}, h('code', {}, w.base)),
      h('dt', {}, 'Class'), h('dd', {}, h('code', {}, w.cls)),
      h('dt', {}, 'Started as'), h('dd', {}, [h('code', {}, w.runnable), ` in the ${w.build} build`]),
      h('dt', {}, 'Roles'), h('dd', {}, w.roles.length ? w.roles.join(', ') : 'none yet')),
    propertyList(w));
}

export async function loadWorkers() {
  $('workers').replaceChildren(...(await getWorkers()).map(workerCard));
}
