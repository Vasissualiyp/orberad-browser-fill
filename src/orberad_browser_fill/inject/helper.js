/* The page helper, first half: it reads the page. It runs in an isolated world, mirrors the rules of
   policy.py and never takes a script from the outside; act.js holds the actions. */
(function () {
  'use strict';
  const SUBMIT_TEXT =
    /^(submit|apply|send|finish|complete|confirm)( (my|your|the))?( application| now)?[.!]?$/;
  const AUTOCOMPLETE = /^(one-time-code|current-password|new-password|cc-.+)$/i;
  const SENSITIVE =
    /(pass(word|code)?|otp|one.?time|verification|confirm(?:ation)? code|security (?:code|answer)|access code|\bpin\b|enter (?:the )?code|\bssn\b|\bsin\b|social insurance|social security|credit card|cvv|routing|iban)/i;
  const CAPTCHA_SRC =
    /(google\.com\/recaptcha|recaptcha\.net|hcaptcha\.com|challenges\.cloudflare\.com)/i;
  const CAPTCHA_BOX =
    '.g-recaptcha,.h-captcha,.cf-turnstile,[data-sitekey],[id*="captcha" i],[class*="captcha" i]';
  const OTP = /(otp|one.?time|verification code)/i;
  const MAXT = 4000;
  const MAXF = 200;
  const MAXB = 60;
  const MAXO = 60;
  const d = document;
  let nextRef = 1;

  // every open shadow root below `node`, `node` first; closed roots cannot be seen
  function roots(node, out) {
    out.push(node);
    for (const el of node.querySelectorAll('*')) if (el.shadowRoot) roots(el.shadowRoot, out);
    return out;
  }
  function qa(selector) {
    return roots(d, []).flatMap((r) => Array.from(r.querySelectorAll(selector)));
  }
  const at = (e, n) => e.getAttribute(n) || '';
  const clean = (s, n) =>
    String(s == null ? '' : s)
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, n);
  const tag = (e) => (e.tagName || '').toLowerCase();
  const typ = (e) => (at(e, 'type') || (tag(e) === 'input' ? 'text' : '')).toLowerCase();
  function vis(e) {
    if (!e || !e.getBoundingClientRect) return false;
    const r = e.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) return false;
    const cs = getComputedStyle(e);
    return cs.visibility !== 'hidden' && cs.display !== 'none' && cs.opacity !== '0';
  }
  // the element above, out of a shadow root to its host
  const above = (e) => e.parentElement || (e.getRootNode() && e.getRootNode().host) || null;
  function chain(e) {
    const out = [];
    for (let n = e; n && out.length < 500; n = above(n)) out.push(n);
    return out;
  }
  function refFor(e) {
    let r = at(e, 'data-orberad-ref');
    if (r && /^e\d+$/.test(r)) return r;
    r = 'e' + nextRef++;
    e.setAttribute('data-orberad-ref', r);
    return r;
  }
  // exactly one element may carry a ref: a page that copies one gets "no such element"
  function byRef(ref) {
    if (typeof ref !== 'string' || !/^e\d{1,6}$/.test(ref)) return null;
    const found = qa('[data-orberad-ref="' + ref + '"]');
    return found.length === 1 ? found[0] : null;
  }
  function labelledBy(e) {
    const root = e.getRootNode();
    return at(e, 'aria-labelledby')
      .trim()
      .split(/\s+/)
      .filter(Boolean)
      .map((id) => root.getElementById && root.getElementById(id))
      .filter(Boolean)
      .map((t) => t.textContent)
      .join(' ');
  }
  function heading(e) {
    let best = null;
    for (const h of e.getRootNode().querySelectorAll('legend,h1,h2,h3,h4,h5,h6')) {
      if (h === e || h.contains(e) || e.contains(h)) continue;
      if (h.compareDocumentPosition(e) & 4) best = h;
    }
    return best ? best.textContent : '';
  }
  // what a label says itself: not the choices or the text of the control standing inside it
  function ownWords(node) {
    if (node.nodeType === 3) return node.data;
    if (node.nodeType !== 1 || node.matches('select,textarea,datalist,script,style')) return '';
    return Array.from(node.childNodes, ownWords).join('');
  }
  function legend(e) {
    const box = e.closest && e.closest('fieldset');
    const found = box && box.querySelector('legend');
    return found ? clean(found.textContent, 200) : '';
  }
  function label(e) {
    let text = '';
    if (e.id) {
      const all = Array.from(e.getRootNode().querySelectorAll('label[for]'));
      const own = all.find((l) => at(l, 'for') === e.id);
      if (own) text = ownWords(own);
    }
    if (!text && e.closest) {
      const w = e.closest('label');
      if (w) text = ownWords(w);
    }
    text = text || at(e, 'aria-label') || labelledBy(e) || heading(e);
    return clean(text, 200);
  }
  function buttonish(e) {
    const t = tag(e);
    const role = at(e, 'role').toLowerCase();
    if (t === 'button' || (t === 'a' && e.hasAttribute('href'))) return true;
    if (t === 'input' && ['submit', 'button', 'image', 'reset'].includes(typ(e))) return true;
    return role === 'button' || role === 'link';
  }
  function fieldish(e) {
    if (buttonish(e)) return false;
    const t = tag(e);
    if (t === 'input') return typ(e) !== 'hidden';
    if (t === 'select' || t === 'textarea') return true;
    return at(e, 'role').toLowerCase() === 'combobox';
  }
  const combobox = (e) =>
    at(e, 'role').toLowerCase() === 'combobox' ||
    (tag(e) === 'input' &&
      !!(e.closest && e.closest('[class*="react-select"],[class*="select__control"]')));
  const btnText = (e) => clean(tag(e) === 'input' ? e.value : e.textContent, 120);
  function sensitive(e) {
    if (tag(e) === 'input' && typ(e) === 'password') return true;
    if (AUTOCOMPLETE.test(at(e, 'autocomplete').trim())) return true;
    return SENSITIVE.test(at(e, 'name') + ' ' + at(e, 'id') + ' ' + label(e));
  }
  const isOtp = (e, lab) =>
    at(e, 'autocomplete').toLowerCase() === 'one-time-code' ||
    OTP.test(at(e, 'name') + ' ' + String(e.id || '') + ' ' + lab);
  function isCaptcha(e) {
    if (chain(e).some((n) => n.matches(CAPTCHA_BOX))) return true;
    return /captcha/i.test(at(e, 'name') + ' ' + label(e));
  }
  // a password, a code or a captcha: nothing is ever typed, chosen or clicked there
  function secret(e) {
    if (isCaptcha(e)) return true;
    return (tag(e) === 'input' || tag(e) === 'textarea') && (sensitive(e) || isOtp(e, label(e)));
  }
  function selected(e, selectors) {
    try {
      return selectors.some((s) => e.matches(s));
    } catch (err) {
      return !!err; // a selector the page cannot read: everything counts
    }
  }
  function sends(e, selectors) {
    if (!e || !e.tagName) return false;
    const t = tag(e);
    const y = typ(e);
    if (t === 'input' && (y === 'submit' || y === 'image')) return true;
    const inForm = !!e.form || (e.hasAttribute && e.hasAttribute('form'));
    if (t === 'button' && (y === 'submit' || (y !== 'button' && y !== 'reset' && inForm)))
      return true;
    if (selected(e, selectors)) return true;
    const role = at(e, 'role').toLowerCase();
    const press = t === 'button' || t === 'a' || (t === 'input' && y === 'button');
    if (!press && role !== 'button') return false;
    const texts = [btnText(e), clean(at(e, 'aria-label'), 200)];
    return texts.some((text) => SUBMIT_TEXT.test(text.toLowerCase()));
  }
  // the element, everything around it, and the control of a label it is or stands in
  function isSubmit(e, selectors) {
    const around = e && e.tagName ? chain(e) : [];
    const controls = around.filter((n) => tag(n) === 'label' && n.control).map((n) => n.control);
    return around.concat(controls).some((n) => sends(n, selectors || []));
  }
  function choiceOf(e) {
    const box = e.closest('[class*="select__control"]');
    const single = box && box.querySelector('[class*="single-value"]');
    return single ? single.textContent : '';
  }
  function filled(e, y, value, sens) {
    if (y === 'file') return !!(e.files && e.files.length);
    if (y === 'radio' || y === 'checkbox') return !!e.checked;
    return !!(value || (sens && e.value));
  }
  function fieldInfo(e) {
    const t = tag(e);
    const y = typ(e);
    const sens = sensitive(e);
    let value = '';
    if (!sens) {
      if (t === 'select' || t === 'textarea') value = e.value || '';
      else if (t === 'input') value = y === 'file' ? '' : e.value || '';
      if (!value && combobox(e)) value = choiceOf(e);
      value = String(value).slice(0, 500);
    }
    const options =
      t === 'select'
        ? Array.from(e.options)
            .slice(0, MAXO)
            .map((o) => clean(o.textContent, 120))
        : [];
    return {
      ref: refFor(e),
      tag: t,
      type: y,
      label: label(e),
      name: at(e, 'name').slice(0, 80),
      id: String(e.id || at(e, 'id')).slice(0, 80),
      autocomplete: at(e, 'autocomplete').slice(0, 40),
      required: !!(e.required || at(e, 'aria-required').toLowerCase() === 'true'),
      value: value,
      filled: filled(e, y, value, sens),
      group: y === 'radio' || y === 'checkbox' ? legend(e) : '',
      options: options,
      checked: !!e.checked,
      disabled: !!e.disabled,
      multiple: !!e.multiple,
      accept: t === 'input' && y === 'file' ? at(e, 'accept').slice(0, 80) : '',
      sensitive: sens,
      secret: secret(e),
      in_password_form: !!(e.form && e.form.querySelector('input[type="password"]')),
      combobox: combobox(e),
    };
  }
  function btnInfo(e, selectors) {
    const t = tag(e);
    return {
      ref: refFor(e),
      tag: t,
      type: typ(e),
      text: btnText(e),
      role: at(e, 'role').slice(0, 40),
      aria_label: at(e, 'aria-label').slice(0, 200),
      in_form: !!(e.form || e.closest('form')),
      href: t === 'a' ? String(e.href || at(e, 'href') || '').slice(0, 300) : '',
      submit: isSubmit(e, selectors),
      secret: secret(e),
      in_password_form: chain(e).some(
        (n) => tag(n) === 'form' && !!n.querySelector('input[type="password"]'),
      ),
    };
  }
  const frames = () => qa('iframe,frame').map((f) => ({ src: at(f, 'src').slice(0, 300) }));
  function hasCaptcha() {
    if (qa('iframe[src],frame[src]').some((f) => CAPTCHA_SRC.test(at(f, 'src')))) return true;
    return qa(CAPTCHA_BOX).some(vis);
  }
  function errors() {
    const out = [];
    const shown =
      '[role="alert"],[aria-live="assertive"],.error,.errors,.field-error,.error-message,[data-error]';
    for (const e of qa(shown)) {
      if (out.length >= 20) break;
      if (!vis(e)) continue;
      const text = clean(e.textContent || at(e, 'data-error'), 200);
      if (text && !out.includes(text)) out.push(text);
    }
    return out;
  }
  function dedupe() {
    const seen = new Set();
    for (const e of qa('[data-orberad-ref]')) {
      const r = at(e, 'data-orberad-ref');
      const n = parseInt(r.slice(1), 10);
      if (n >= nextRef) nextRef = n + 1;
      if (seen.has(r)) e.removeAttribute('data-orberad-ref');
      else seen.add(r);
    }
  }
  function pageText(n) {
    let lim = parseInt(n, 10);
    if (!(lim >= 0)) lim = MAXT;
    const parts = roots(d, []).map((r) => (r === d ? d.body && d.body.innerText : r.textContent));
    return parts.filter(Boolean).join('\n').slice(0, lim);
  }
  function snapshot(max, selectors) {
    dedupe();
    const maxF = Math.min(parseInt(max, 10) > 0 ? parseInt(max, 10) : MAXF, MAXF);
    const fields = [];
    const buttons = [];
    let password = false;
    let otp = false;
    for (const e of qa(
      'input,select,textarea,button,a,[role="button"],[role="combobox"],[role="link"]',
    )) {
      if (!vis(e)) continue;
      if (fieldish(e)) {
        refFor(e);
        if (fields.length >= maxF) continue;
        const f = fieldInfo(e);
        fields.push(f);
        password = password || f.type === 'password';
        otp = otp || isOtp(e, f.label);
      } else if (buttonish(e)) {
        refFor(e);
        if (buttons.length < MAXB) buttons.push(btnInfo(e, selectors));
      }
    }
    return {
      url: location.href,
      title: d.title || '',
      fields: fields,
      buttons: buttons,
      frames: frames(),
      captcha: hasCaptcha(),
      password: password,
      otp: otp,
      text: pageText(MAXT),
      errors: errors(),
    };
  }
  window.__orberadFillCore = {
    qa,
    at,
    clean,
    tag,
    typ,
    vis,
    chain,
    byRef,
    label,
    buttonish,
    fieldish,
    combobox,
    sensitive,
    secret,
    isSubmit,
    fieldInfo,
    btnInfo,
    choiceOf,
    pageText,
    snapshot,
    MAXO,
  };
})();
