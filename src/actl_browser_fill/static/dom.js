// A small element builder. Text only ever becomes text nodes: what a page, an agent or a source
// wrote is other people's text.

const usable = (kid) => kid !== null && kid !== undefined && kid !== false && kid !== '';
const FLAGS = ['checked', 'disabled', 'hidden', 'selected', 'open'];

/** `h(tag, attrs, ...kids)`: class, text, on<event>, boolean properties, value; anything else is
 * an attribute. */
export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) setOne(el, name, value);
  el.append(...kids.flat(3).filter(usable));
  return el;
}

function setOne(el, name, value) {
  if (value === undefined || value === null) return;
  if (name === 'class') el.className = value;
  else if (name === 'text') el.textContent = String(value);
  else if (typeof value === 'function') el.addEventListener(name.slice(2), value);
  else if (FLAGS.includes(name)) el[name] = Boolean(value);
  else if (name === 'value') el.value = value;
  else el.setAttribute(name, String(value));
}

/** Replace the children of `el`. */
export const clear = (el, ...kids) => el.replaceChildren(...kids.flat(3).filter(usable));

export const button = (text, onclick, extra = {}) =>
  h('button', {
    type: 'button',
    ...extra,
    class: ['btn', extra.class].filter(Boolean).join(' '),
    text,
    onclick,
  });
