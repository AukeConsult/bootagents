// The Documentation page: the list of the project's documents, and the one named by ?name= (else the first) drawn from its
// Markdown. A link between documents stays on this page; one to a file that is not a document is only its text.
import {$, h} from './dom.js';
import {getDocuments, getDocument} from './api.js';
import {renderMarkdown, ID} from './markdown.js';

const hrefOf = name => `docs?name=${encodeURIComponent(name)}`;

// What a link written in the document at `path` leads to (see renderMarkdown).
function linkFrom(path, documents) {
  return url => {
    if (/^https?:\/\//.test(url)) return {href: url, target: '_blank', rel: 'noopener noreferrer'};
    if (/^[a-z][a-z0-9+.-]*:/i.test(url)) return null;
    if (url.startsWith('#')) return {href: `${location.search}#${ID}${url.slice(1)}`};
    const to = new URL(url, `http://docs.invalid/${path}`);                 // resolves ../ against the document's folder
    const doc = documents.find(d => d.path === to.pathname.slice(1));
    return doc ? {href: hrefOf(doc.name) + (to.hash ? `#${ID}${to.hash.slice(1)}` : '')} : null;
  };
}

function showList(documents, current) {
  const groups = [...new Set(documents.map(d => d.group))];
  $('doclist').replaceChildren(...groups.flatMap(group => [
    h('h3', {}, group),
    ...documents.filter(d => d.group === group).map(d => {
      const link = h('a', {href: hrefOf(d.name)}, d.title);
      if (d.name === current) { link.classList.add('current'); link.setAttribute('aria-current', 'page'); }
      return link;
    })]));
}

export async function loadDocs() {
  const documents = await getDocuments();
  const name = new URLSearchParams(location.search).get('name') || documents[0]?.name;
  showList(documents, name);
  if (!documents.some(d => d.name === name)) {
    $('doctext').replaceChildren(h('p', {}, documents.length ? 'There is no document of that name.' : 'This installation has no documentation files.'));
    return;
  }
  const doc = await getDocument(name);
  document.title = `Agent monitor · ${doc.title}`;
  $('doctext').replaceChildren(...renderMarkdown(doc.text, linkFrom(doc.path, documents)));
  if (location.hash) document.getElementById(decodeURIComponent(location.hash.slice(1)))?.scrollIntoView();   // the text came after the load
}
