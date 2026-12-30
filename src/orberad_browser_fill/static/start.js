// The sheet that starts a fill: the page that will be filled, the files, what stands in the way.
import { errText } from './api.js';
import { button, clear, h } from './dom.js';

const PROMISE = 'The agent fills it in. You submit it.';

function plan(found) {
  return [
    found.page && h('p', { 'data-testid': 'bf-page' }, 'Page: ', h('b', { text: found.page })),
    h('p', {
      class: 'bf-muted',
      text: found.files.length ? `Files: ${found.files.join(', ')}` : 'No files to attach.',
    }),
    found.problems.length > 0 &&
      h(
        'ul',
        { class: 'bf-note bf-warn', 'data-testid': 'bf-problems' },
        found.problems.map((text) => h('li', { text })),
      ),
    found.warnings.map((text) =>
      h('p', { class: 'bf-note bf-warn', 'data-testid': 'bf-warning', text }),
    ),
  ];
}

export function startSheet(ctx, client, app) {
  const out = h('div', { class: 'bf-plan' });
  const address = h('input', {
    type: 'url',
    class: 'bf-text',
    autocomplete: 'off',
    maxlength: '500',
    placeholder: 'https://…',
    'data-testid': 'bf-url',
  });
  const body = () => (address.value.trim() ? { url: address.value.trim() } : {});
  const back = () => {
    sheet.close();
    ctx.openDetail(app.id);
  };
  const go = button(
    'Start',
    async () => {
      go.disabled = true;
      try {
        await client.start(app.id, body());
      } catch (error) {
        ctx.sdk.ui.toast(`Not started: ${errText(error)}`, { tone: 'error' });
        check();
        return;
      }
      await ctx.refresh();
      back();
    },
    { class: 'primary', 'data-testid': 'bf-start' },
  );
  let seq = 0;
  async function check() {
    const mine = ++seq;
    go.disabled = true;
    clear(out, h('p', { class: 'bf-muted', text: 'Looking…' }));
    try {
      const found = await client.preview(app.id, body());
      if (mine !== seq) return;
      clear(out, plan(found));
      go.disabled = found.problems.length > 0;
    } catch (error) {
      if (mine === seq) clear(out, h('p', { class: 'bf-note bf-warn', text: errText(error) }));
    }
  }
  // a changed address is looked at again before it can be started
  address.addEventListener('input', () => (go.disabled = true));
  address.addEventListener('change', check);
  const sheet = ctx.sdk.ui.sheet(
    'Fill in the form',
    h(
      'div',
      { class: 'bf-sheet', 'data-testid': 'bf-sheet' },
      h('p', { text: `${app.company}, ${app.title}` }),
      h('p', { class: 'bf-promise', text: PROMISE }),
      out,
      h(
        'label',
        { class: 'bf-field-box' },
        h('span', { text: 'Another page address (optional)' }),
        address,
      ),
      h('div', { class: 'bf-row' }, button('Back', back), button('Check the address', check), go),
    ),
  );
  check();
}
