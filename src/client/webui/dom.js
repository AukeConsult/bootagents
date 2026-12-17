// Tiny DOM helpers. Everything the page shows is built with these, as text nodes, never as HTML strings: an agent's
// output is untrusted, and `textContent` cannot turn it into markup.

export const $ = id => document.getElementById(id);

// h('div', {class: 'c', dataset: {id: 3}}, 'text', childElement, [more, children], null)
// Props: class, style (object), dataset (object), otherwise a property of the element if it has one (open, value, href, ...),
// else an attribute. false/null/undefined props and children are skipped, so `cond && h(...)` works.
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key === 'style') Object.assign(el.style, value);
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (key in el) el[key] = value;
    else el.setAttribute(key, value);
  }
  el.append(...children.flat().filter(c => c != null && c !== false));
  return el;
}
