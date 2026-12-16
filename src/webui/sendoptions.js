// The two options under the task box: send the task with the session's context (the running summary and earlier tasks), and how many
// earlier tasks go along. They are kept in the browser, so they are as you left them next time. The server checks them again.
import {$} from './dom.js';

const KEY = 'bootagents.sendOptions';

function limits() {
  const n = $('history');
  return {min: +n.min, max: +n.max, fallback: +n.defaultValue};
}

// A whole number from 0 to the maximum; anything else (empty, text, 2.5) becomes the default, a number too big or small is cut.
function history() {
  const {min, max, fallback} = limits(), n = Number($('history').value);
  return $('history').value.trim() === '' || !Number.isInteger(n) ? fallback : Math.min(max, Math.max(min, n));
}

export function sendOptions() {
  return {context: $('withctx').checked, history: history()};
}

export function initSendOptions() {
  const box = $('withctx'), number = $('history');
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || '{}');
    if (typeof saved.context === 'boolean') box.checked = saved.context;
    if (Number.isInteger(saved.history)) number.value = saved.history;
  } catch (err) { /* nothing usable saved: keep the defaults */ }
  const apply = () => {
    number.disabled = !box.checked;                      // without context there is no history to count
    number.value = history();                            // show what will really be sent
    try { localStorage.setItem(KEY, JSON.stringify(sendOptions())); } catch (err) { /* storage may be off: not fatal */ }
  };
  box.onchange = number.onchange = apply;
  apply();
}
