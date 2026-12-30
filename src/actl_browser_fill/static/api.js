// The plugin's routes and the sentence for a failed call.
export const BASE = '/api/x/browser-fill/';
const enc = encodeURIComponent;

export function createClient(sdk) {
  const get = (path) => sdk.api.get(BASE + path);
  const post = (path, body) => sdk.api.post(BASE + path, body);
  // an act of the person: only ever called from a click
  const act = (path, body = {}) =>
    sdk.api.post(BASE + path, { ...body, confirm: true }, { via: 'click' });
  const fill = (id) => `fills/${enc(id)}`;
  return {
    status: () => get('status'),
    fill: (id) => get(fill(id)),
    view: () => get('view'),
    preview: (app, body) => post(`apps/${enc(app)}/start/preview`, body),
    start: (app, body) => act(`apps/${enc(app)}/start`, body),
    cont: (id, body) => act(`${fill(id)}/continue`, body),
    unlock: (id, rev) => act(`${fill(id)}/unlock`, { expect_rev: rev }),
    lock: (id) => act(`${fill(id)}/lock`),
    submitted: (id, rev) => act(`${fill(id)}/submitted`, { expect_rev: rev }),
    stop: (id, rev) => act(`${fill(id)}/stop`, { expect_rev: rev }),
  };
}

export function errText(error) {
  if (error?.status === 429) return 'Wait a moment.';
  return error?.message || 'Something went wrong.';
}
