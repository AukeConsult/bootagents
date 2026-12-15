// The Interfaces page is written as plain HTML; the numbers and metadata keys in it come from the code through
// GET /api/interfaces, so they cannot drift from it. An element with data-fill="limits.max_depth" gets that value as its text
// (the text already in the HTML is only what shows if the API cannot be reached). An element with data-json="agent_card" gets
// that part of the answer as indented JSON.
import {$} from './dom.js';
import {getInterfaces} from './api.js';

export async function loadInterfaces() {
  const data = await getInterfaces();
  for (const el of $('interfaces').querySelectorAll('[data-fill]')) {
    const value = el.dataset.fill.split('.').reduce((o, k) => (o == null ? o : o[k]), data);
    if (value != null) el.textContent = value;
  }
  for (const el of $('interfaces').querySelectorAll('[data-json]')) {
    if (data[el.dataset.json] != null) el.textContent = JSON.stringify(data[el.dataset.json], null, 2);
  }
}
