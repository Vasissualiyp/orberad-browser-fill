// Pure rules of the form section: the words of a state, the buttons, the note rule, ages and the
// addresses of pictures. No page, no clock, no network.

const STATES = {
  filling: { word: 'filling', tone: 'active' },
  needs_you: { word: 'needs you', tone: 'bad' },
  needs_review: { word: 'ready for you', tone: 'active' },
  submitted: { word: 'submitted', tone: 'good' },
  failed: { word: 'failed', tone: 'bad' },
};

export const stateOf = (state) => STATES[state] ?? null;
export const isOver = (state) => state === 'submitted' || state === 'failed';

/** The chip on a row of the list: none once a fill is over. */
export function rowChip(found) {
  const known = STATES[found?.state];
  if (!known || isOver(found.state)) return null;
  return { text: `form: ${known.word}`, tone: known.tone };
}

/** `HH:MM` of an ISO time, in the reader's zone; '' for anything else. */
export function clockTime(iso, zone) {
  const ms = Date.parse(iso ?? '');
  if (Number.isNaN(ms)) return '';
  const options = { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: zone };
  return new Intl.DateTimeFormat('en-GB', options).format(ms);
}

export const isUnlocked = (fill, now) => Date.parse(fill?.unlocked_until ?? '') > now;

const lockLabel = (fill, now) =>
  `Lock again (${Math.ceil((Date.parse(fill.unlocked_until) - now) / 60000)} min left)`;

/** The buttons of a fill, left to right, as `{id, label}`. */
export function actionsFor(fill, now) {
  if (!STATES[fill?.state]) return [];
  if (isOver(fill.state)) return [{ id: 'start', label: 'Start again' }];
  const stop = { id: 'stop', label: 'Stop' };
  if (fill.state === 'filling') return [stop];
  return [
    isUnlocked(fill, now)
      ? { id: 'lock', label: lockLabel(fill, now) }
      : { id: 'unlock', label: 'Unlock the window' },
    { id: 'continue', label: 'Continue…' },
    { id: 'submitted', label: 'I submitted it' },
    stop,
  ];
}

/** The names of the required fields that are empty. */
export const missing = (fill) =>
  (fill?.fields ?? []).filter((f) => f.required && !f.filled).map((f) => f.label || f.kind);

/** What a field holds, in words. */
export function fieldWords(field) {
  if (field.kind === 'checkbox') return field.filled ? 'ticked' : 'not ticked';
  if (field.filled) return field.value || 'filled';
  return field.kind === 'radio' ? 'not answered' : 'empty';
}

/** What the person is told about the window, or ''. */
export function windowText(fill, now, zone) {
  if (isUnlocked(fill, now))
    return (
      `The window is open for you until ${clockTime(fill.unlocked_until, zone)}. ` +
      'Press the form’s own button there. The agent can do nothing now.'
    );
  if (fill?.state === 'filling')
    return 'The window is locked. The agent is filling the form. You have nothing to do yet.';
  if (fill?.state === 'needs_review')
    return 'The window is locked: its button does nothing until you unlock it.';
  if (fill?.state === 'needs_you')
    return 'The window is locked. Unlock it to do your part in it, or tell the agent and continue.';
  return '';
}

/** The age of an ISO time: `3m` (at least 1m), `2h`, `4d`; '' for bad input. */
export function since(iso, now) {
  const then = Date.parse(iso ?? '');
  if (Number.isNaN(then) || !Number.isFinite(now)) return '';
  const s = Math.max(0, (now - then) / 1000);
  if (s >= 86400) return `${Math.floor(s / 86400)}d`;
  if (s >= 3600) return `${Math.floor(s / 3600)}h`;
  return `${Math.max(1, Math.floor(s / 60))}m`;
}

/** The note of Continue: at most 2000 characters and nothing that looks like a code. */
export function validNote(text) {
  if (text === null || text === undefined) return true;
  if (typeof text !== 'string' || text.length > 2000) return false;
  if (/^\s*\d{4,8}\s*$/.test(text) || /\d{6,}/.test(text)) return false;
  return !(text.match(/[A-Za-z0-9+/=_-]+/g) || []).some(codeLike);
}

function codeLike(token) {
  const mixed = /[A-Za-z]/.test(token) && /\d/.test(token);
  const n = token.length;
  if (n >= 6 && n <= 12 && mixed) return true;
  if (n >= 12 && /^[0-9A-Fa-f]+$/.test(token)) return true;
  const base64 = /^[A-Za-z0-9+/]+={0,2}$/.test(token);
  if (n >= 16 && base64 && mixed) return true;
  return n >= 20 && base64 && /[A-Z]/.test(token) && /[a-z]/.test(token);
}

/** The address of a picture, '' for a bad id or number. */
export function shotUrl(fill, n) {
  const id = String(fill ?? '');
  const number = Number(n);
  if (!/^bf-[0-9a-f]{10}$/.test(id) || !Number.isInteger(number) || number < 1 || number > 999)
    return '';
  return `/api/x/browser-fill/fills/${id}/shots/${number}`;
}

/** Where the value of a field came from, in words. */
export function fromWords(from) {
  if (from === 'agent') return 'the agent’s words';
  if (from === 'page') return 'the page';
  if (!from) return '';
  const name = String(from).replace(/^\[|\]$/g, '');
  if (name.startsWith('applicant:')) return `your file: ${name.slice(10)}`;
  if (name.startsWith('answer:')) return `answer ${name.slice(7)}`;
  if (name.startsWith('standard:')) return `standard answer ${name.slice(9)}`;
  return name;
}
