// The remote view of the browser's window: its address and, on request, the password.
import { errText } from './api.js';
import { button, clear, h } from './dom.js';

export function remoteView(ctx, client) {
  const box = h('div', { class: 'bf-remote', 'data-testid': 'bf-remote' });
  let found = null;
  let shown = false;
  const paint = () => {
    if (!found)
      return clear(box, button('Show the remote view', open, { 'data-testid': 'bf-view' }));
    return clear(
      box,
      h('a', {
        class: 'btn',
        href: found.url,
        target: '_blank',
        rel: 'noopener noreferrer',
        text: 'Open the remote view',
      }),
      h('span', { class: 'bf-muted', text: found.url }),
      h(
        'div',
        { class: 'bf-row' },
        h('span', { class: 'bf-muted', text: 'Password' }),
        h('code', { 'data-testid': 'bf-password', text: shown ? found.password : '••••••••' }),
        button(shown ? 'Hide' : 'Show', () => {
          shown = !shown;
          paint();
        }),
        button('Copy', async () => {
          const done = await ctx.sdk.ui.copy(found.password);
          ctx.sdk.ui.toast(done ? 'Copied' : 'Copy is not available here');
        }),
      ),
    );
  };
  async function open() {
    try {
      found = await client.view();
    } catch (error) {
      ctx.sdk.ui.toast(`No remote view: ${errText(error)}`, { tone: 'error' });
      return;
    }
    paint();
  }
  paint();
  return box;
}
