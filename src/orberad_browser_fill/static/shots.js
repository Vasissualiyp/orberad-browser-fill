// The pictures of a fill: the newest one, the strip of the review and the full view with arrows.
import { button, clear, h } from './dom.js';
import { shotUrl } from './logic/fill.js';

const KINDS = { step: 'during filling', needs_you: 'when it stopped', review: 'for your check' };

/** The full view over everything, also over a sheet. */
export function viewer(fill, shots, start) {
  let index = start;
  const picture = h('img', { class: 'bf-full', alt: '', 'data-testid': 'bf-full' });
  const caption = h('span', { class: 'bf-caption', 'data-testid': 'bf-caption' });
  const scroller = h('div', { class: 'bf-scroll' }, picture);
  const step = (by) => show(index + by);
  const previous = button('‹', () => step(-1), { 'aria-label': 'Previous picture' });
  const next = button('›', () => step(1), { 'aria-label': 'Next picture' });
  const zoom = button('100%', () => {
    const full = picture.classList.toggle('bf-natural');
    zoom.textContent = full ? 'Fit width' : '100%';
  });
  const shut = button('✕', () => box.close(), { 'aria-label': 'Close the picture' });
  const box = h(
    'dialog',
    { class: 'bf-viewer', 'aria-label': 'Picture of the form', 'data-testid': 'bf-viewer' },
    h(
      'div',
      { class: 'bf-bar' },
      previous,
      next,
      caption,
      h('span', { class: 'bf-spacer' }),
      zoom,
      shut,
    ),
    scroller,
  );
  function show(n) {
    if (n < 0 || n >= shots.length) return;
    index = n;
    const shot = shots[n];
    picture.src = shotUrl(fill, shot.n);
    picture.alt = `Picture ${n + 1} of the form`;
    caption.textContent = `${n + 1} / ${shots.length}, ${KINDS[shot.kind] ?? shot.kind}`;
    previous.disabled = n === 0;
    next.disabled = n === shots.length - 1;
    scroller.scrollTop = 0;
  }
  // the sheet under this one must not take these keys
  box.addEventListener('keydown', (event) => {
    event.stopPropagation();
    if (event.key === 'ArrowLeft') step(-1);
    else if (event.key === 'ArrowRight') step(1);
    else if (event.key === 'Escape') {
      event.preventDefault();
      box.close();
    }
  });
  box.addEventListener('cancel', (event) => event.stopPropagation());
  box.addEventListener('close', () => box.remove());
  document.body.append(box);
  box.showModal();
  show(start);
  shut.focus();
  return box;
}

const opener = (fill, shots, index, cls) => {
  const shot = shots[index];
  return h(
    'button',
    {
      type: 'button',
      class: cls,
      'aria-label': `Open picture ${index + 1}`,
      onclick: () => viewer(fill, shots, index),
    },
    h('img', { src: shotUrl(fill, shot.n), alt: `Picture ${index + 1} of the form` }),
  );
};

export function pictures(box, fill) {
  const shots = [...(fill.shots ?? [])].sort((a, b) => a.n - b.n);
  if (!shots.length) return clear(box);
  const review = shots.map((shot, i) => (shot.kind === 'review' ? i : -1)).filter((i) => i >= 0);
  return clear(
    box,
    opener(fill.id, shots, shots.length - 1, 'bf-newest'),
    review.length > 1 &&
      h(
        'div',
        { class: 'bf-strip', 'data-testid': 'bf-strip' },
        review.map((i) => opener(fill.id, shots, i, 'bf-thumb')),
      ),
  );
}
