// The Workers page: the bare implementations (one class per kind of agent), each with the text it explains itself with.
// What a class is and which roles use it comes from the code (GET /api/workers), so it is fetched once.
import {$, h} from './dom.js';
import {getWorkers} from './api.js';

function workerCard(w) {
  return h('div', {class: 'c'},
    h('h3', {}, w.cls.split(':')[1],
      h('a', {class: 'tag', href: `roles?kind=${encodeURIComponent(w.kind)}`, title: `show the ${w.roles.length} ${w.kind} roles on the Roles page`}, w.kind)),
    h('p', {class: 'desc'}, w.about),
    h('dl', {class: 'def'},
      h('dt', {}, 'Extends'), h('dd', {}, h('code', {}, w.base)),
      h('dt', {}, 'Class'), h('dd', {}, h('code', {}, w.cls)),
      h('dt', {}, 'Started as'), h('dd', {}, [h('code', {}, w.runnable), ` in the ${w.build} build`]),
      h('dt', {}, 'Roles'), h('dd', {}, w.roles.length ? w.roles.join(', ') : 'none yet')));
}

export async function loadWorkers() {
  $('workers').replaceChildren(...(await getWorkers()).map(workerCard));
}
