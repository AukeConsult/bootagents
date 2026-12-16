// The top menu shared by every page: each page has an empty <nav id="menu"></nav> and its entry script calls mountMenu().
// A new page is a new HTML file in webui/, a route in monitor.PAGES and a line in PAGES below.
import {$, h} from './dom.js';
import {getSettings} from './api.js';

export const PAGES = [
  {href: './', label: 'Tasks'},        // the send form and the session
  {href: 'agents', label: 'Agents'},   // the agent processes
  {href: 'roles', label: 'Roles'},     // every agent role and its skill definition
  {href: 'skills', label: 'Skills'},   // the roles you write yourself: the editor
  {href: 'workers', label: 'Workers'},   // the bare worker implementations, one class per kind of agent
  {href: 'skillsets', label: 'Skillsets'},   // the documents that say which roles, tools and credentials a session may use
  {href: 'interfaces', label: 'Interfaces'},   // how agents talk to each other
];

export function mountMenu() {
  const nav = $('menu');
  nav.setAttribute('aria-label', 'Pages');
  const service = h('span', {class: 'service', title: 'the service id this stack runs for (BOOTAGENTS_SERVICE_ID); it is stamped on every message'});
  nav.replaceChildren(
    h('strong', {class: 'brand'}, 'Agent monitor'),
    ...PAGES.map(p => {
      const link = h('a', {href: p.href}, p.label);
      if (link.pathname === location.pathname) { link.classList.add('current'); link.setAttribute('aria-current', 'page'); }
      return link;
    }),
    service);
  showService(service);
}

// The service id sits at the right end of the menu, on every page. It is a setting of the monitor's process, so it is read once.
async function showService(el) {
  try {
    const id = (await getSettings()).service_id;
    el.textContent = id ? `service id: ${id}` : 'no service id';
    el.classList.toggle('none', !id);
  } catch (err) {
    console.error(err);
  }
}
