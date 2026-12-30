// What the person checks before submitting: every field, its value and where it came from.
import { h } from './dom.js';
import { fieldWords, fromWords, missing } from './logic/fill.js';

function row(field) {
  const state = field.filled ? '' : field.required ? ' bf-missing' : ' bf-empty';
  return h(
    'li',
    { class: `bf-field${state}`, 'data-testid': 'bf-field' },
    h('span', { class: 'bf-label', text: field.label || field.kind }),
    h('span', { class: 'bf-value', text: fieldWords(field) }),
    h('span', {
      class: 'bf-from',
      text: [field.required && 'required', fromWords(field.from)].filter(Boolean).join(', '),
    }),
  );
}

/** How many required fields are empty, and which; null when none is. */
export function missingNote(fill) {
  const names = missing(fill);
  if (!names.length) return null;
  const count = names.length === 1 ? '1 required field is' : `${names.length} required fields are`;
  return h('p', {
    class: 'bf-note bf-warn',
    'data-testid': 'bf-missing',
    text: `${count} empty: ${names.join(', ')}`,
  });
}

export function review(fill) {
  const open = fill.unanswered ?? [];
  return [
    h('h4', { text: 'What is in the form' }),
    h('ul', { class: 'bf-fields' }, (fill.fields ?? []).map(row)),
    h(
      'div',
      { class: open.length ? 'bf-note bf-warn' : 'bf-muted', 'data-testid': 'bf-unanswered' },
      open.length
        ? [
            h('b', { text: `Unanswered (${open.length})` }),
            h(
              'ul',
              {},
              open.map((question) => h('li', { text: question })),
            ),
          ]
        : 'No unanswered questions.',
    ),
  ];
}
