// The "Form" section of an application: where its fill stands, what the browser shows, what the
// person checks and what they can do. It reloads every few seconds while the page is visible.
import { errText } from './api.js';
import { button, clear, h } from './dom.js';
import {
  actionsFor,
  isOver,
  isUnlocked,
  since,
  stateOf,
  validNote,
  windowText,
} from './logic/fill.js';
import { remoteView } from './remote.js';
import { missingNote, review } from './review.js';
import { pictures } from './shots.js';
import { startSheet } from './start.js';

const EVERY_MS = 5000;
const NOTE_HINT =
  'The note becomes part of the agent’s conversation, which your viewer devices can read. ' +
  'Never write a password or a code.';
const ASK = {
  submitted: {
    title: 'You submitted the form?',
    body: 'The window is closed and the application is marked as applied.',
    confirmLabel: 'Yes, I submitted it',
  },
  stop: {
    title: 'Stop this fill?',
    body: 'The agent ends and the window is closed. What is in the form is lost.',
    confirmLabel: 'Stop',
    danger: true,
  },
};

class Section {
  constructor(el, app, ctx, client) {
    Object.assign(this, { app, ctx, client });
    this.id = app.x['browser-fill'].id;
    this.fill = null;
    this.failed = '';
    this.drawn = '';
    this.seq = 0;
    this.parts = Object.fromEntries(
      ['state', 'window', 'pictures', 'review', 'actions', 'note', 'remote'].map((name) => [
        name,
        h('div', { class: `bf-part bf-in-${name}` }),
      ]),
    );
    this.el = h('div', { class: 'bf-section', 'data-testid': 'bf-section' });
    this.el.append(...Object.values(this.parts));
    el.append(this.el);
    clear(this.parts.state, h('p', { class: 'bf-muted', text: 'Loading…' }));
    this.timer = setInterval(() => this.tick(), EVERY_MS);
    this.load();
    client.status().then(
      (status) =>
        status.view &&
        !isOver(this.fill?.state) &&
        this.parts.remote.append(remoteView(ctx, client)),
      () => {},
    );
  }

  tick() {
    if (!this.el.isConnected || isOver(this.fill?.state)) return this.destroy();
    if (document.visibilityState === 'visible') this.load();
    return null;
  }

  destroy() {
    clearInterval(this.timer);
  }

  async load() {
    const mine = ++this.seq;
    let found;
    try {
      found = await this.client.fill(this.id);
    } catch (error) {
      if (mine !== this.seq) return;
      this.failed = `Cannot load the form: ${errText(error)}`;
      this.draw();
      return;
    }
    if (mine !== this.seq) return;
    this.failed = '';
    this.fill = found;
    this.draw();
  }

  draw() {
    const { fill, parts } = this;
    if (!fill) {
      clear(parts.state, h('p', { class: 'bf-note bf-warn', text: this.failed }));
      return;
    }
    const now = Date.now();
    this.state(fill, now);
    // the rest is painted when something changed, so that focus and pictures stay
    const actions = actionsFor(fill, now);
    const labels = actions.map((a) => a.label).join();
    const key = `${fill.rev} ${fill.shots.length} ${labels}`;
    if (key === this.drawn) return;
    this.drawn = key;
    const text = windowText(fill, now);
    // opens or locks the window: over a long list of fields it stands here too
    const main = fill.state === 'needs_review' && actions[0];
    clear(
      parts.window,
      text &&
        h('p', {
          class: isUnlocked(fill, now) ? 'bf-note bf-open' : 'bf-note',
          'data-testid': 'bf-window',
          text,
        }),
      fill.state === 'needs_review' && missingNote(fill),
      main &&
        h(
          'div',
          { class: 'bf-row' },
          button(main.label, () => this.act(main.id), {
            class: main.id === 'unlock' ? 'primary' : '',
            'data-testid': `bf-top-${main.id}`,
          }),
        ),
    );
    pictures(parts.pictures, fill);
    clear(parts.review, fill.state === 'needs_review' && review(fill));
    clear(
      parts.actions,
      actions.map((a) =>
        button(a.label, () => this.act(a.id), {
          class: a.id === 'unlock' || a.id === 'start' ? 'primary' : '',
          'data-testid': `bf-act-${a.id}`,
        }),
      ),
    );
    if (isOver(fill.state) || fill.state === 'filling') clear(parts.note);
    if (isOver(fill.state)) clear(parts.remote); // the window is gone
  }

  state(fill, now) {
    const known = stateOf(fill.state);
    const waiting = fill.state === 'filling' && fill.agent_state === 'needs_permission';
    const alive = fill.agent && fill.agent_state && fill.agent_state !== 'dead';
    clear(
      this.parts.state,
      this.failed && h('p', { class: 'bf-note bf-warn', text: this.failed }),
      h(
        'div',
        { class: 'bf-row' },
        h('span', {
          class: `bf-chip bf-tone-${known?.tone}`,
          'data-testid': 'bf-state',
          text: known?.word ?? fill.state,
        }),
        h('span', { class: 'bf-muted', text: `for ${since(fill.since, now)}` }),
        alive &&
          h('a', {
            class: 'btn',
            href: this.ctx.sdk.nav.agent(fill.agent),
            'data-testid': 'bf-agent',
            text: 'Open the agent',
          }),
      ),
      fill.reason_text && h('p', { class: 'bf-reason', text: fill.reason_text }),
      fill.detail && h('p', { class: 'bf-detail', text: fill.detail }),
      waiting && h('p', { class: 'bf-note bf-warn', text: 'The agent waits for your answer.' }),
      fill.looks_sent &&
        h('p', {
          class: 'bf-note bf-warn',
          text: 'The page sent something that looks like the form. If that was you, press “I submitted it”.',
        }),
      fill.step && h('p', { class: 'bf-note', 'data-testid': 'bf-step', text: fill.step }),
    );
  }

  note() {
    if (this.parts.note.childElementCount) return clear(this.parts.note);
    const text = h('textarea', {
      class: 'bf-text',
      rows: '4',
      maxlength: '2000',
      'aria-label': 'Note for the agent',
      'data-testid': 'bf-note',
    });
    const error = h('p', { class: 'bf-error', 'data-testid': 'bf-note-error', role: 'alert' });
    const send = button(
      'Send and continue',
      async () => {
        if (!validNote(text.value)) {
          error.textContent = 'Never write a password or a code here.';
          return;
        }
        send.disabled = true;
        const body = { note: text.value.trim(), expect_rev: this.fill.rev };
        if (await this.call(() => this.client.cont(this.id, body))) clear(this.parts.note);
        else send.disabled = false;
      },
      { class: 'primary', 'data-testid': 'bf-note-send' },
    );
    clear(
      this.parts.note,
      h(
        'label',
        { class: 'bf-field-box' },
        h('span', { text: 'Note for the agent (optional)' }),
        text,
      ),
      h('p', { class: 'bf-muted', text: NOTE_HINT }),
      error,
      h(
        'div',
        { class: 'bf-row' },
        button('Cancel', () => clear(this.parts.note)),
        send,
      ),
    );
    text.focus();
    return null;
  }

  /** Run one act; true when it was done. The section shows what came back. */
  async call(run) {
    try {
      this.fill = await run();
      this.seq++; // an older load must not paint over this
      this.draw();
      return true;
    } catch (error) {
      this.ctx.sdk.ui.toast(`Not done: ${errText(error)}`, { tone: 'error' });
      this.drawn = '';
      this.load();
      return false;
    }
  }

  async act(id) {
    if (id === 'start') return startSheet(this.ctx, this.client, this.app);
    if (id === 'continue') return this.note();
    if (ASK[id] && !(await this.ctx.sdk.ui.confirm(ASK[id]))) return null;
    const { client, fill } = this;
    const done = await this.call(() =>
      id === 'lock' ? client.lock(fill.id) : client[id](fill.id, fill.rev),
    );
    if (done && isOver(this.fill.state)) this.ctx.refresh();
    return done;
  }
}

export function mountSection(el, app, ctx, client) {
  const section = new Section(el, app, ctx, client);
  return { update: () => {}, destroy: () => section.destroy() };
}
