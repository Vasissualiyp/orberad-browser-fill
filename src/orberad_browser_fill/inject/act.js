/* The page helper, second half: the actions. `guardClick` decides in the same script run as the
   click it allows, so the page cannot change in between. */
(function () {
  'use strict';
  const C = window.__orberadFillCore;
  const d = document;
  const NO = { error: 'no such element' };
  const SECRET = { error: 'secret field' };

  const norm = (s) => C.clean(s, 4000).toLowerCase();
  function fire(e, name) {
    e.dispatchEvent(new Event(name, { bubbles: true }));
  }
  const radioLabel = (e) => C.label(e) || String(e.value || '');
  function radioGroup(e) {
    const name = C.at(e, 'name');
    const all = (e.form || e.getRootNode()).querySelectorAll('input[type="radio"]');
    return Array.from(all).filter((r) => !name || C.at(r, 'name') === name);
  }
  function matches(items, text, lab) {
    const want = norm(text);
    const exact = items.filter((i) => norm(lab(i)) === want);
    if (exact.length) return exact;
    return items.filter((i) => want && norm(lab(i)).includes(want));
  }
  function inside(e) {
    const own = Array.from(e.querySelectorAll('*'));
    const shadow = [e, ...own].filter((n) => n.shadowRoot);
    return own.concat(...shadow.map((n) => Array.from(n.shadowRoot.querySelectorAll('*'))));
  }
  // the address of a link that leaves this page or runs a script
  function leaves(a) {
    if (C.tag(a) !== 'a' && C.tag(a) !== 'area') return false;
    if (!a.hasAttribute('href')) return false;
    const to = String(a.href);
    return !(to.includes('#') && to.split('#')[0] === location.href.split('#')[0]);
  }
  function unclickable(e) {
    const around = C.chain(e);
    const controls = around.filter((n) => C.tag(n) === 'label' && n.control).map((n) => n.control);
    const file = (n) => C.tag(n) === 'input' && C.typ(n) === 'file';
    if (['iframe', 'object', 'embed', 'form'].includes(C.tag(e))) return true;
    return around.some(leaves) || around.concat(controls).some(file) || inside(e).some(leaves);
  }
  function covered(e) {
    e.scrollIntoView({ block: 'center', inline: 'center' });
    const r = e.getBoundingClientRect();
    const x = r.left + r.width / 2;
    const y = r.top + r.height / 2;
    const hit = e.getRootNode().elementFromPoint(x, y);
    if (!hit) return true;
    const own = [e];
    if (['radio', 'checkbox'].includes(C.typ(e)) && e.labels) own.push(...e.labels);
    return !own.some((o) => o === hit || o.contains(hit) || C.chain(o).includes(hit));
  }
  // null when `e` may be clicked, else why not
  function guardClick(e, seen, selectors) {
    if (C.isSubmit(e, selectors) || inside(e).some((n) => C.isSubmit(n, selectors)))
      return { error: 'submit' };
    const controls = C.chain(e)
      .filter((n) => C.tag(n) === 'label' && n.control)
      .map((n) => n.control);
    if ([e, ...controls, ...inside(e)].some(C.secret)) return SECRET;
    if (unclickable(e)) return { error: 'not clickable' };
    if (seen) {
      const now = C.buttonish(e) ? C.btnInfo(e, selectors) : C.fieldInfo(e);
      const same = ['tag', 'type', 'text'].every(
        (k) => String(now[k] || '') === String(seen[k] || ''),
      );
      if (!same) return { error: 'changed' };
    }
    return covered(e) ? { error: 'covered' } : null;
  }
  function describe(ref, selectors) {
    const e = C.byRef(ref);
    if (!e) return NO;
    return C.buttonish(e) ? C.btnInfo(e, selectors) : C.fieldInfo(e);
  }
  const active = () => {
    let e = d.activeElement;
    while (e && e.shadowRoot && e.shadowRoot.activeElement) e = e.shadowRoot.activeElement;
    return e;
  };
  function focus(ref) {
    const e = C.byRef(ref);
    if (!e) return NO;
    if (C.secret(e)) return SECRET;
    if (typeof e.focus === 'function') e.focus();
    if (['input', 'textarea'].includes(C.tag(e)) && typeof e.select === 'function') e.select();
    if (active() !== e) return { error: 'the page moved the focus' };
    return C.fieldInfo(e);
  }
  function click(ref, seen, selectors) {
    const e = C.byRef(ref);
    if (!e) return NO;
    const refused = guardClick(e, seen || {}, selectors);
    if (refused) return refused;
    e.click();
    return { ok: true };
  }
  function chooseRadio(e, text, selectors) {
    const group = radioGroup(e);
    const picked = matches(group, text, radioLabel);
    if (!picked.length)
      return {
        error: 'no radio matches',
        options: group.slice(0, C.MAXO).map((o) => C.clean(radioLabel(o), 120)),
      };
    if (!picked[0].checked) {
      const refused = guardClick(picked[0], null, selectors);
      if (refused) return refused;
      picked[0].click();
    }
    return C.fieldInfo(picked[0]);
  }
  function choose(ref, text, selectors) {
    const e = C.byRef(ref);
    if (!e) return NO;
    if (C.secret(e)) return SECRET;
    if (C.combobox(e)) return { combobox: true };
    if (C.tag(e) === 'select') {
      const options = Array.from(e.options);
      const picked = matches(options, text, (o) => o.textContent);
      if (!picked.length)
        return {
          error: 'no option matches',
          options: options.slice(0, C.MAXO).map((o) => C.clean(o.textContent, 120)),
        };
      e.value = picked[0].value;
      fire(e, 'input');
      fire(e, 'change');
      return C.fieldInfo(e);
    }
    if (C.tag(e) === 'input' && C.typ(e) === 'radio') return chooseRadio(e, text, selectors);
    return { error: 'not a select,radio or combobox' };
  }
  function pickOption(text, selectors) {
    const shown = C.qa('[role="option"]').filter(C.vis);
    const picked = matches(shown, text, (o) => o.textContent);
    const options = shown.slice(0, C.MAXO).map((o) => C.clean(o.textContent, 120));
    if (picked.length !== 1)
      return { error: picked.length ? 'several options match' : 'no option matches', options };
    const refused = guardClick(picked[0], null, selectors);
    if (refused) return refused;
    picked[0].click();
    return { ok: true };
  }
  function check(ref, on, selectors) {
    const e = C.byRef(ref);
    if (!e) return NO;
    if (C.secret(e)) return SECRET;
    if (C.tag(e) !== 'input' || !['checkbox', 'radio'].includes(C.typ(e)))
      return { error: 'not a checkbox or radio' };
    if (!!e.checked !== !!on) {
      const refused = guardClick(e, null, selectors);
      if (refused) return refused;
      e.click();
    }
    return C.fieldInfo(e);
  }
  function clear(ref) {
    const e = C.byRef(ref);
    if (!e) return NO;
    const t = C.tag(e);
    if (t !== 'input' && t !== 'textarea') return { error: 'not a text field' };
    if (C.secret(e)) return SECRET;
    const proto = t === 'input' ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(e, '');
    fire(e, 'input');
    fire(e, 'change');
    return C.fieldInfo(e);
  }
  function fieldValue(e) {
    let v =
      C.tag(e) === 'select'
        ? e.selectedIndex >= 0
          ? e.options[e.selectedIndex].textContent
          : ''
        : e.value || '';
    if (!v && C.combobox(e)) v = C.choiceOf(e);
    return String(v || '');
  }
  function fieldValues(max) {
    const lim = parseInt(max, 10) > 0 ? parseInt(max, 10) : 6000;
    const out = {};
    for (const e of C.qa('[data-orberad-ref]')) {
      if (!C.fieldish(e) || C.sensitive(e) || ['checkbox', 'radio', 'file'].includes(C.typ(e)))
        continue;
      out[C.at(e, 'data-orberad-ref')] = fieldValue(e).slice(0, lim);
    }
    return out;
  }
  function unmask() {
    for (const box of C.qa('[data-orberad-mask]')) box.remove();
    for (const frame of C.qa('[data-orberad-hid]')) {
      frame.style.visibility = C.at(frame, 'data-orberad-hid');
      frame.removeAttribute('data-orberad-hid');
    }
  }
  function cover(e) {
    const r = e.getBoundingClientRect();
    const box = d.createElement('div');
    box.setAttribute('data-orberad-mask', '1');
    const top = e.closest && e.closest('dialog[open],:popover-open');
    const x = top ? r.left : r.left + (window.scrollX || 0);
    const y = top ? r.top : r.top + (window.scrollY || 0);
    // set one by one through the object model: a page's style policy does not apply to it
    Object.assign(box.style, {
      position: top ? 'fixed' : 'absolute',
      left: x + 'px',
      top: y + 'px',
      width: r.width + 'px',
      height: r.height + 'px',
      background: '#000',
      zIndex: '2147483647',
      pointerEvents: 'none',
    });
    (top || d.body || d.documentElement).appendChild(box);
  }
  function mask(on) {
    unmask();
    if (!on) return { ok: true, boxes: 0 };
    const hidden = C.qa('input,select,textarea,[role="combobox"]').filter(
      (e) => C.vis(e) && (C.sensitive(e) || C.secret(e)),
    );
    hidden.forEach(cover);
    for (const frame of C.qa('iframe,frame')) {
      let own = false;
      try {
        own = !!frame.contentDocument;
      } catch (err) {
        own = !err;
      }
      if (own) continue;
      if (!frame.hasAttribute('data-orberad-hid'))
        frame.setAttribute('data-orberad-hid', frame.style.visibility || '');
      frame.style.visibility = 'hidden';
    }
    return { ok: true, boxes: hidden.length };
  }
  function findSubmit(selectors) {
    return C.qa('*')
      .filter(
        (e) =>
          C.buttonish(e) || C.tag(e) === 'input' || (selectors || []).some((s) => e.matches(s)),
      )
      .filter((e) => C.vis(e) && C.isSubmit(e, selectors))
      .slice(0, 40)
      .map((e) => C.btnInfo(e, selectors));
  }
  function activeInfo(selectors) {
    const e = active();
    if (!e || e === d.body || e === d.documentElement) return null;
    return C.buttonish(e) ? C.btnInfo(e, selectors) : C.fieldInfo(e);
  }
  function scrollBy(dy) {
    const amount = typeof dy === 'number' && isFinite(dy) ? dy : window.innerHeight || 0;
    const before = window.scrollY || 0;
    window.scrollBy(0, amount);
    const height = Math.max(
      (d.documentElement && d.documentElement.scrollHeight) || 0,
      (d.body && d.body.scrollHeight) || 0,
    );
    return { y: window.scrollY || 0, before, max: Math.max(0, height - (window.innerHeight || 0)) };
  }
  function safe(fn) {
    return function () {
      try {
        return fn.apply(null, arguments);
      } catch (e) {
        return { error: String((e && e.message) || e || 'error').slice(0, 200) };
      }
    };
  }
  const exported = {
    snapshot: C.snapshot,
    describe,
    focus,
    click,
    choose,
    pickOption,
    check,
    clear,
    fieldValues,
    mask,
    findSubmit,
    pageText: C.pageText,
    activeInfo,
    scrollBy,
    isSubmit: C.isSubmit,
    sensitive: C.sensitive,
  };
  // `element` hands the node itself to the driver, for choosing a file
  window.__orberadFill = {
    v: 1,
    sentinel: 'orberad-fill-helper-1',
    element: (ref) => C.byRef(ref),
  };
  for (const [name, fn] of Object.entries(exported)) window.__orberadFill[name] = safe(fn);
})();
