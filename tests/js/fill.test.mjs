// The pure rules of the form section.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import * as F from '../../src/orberad_browser_fill/static/logic/fill.js';

const NOW = Date.parse('2030-03-15T12:00:00Z');
const ids = (fill) => F.actionsFor(fill, NOW).map((a) => a.id);

test('the buttons of each state', () => {
  assert.deepEqual(ids({ state: 'filling' }), ['stop']);
  for (const state of ['needs_you', 'needs_review'])
    assert.deepEqual(ids({ state }), ['unlock', 'continue', 'submitted', 'stop']);
  for (const state of ['submitted', 'failed']) assert.deepEqual(ids({ state }), ['start']);
  assert.deepEqual(ids(null), []);
  assert.deepEqual(ids({ state: 'sleeping' }), []);
});

test('an open window offers to lock, and says until when', () => {
  const fill = { state: 'needs_review', unlocked_until: '2030-03-15T12:15:00Z' };
  assert.equal(ids(fill)[0], 'lock');
  assert.equal(F.actionsFor(fill, NOW)[0].label, 'Lock again (15 min left)');
  assert.match(F.windowText(fill, NOW, 'UTC'), /open for you until 12:15/);
  assert.equal(ids(fill, NOW)[1], 'continue');
  const over = { ...fill, unlocked_until: '2030-03-15T11:59:00Z' };
  assert.equal(ids(over)[0], 'unlock');
  assert.match(F.windowText(over, NOW, 'UTC'), /does nothing until you unlock/);
  assert.match(F.windowText({ state: 'filling' }, NOW), /locked. The agent is filling/);
  assert.equal(F.windowText({ state: 'failed' }, NOW), '');
});

test('the chip of a row is gone once a fill is over', () => {
  assert.deepEqual(F.rowChip({ state: 'needs_you' }), { text: 'form: needs you', tone: 'bad' });
  assert.equal(F.rowChip({ state: 'filling' }).tone, 'active');
  assert.equal(F.rowChip({ state: 'submitted' }), null);
  assert.equal(F.rowChip({ known: true }), null);
  assert.equal(F.rowChip(undefined), null);
});

test('ages', () => {
  assert.equal(F.since('2030-03-15T11:59:59Z', NOW), '1m');
  assert.equal(F.since('2030-03-15T10:00:00Z', NOW), '2h');
  assert.equal(F.since('2030-03-11T10:00:00Z', NOW), '4d');
  assert.equal(F.since('', NOW), '');
  assert.equal(F.since(null, NOW), '');
});

test('a note may not hold a code', () => {
  for (const good of ['', 'Use the north door.', 'Desk 12, from April 2030.', null])
    assert.equal(F.validNote(good), true, String(good));
  for (const bad of [
    '4938',
    'the code is 493817',
    'try ab12cd34',
    'deadbeefdeadbeef',
    'x'.repeat(2001),
    7,
  ])
    assert.equal(F.validNote(bad), false, String(bad).slice(0, 30));
});

test('the address of a picture', () => {
  assert.equal(F.shotUrl('bf-0123456789', 2), '/api/x/browser-fill/fills/bf-0123456789/shots/2');
  for (const [fill, n] of [
    ['../x', 1],
    ['bf-0123456789', 0],
    ['bf-0123456789', 1000],
    ['bf-0123456789', '1/..'],
  ])
    assert.equal(F.shotUrl(fill, n), '');
});

test('where a value came from', () => {
  assert.equal(F.fromWords('[applicant:email]'), 'your file: email');
  assert.equal(F.fromWords('[answer:2]'), 'answer 2');
  assert.equal(F.fromWords('[standard:1]'), 'standard answer 1');
  assert.equal(F.fromWords('agent'), 'the agent’s words');
  assert.equal(F.fromWords(''), '');
});

test('empty required fields are named, and what a field holds is said', () => {
  const fields = [
    { label: 'First name', kind: 'text', required: true, filled: true, value: 'x' },
    { label: 'Family name', kind: 'text', required: true, filled: false },
    { label: 'Locker key?', kind: 'radio', required: true, filled: false },
    { label: 'Town', kind: 'text', required: false, filled: false },
  ];
  assert.deepEqual(F.missing({ fields }), ['Family name', 'Locker key?']);
  assert.deepEqual(F.missing(null), []);
  assert.deepEqual(fields.map(F.fieldWords), ['x', 'empty', 'not answered', 'empty']);
  assert.equal(F.fieldWords({ kind: 'radio', filled: true, value: 'No' }), 'No');
  assert.equal(F.fieldWords({ kind: 'checkbox', filled: false }), 'not ticked');
  assert.equal(F.fieldWords({ kind: 'file', filled: true, value: '' }), 'filled');
});
