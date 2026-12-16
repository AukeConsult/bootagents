// The Saved skillsets page: one card per skillset there is (the built-in `default` and the files in works/skillsets), with a filter,
// a link to edit each in the editor (the Skillsets page), one to use it in a session (the Tasks page) and downloads (JSON, Markdown, or all of them in one JSON file).
// Nothing here has a secret value: a card shows only how many secrets a skillset holds.
import {$, h} from './dom.js';
import {getSkillsets, getSettings, skillsetFileUrl, skillsetsExportUrl} from './api.js';

let cards = [];              // [{el, text}] of the list, for the filter
let filter = null;

const editor = name => `skillsets?name=${encodeURIComponent(name)}`;

function card(s, current) {
  const secrets = s.secret_names || [];
  const el = h('div', {class: 'c'},
    h('h3', {}, s.name,
      s.builtin && h('span', {class: 'tag', title: 'part of the code: always there, cannot be changed or deleted'}, 'built in'),
      s.name === current && h('span', {class: 'tag root', title: 'the skillset of the current session'}, 'current session'),
      secrets.length > 0 && h('span', {class: 'tag', title: `holds values for: ${secrets.join(', ')}`}, `${secrets.length} secret${secrets.length > 1 ? 's' : ''}`),
      s.stored_as === 'md' && h('span', {class: 'tag warn', title: 'an older Markdown file: it is read as it is and becomes a JSON file the next time it is saved'}, 'older .md file'),
      s.error && h('span', {class: 'tag root'}, 'cannot be used')),
    s.description && h('p', {class: 'desc'}, s.description),
    s.error ? h('p', {class: 'e'}, s.error) : h('small', {}, s.summary),
    h('div', {class: 'btns'},
      h('a', {class: 'btn', href: editor(s.name)}, s.builtin ? 'view' : 'edit'),
      !s.error && h('a', {class: 'btn', href: `./?skillset=${encodeURIComponent(s.name)}`, title: 'pick it as the skillset of the session on the Tasks page'}, 'use in a session'),
      h('span', {class: 'grow'}),
      !s.error && h('a', {class: 'btn', href: skillsetFileUrl(s.name, 'json'), download: '', title: 'download as JSON (no secret values)'}, 'JSON'),
      !s.error && h('a', {class: 'btn', href: skillsetFileUrl(s.name, 'md'), download: '', title: 'download as a Markdown document (no secret values)'}, '.md')));
  return {el, text: `${s.name} ${s.description || ''} ${s.summary || ''}`.toLowerCase()};
}

function buildTools() {
  filter = h('input', {type: 'search', placeholder: 'filter the skillsets', 'aria-label': 'filter the skillsets'});
  filter.oninput = applyFilter;
  const all = h('a', {class: 'btn', href: skillsetsExportUrl, download: '', title: 'every skillset of this work area in one JSON file (no secret values)'}, 'Download all (JSON)');
  const fresh = h('a', {class: 'btn', href: 'skillsets'}, 'New skillset');
  $('sktools').replaceChildren(filter, h('span', {class: 'grow'}), fresh, all);
}

function applyFilter() {
  const q = filter.value.trim().toLowerCase();
  for (const c of cards) c.el.hidden = !!q && !c.text.includes(q);
}

export async function loadSaved() {
  if (!filter) buildTools();
  const [list, settings] = await Promise.all([getSkillsets(), getSettings()]);
  const current = settings.skillset && settings.skillset.name;
  $('sknow').textContent = current ? `The current session runs under the skillset ${current}.` : '';
  cards = list.map(s => card(s, current));
  $('sklist').replaceChildren(...cards.map(c => c.el));
  applyFilter();
}
