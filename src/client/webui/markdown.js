// Markdown to DOM nodes, for the Documentation page: headings, paragraphs, lists, tables, code, quotes, rules, links, bold and
// italic. Built with h(), so the text of a file can never become markup; HTML written in a file is shown as text.
import {h} from './dom.js';

const FENCE = /^(\s*)(`{3,}|~{3,})\s*([^`\s]*)/;
const HEADING = /^(#{1,6})\s+(.*?)(?:\s+#+)?\s*$/;
const RULE = /^\s{0,3}([-*_])(\s*\1){2,}\s*$/;
const QUOTE = /^\s{0,3}>\s?/;
const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])(\s+|$)/;
const DIVIDER = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;

// In order: an escaped character, a code span, a link, <url>, bold, *italic*, _italic_, a bare URL.
const INLINE = /\\([\\`*_{}[\]()#+\-.!|<>~])|(`+)([\s\S]*?[^`])\2(?!`)|!?\[((?:[^[\]]|\[[^[\]]*\])*)\]\(\s*<?([^()\s<>]*(?:\([^()\s]*\)[^()\s<>]*)*)>?(?:\s+"[^"]*")?\s*\)|<(https?:\/\/[^\s<>]+)>|\*\*(?=\S)([\s\S]*?\S)\*\*|(?<![\p{L}\p{N}*/.])\*(?=[^\s*])([^*`]*?(?<=[^\s*]))\*(?![\p{L}\p{N}*])|(?<![\p{L}\p{N}_])_(?=[^\s_])([^_`]*?(?<=[^\s_]))_(?![\p{L}\p{N}_])|(https?:\/\/[^\s<>()`]*[^\s<>()`.,;:!?'"*])/gu;

// link(url) says what a link in the file leads to: the properties of the <a> (href, and maybe target and rel), or null to
// show only its text. A heading's id is `ID` plus its GitHub-style name, so it cannot clash with an id of the page.
export const ID = 'd-';

export function renderMarkdown(text, link) {
  return blocks(text.replace(/\r\n?/g, '\n').split('\n'), {link, ids: new Map()});
}

function inline(text, ctx) {
  const out = [];
  let at = 0;
  for (const m of text.matchAll(INLINE)) {
    out.push(text.slice(at, m.index));
    at = m.index + m[0].length;
    const [, escaped, ticks, code, label, url, angle, bold, star, under, bare] = m;
    if (escaped !== undefined) out.push(escaped);
    else if (ticks !== undefined) out.push(h('code', {}, code.replace(/\n/g, ' ').replace(/^ (.*) $/, '$1')));
    else if (label !== undefined) out.push(anchor(url, inline(label, ctx), ctx));
    else if (angle !== undefined) out.push(anchor(angle, [angle], ctx));
    else if (bold !== undefined) out.push(h('strong', {}, inline(bold, ctx)));
    else if (star !== undefined || under !== undefined) out.push(h('em', {}, inline(star ?? under, ctx)));
    else out.push(anchor(bare, [bare], ctx));
  }
  out.push(text.slice(at));
  return out.filter(x => x !== '');
}

function anchor(url, children, ctx) {
  const to = ctx.link(url);
  return to ? h('a', to, children) : h('span', {title: url}, children);
}

function heading(level, text, ctx) {
  const el = h(`h${level}`, {}, inline(text, ctx));
  const slug = el.textContent.toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, '').trim().replace(/\s/g, '-');
  const seen = ctx.ids.get(slug) || 0;
  ctx.ids.set(slug, seen + 1);
  el.id = ID + (seen ? `${slug}-${seen}` : slug);
  return el;
}

const cells = line => line.trim().replace(/^\|/, '').replace(/(?<!\\)\|$/, '').split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, '|'));
const isTable = (lines, i) => lines[i].includes('|') && (lines[i + 1] || '').includes('|') && DIVIDER.test(lines[i + 1]);

// Does line i start something that ends a paragraph?
function starts(lines, i) {
  const line = lines[i];
  const item = line.match(ITEM);
  return FENCE.test(line) || HEADING.test(line) || RULE.test(line) || QUOTE.test(line) || isTable(lines, i)
    || (item !== null && (!/\d/.test(item[2]) || parseInt(item[2], 10) === 1));     // "2026. " at a line's start is not a list
}

function blocks(lines, ctx) {
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    let m;
    if (!line.trim()) {
      i++;
    } else if (line.trimStart().startsWith('<!--')) {
      while (i < lines.length && !lines[i].includes('-->')) i++;
      i++;
    } else if ((m = line.match(FENCE))) {
      const [, indent, fence, language] = m;
      const code = [];
      for (i++; i < lines.length && !lines[i].trimStart().startsWith(fence); i++) {
        code.push(lines[i].slice(0, indent.length).trim() ? lines[i] : lines[i].slice(indent.length));
      }
      i++;
      if (language === 'mermaid') out.push(h('div', {class: 'caption'}, 'Diagram, as its Mermaid source'));
      out.push(h('pre', {}, code.join('\n')));
    } else if (line.startsWith('    ')) {
      const code = [];
      for (; i < lines.length && (lines[i].startsWith('    ') || !lines[i].trim()); i++) code.push(lines[i].slice(4));
      out.push(h('pre', {}, code.join('\n').trimEnd()));
    } else if ((m = line.match(HEADING))) {
      out.push(heading(m[1].length, m[2], ctx));
      i++;
    } else if (RULE.test(line)) {
      out.push(h('hr'));
      i++;
    } else if (QUOTE.test(line)) {
      const quoted = [];
      for (; i < lines.length && QUOTE.test(lines[i]); i++) quoted.push(lines[i].replace(QUOTE, ''));
      out.push(h('blockquote', {}, blocks(quoted, ctx)));
    } else if (isTable(lines, i)) {
      const head = cells(line);
      const rows = [];
      for (i += 2; i < lines.length && lines[i].trim() && lines[i].includes('|'); i++) rows.push(cells(lines[i]));
      out.push(h('div', {class: 'tablewrap'}, h('table', {},
        h('thead', {}, h('tr', {}, head.map(c => h('th', {}, inline(c, ctx))))),
        h('tbody', {}, rows.map(r => h('tr', {}, head.map((_, n) => h('td', {}, inline(r[n] || '', ctx)))))))));
    } else if (ITEM.test(line)) {
      const [el, next] = list(lines, i, ctx);
      out.push(el);
      i = next;
    } else {
      const words = [line.trim()];
      for (i++; i < lines.length && lines[i].trim() && !starts(lines, i); i++) words.push(lines[i].trim());
      out.push(h('p', {}, inline(words.join('\n'), ctx)));
    }
  }
  return out;
}

// The list that starts at line `from`, and the line after it. What is indented under an item belongs to it.
function list(lines, from, ctx) {
  const first = lines[from].match(ITEM);
  const depth = first[1].length, ordered = /\d/.test(first[2]);
  const items = [];
  let i = from, loose = false;
  const sibling = line => {
    const m = line.match(ITEM);
    return m !== null && m[1].length === depth && /\d/.test(m[2]) === ordered && !RULE.test(line);
  };
  const indentOf = line => line.length - line.trimStart().length;
  while (i < lines.length && sibling(lines[i])) {
    const marker = lines[i].match(ITEM)[0];
    const body = [lines[i].slice(marker.length)];
    for (i++; i < lines.length; i++) {
      if (!lines[i].trim()) {
        let next = i + 1;
        while (next < lines.length && !lines[next].trim()) next++;
        if (next >= lines.length || !(indentOf(lines[next]) > depth || sibling(lines[next]))) break;
        loose = true;
        body.push('');
      } else if (indentOf(lines[i]) > depth) {
        body.push(lines[i].slice(Math.min(indentOf(lines[i]), marker.length)));
      } else if (body[body.length - 1] && !starts(lines, i) && !ITEM.test(lines[i])) {
        body.push(lines[i]);                                   // the item's sentence runs on without an indent
      } else break;
    }
    items.push(body);
    while (i < lines.length && !lines[i].trim() && sibling(lines[i + 1] || '')) i++;
  }
  const el = h(ordered ? 'ol' : 'ul', {start: ordered ? parseInt(first[2], 10) : null}, items.map(body => {
    const parts = blocks(body, ctx);
    return h('li', {}, loose ? parts : parts.map(p => (p.tagName === 'P' ? [...p.childNodes] : p)));
  }));
  return [el, i];
}
