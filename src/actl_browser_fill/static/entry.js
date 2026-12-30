// Browser fill in the browser: a button and a section in the detail of an application, and a chip
// on its row. It has no page of its own.
import { createClient } from './api.js';
import { isOver, rowChip } from './logic/fill.js';
import { mountSection } from './section.js';
import { startSheet } from './start.js';

const found = (app) => app.x?.['browser-fill'];

export function register(sdk) {
  const client = createClient(sdk);
  sdk.points.contribute('job-applications.detail_actions', {
    id: 'browser-fill.start',
    label: 'Fill in the form',
    order: 50,
    applies: (app) => Boolean(found(app)?.known) && (!found(app).state || isOver(found(app).state)),
    run: (app, ctx) => startSheet(ctx, client, app),
  });
  sdk.points.contribute('job-applications.detail_sections', {
    id: 'browser-fill.section',
    title: 'Form',
    order: 40,
    applies: (app) => Boolean(found(app)?.id),
    mount: (el, app, ctx) => mountSection(el, app, ctx, client),
  });
  sdk.points.contribute('job-applications.row_chips', {
    id: 'browser-fill.chip',
    render: (row) => rowChip(found(row)),
  });
}
