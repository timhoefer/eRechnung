/* Edits stay local until saved; deleting a template requires explicit confirmation. */
(function () {
  'use strict';
  const equal = (a, b) => JSON.stringify(Object.keys(a).sort().map(k => [k, a[k]])) === JSON.stringify(Object.keys(b).sort().map(k => [k, b[k]]));
  // Keep archived settings readable; newly edited designs use a fixed left address.
  const editableSettings = settings => ({ ...settings, recipient_position: 'left' });
  function saveAction(template, settings, name, copy) {
    if (copy) return 'create';
    const bundled = template.bundled || template.id === 'standard';
    if (equal(settings, template.settings) && (bundled || name.trim() === template.name)) return 'assign';
    return bundled ? 'create' : 'update';
  }
  // Settings are flat scalar values. Keep independent snapshots, bounded to
  // this editing session; consecutive input events can form one undo step.
  function createHistory(limit = 100) {
    let past = [], future = [], present = {}, group = null;
    return {
      get canUndo() { return past.length > 0; },
      get canRedo() { return future.length > 0; },
      reset(value) { past = []; future = []; present = { ...value }; group = null; },
      breakGroup() { group = null; },
      push(value, inputGroup = null) {
        if (equal(value, present)) return;
        if (!inputGroup || inputGroup !== group) {
          past.push(present);
          if (past.length > limit) past.shift();
        } else if (past.length && equal(value, past[past.length - 1])) {
          // Typing and then using native text undo can cancel the whole edit.
          past.pop(); inputGroup = null;
        }
        present = { ...value }; future = []; group = inputGroup;
      },
      undo() {
        if (!past.length) return null;
        future.push(present); present = past.pop(); group = null;
        return { ...present };
      },
      redo() {
        if (!future.length) return null;
        past.push(present); present = future.pop(); group = null;
        return { ...present };
      }
    };
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = { equal, saveAction, createHistory, editableSettings };
  if (typeof document === 'undefined' || !window.INVOICE_DESIGNER) return;
  const config = window.INVOICE_DESIGNER, text = key => config.text['design_' + key];
  const $ = id => document.getElementById('design-' + id);
  const dialog = document.getElementById('invoice-designer');
  if (!dialog) return;
  let state, selected, draft, baseline, busy = false, loading = false;
  let activeTab = 'editor', section = 'global', focused = false, pdfVisible = false, pendingDiscard = null;
  let pendingDelete = null;
  let selectedPage = 1;
  let designIssuer = config.issuer;
  const previewCache = new Map();
  const history = createHistory();
  let hoveredModule = null, keyboardModule = null;
  let retainedView = null, preservePreview = false, htmlPending = false;
  let scaleGeneration = 0, zoomAnimation;
  let previewAbort, loadAbort, previewTimer, generation = 0, displayedGeneration = 0, pdfUrl = null;
  const current = () => state.templates.find(t => t.id === selected);
  const compactClosing = () => draft.footer_position === 'flow' && draft.footer === 'compact';
  // Remember the closing's choice while trying a page footer. Object spread
  // keeps this key in undo snapshots, JSON excludes it from preview and save.
  const closingVersion = Symbol('closingVersion');
  // Upgrading only the footer of a bundled layout assigns the current preset.
  // Keep the original as the baseline for undo and section reset.
  function targetTemplate() {
    const source = current();
    return source.successor && draft.footer_version === '2'
      ? state.templates.find(t => t.id === source.successor) : source;
  }
  const snapshot = () => JSON.stringify([selected, draft, $('name').value, $('copy').checked]);
  const dirty = () => !!state && snapshot() !== baseline;
  const action = () => saveAction(targetTemplate(), draft, $('name').value, $('copy').checked);
  function issuerUrl(url) {
    const target = new URL(url, location.href);
    target.searchParams.set('issuer', designIssuer);
    return target.href;
  }
  function syncIssuer() {
    if ($('issuer')) {
      $('issuer').value = designIssuer;
      $('issuer').disabled = busy || !!pendingDiscard;
    }
    const other = designIssuer !== config.issuer;
    $('sample').querySelector('[value="current"]').disabled = other;
    $('sample-issuer-hint').hidden = !other;
    if (state) {
      const logo = state.issuer.logo || '';
      $('logo-preview').querySelector('[value="issuer"]').textContent = text(logo ? 'logo_issuer' : 'logo_no_issuer');
      $('issuer-logo').hidden = !logo;
      if (logo) $('issuer-logo').src = logo; else $('issuer-logo').removeAttribute('src');
      $('logo-empty').hidden = !!logo; $('logo-remove').hidden = !logo;
      $('logo-upload').textContent = text(logo ? 'logo_replace' : 'logo_choose');
    }
  }
  function error(message, conflict = false) {
    $('error').hidden = !message; $('error-text').textContent = message || '';
    $('reload').hidden = !conflict;
  }
  function setBusy(value) {
    busy = value;
    const controls = dialog.querySelector('.design-controls');
    controls.hidden = !state;
    controls.inert = value || !state;
    dialog.querySelectorAll('[data-design-tab]').forEach(tab => { tab.disabled = value || !state; });
    $('save').disabled = value || !state; $('close').disabled = value && !loading;
    $('preview-back').disabled = value || !state;
    syncHistory();
    syncIssuer();
  }
  function syncHistory() {
    $('undo').disabled = busy || !state || !!pendingDiscard || !history.canUndo;
    $('redo').disabled = busy || !state || !!pendingDiscard || !history.canRedo;
  }
  function sync() {
    if (!state) return;
    dialog.querySelectorAll('[data-property]').forEach(button => {
      const property = button.dataset.property;
      const value = property === 'page_footer_style' && draft.footer_position !== 'page' ? 'off' : draft[property];
      button.setAttribute('aria-pressed', String(value === button.dataset.value));
    });
    dialog.querySelectorAll('[data-property="recipient_align"]').forEach(button => {
      button.disabled = draft.header !== 'right';
    });
    $('recipient-alignment').hidden = draft.header !== 'right';
    const senderBlock = ['right', 'split'].includes(draft.header);
    $('sender-alignment').hidden = !senderBlock;
    $('logo-alignment').hidden = draft.header === 'split';
    dialog.querySelectorAll('[data-property="logo_align"]').forEach(button => { button.disabled = draft.header === 'split'; });
    $('logo-vertical-alignment').hidden = draft.header !== 'split';
    dialog.querySelectorAll('[data-property="logo_vertical_align"]').forEach(button => { button.disabled = draft.header !== 'split'; });
    $('compact-alignment').hidden = draft.header !== 'line';
    dialog.querySelectorAll('[data-property="compact_align"]').forEach(button => { button.disabled = draft.header !== 'line'; });
    $('details-alignment').hidden = draft.details === 'left';
    $('details-position').hidden = draft.details !== 'right';
    dialog.querySelectorAll('[data-property="details_position"]').forEach(button => { button.disabled = draft.details !== 'right'; });
    $('details-vertical-alignment').hidden = draft.details !== 'row';
    dialog.querySelectorAll('[data-property="details_vertical_align"]').forEach(button => { button.disabled = draft.details !== 'row'; });
    $('details-alignment-title').textContent = text(draft.details === 'row' ? 'dates_align' : 'details_align');
    const dateLabels = $('date-labels');
    dateLabels.disabled = dateLabels.parentElement.hidden = draft.details === 'left' || draft.details_align !== 'left';
    dateLabels.checked = draft.date_labels === 'on';
    const sharesSenderEdge = draft.details === 'row' ||
      (draft.details === 'right' && draft.details_position === 'right' && draft.date_labels !== 'on');
    $('details-alignment-hint').hidden = !senderBlock || draft.sender_align !== 'left' || draft.details_align !== 'left' || !sharesSenderEdge;
    dialog.querySelectorAll('[data-line-property]').forEach(control => { control.value = draft[control.dataset.lineProperty]; });
    $('legacy-font').hidden = ['sans', 'serif'].includes(draft.font);
    $('page-footer-line').disabled = draft.footer_position !== 'page';
    dialog.querySelectorAll('[data-line-controls]').forEach(group => {
      const block = group.dataset.lineControls;
      const enabled = draft[block + '_line'] !== 'none' && (block !== 'page_footer' || draft.footer_position === 'page');
      group.hidden = !enabled;
      group.style.setProperty('--design-line-weight', draft[block + '_line_weight']);
      group.querySelectorAll('.design-line-sample circle').forEach(dot => dot.setAttribute('r', Number(draft[block + '_line_weight']) / 2));
      group.querySelectorAll('select, button').forEach(control => { control.disabled = !enabled; });
    });
    $('details-line-alignment').hidden = draft.details_line_width === '100';
    $('details-line-align').disabled = draft.details_line === 'none' || draft.details_line_width === '100';
    $('page-footer-settings').hidden = draft.footer_position !== 'page';
    const compactFooter = draft.footer_position === 'page' && draft.page_footer_style === 'compact';
    $('page-footer-alignment').hidden = !compactFooter;
    dialog.querySelectorAll('[data-property="page_footer_align"]').forEach(button => { button.disabled = !compactFooter; });
    const columnFooter = draft.footer_position === 'page' && !compactFooter;
    const modern = draft.footer_version === '2';
    const canUpgrade = current().settings.footer_version === '1';
    $('legacy-footer').hidden = !canUpgrade || compactClosing();
    $('try-closing').parentElement.hidden = !canUpgrade || !compactClosing();
    $('try-footer').checked = $('try-closing').checked = modern;
    dialog.querySelector('[data-property="page_footer_style"][data-value="four_columns"]').hidden = !modern;
    const twoColumns = modern && columnFooter && draft.page_footer_style === 'two_columns';
    $('page-footer-bank-alignment').hidden = !twoColumns;
    dialog.querySelectorAll('[data-property="page_footer_bank_align"]').forEach(button => { button.disabled = !twoColumns; });
    const labels = $('page-footer-bank-labels');
    labels.disabled = labels.parentElement.hidden = !twoColumns || draft.page_footer_bank_align !== 'left';
    labels.checked = draft.page_footer_bank_labels === 'on';
    $('page-footer-vertical-alignment').hidden = !columnFooter;
    dialog.querySelectorAll('[data-property="page_footer_vertical_align"]').forEach(button => { button.disabled = !columnFooter; });
    $('closing-layout').hidden = draft.footer_position === 'page';
    dialog.querySelectorAll('[data-property="footer"]').forEach(button => {
      button.disabled = draft.footer_position === 'page';
      if (button.disabled) button.setAttribute('aria-describedby', 'design-closing-layout-hint');
      else button.removeAttribute('aria-describedby');
    });
    $('closing-layout-hint').hidden = draft.footer_position !== 'page';
    const positionedSignoff = draft.footer_position === 'page' || draft.footer !== 'columns';
    $('signoff-position').hidden = !positionedSignoff;
    dialog.querySelectorAll('[data-property="signoff_position"]').forEach(button => { button.disabled = !positionedSignoff; });
    if ($('signoff').value !== draft.signoff) $('signoff').value = draft.signoff;
    $('table-stripes').checked = draft.table_stripes === 'on';
    $('color').value = draft.accent;
    // Keep an incomplete hex value visible until corrected or explicitly replaced.
    if (!$('color-text').hasAttribute('aria-invalid')) $('color-text').value = draft.accent;
    dialog.querySelectorAll('[data-color]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.color.toLowerCase() === draft.accent.toLowerCase())));
    const others = current().used_by.filter(p => p.id !== designIssuer);
    $('used-by').textContent = current().used_by.length ? text('used_by') + ': ' + current().used_by.map(p => p.label).join(', ') : '';
    $('shared-row').hidden = !others.length || action() !== 'update';
    $('save').textContent = text(action() === 'assign' ? 'assign' : 'apply');
    $('status').textContent = text(dirty() ? 'pending' : 'clean');
    $('name').disabled = current().bundled && action() === 'assign';
    $('reset').disabled = selected === 'standard' && action() === 'assign';
    $('reset-section').disabled = !sectionProperties().some(key => draft[key] !== current().settings[key]);
    const target = targetTemplate();
    $('template-description').textContent = target.description || '';
    $('template-description').hidden = !target.description;
    $('delete-row').hidden = !!current().bundled;
    $('original-hint').hidden = !current().bundled;
    dialog.querySelectorAll('[data-template-id]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.templateId === target.id)));
    syncHistory();
  }
  function renderTemplates() {
    $('bundled-templates').replaceChildren(); $('own-templates').replaceChildren();
    for (const template of state.templates) {
      const button = document.createElement('button');
      button.type = 'button'; button.className = 'design-template-choice'; button.dataset.templateId = template.id;
      button.title = template.successor ? template.name + ' · 1.5.1' : template.name;
      const name = document.createElement('span'); name.className = 'design-template-name'; name.textContent = button.title;
      const check = document.createElement('span'); check.className = 'design-template-check'; check.append($('check-icon').content.cloneNode(true));
      button.append(name, check);
      button.addEventListener('click', () => switchTemplate(template.id));
      if (template.description) button.setAttribute('aria-description', template.description);
      $(template.bundled ? 'bundled-templates' : 'own-templates').append(button);
    }
    $('empty-templates').hidden = state.templates.some(template => !template.bundled);
  }
  function choose(identity) {
    selected = identity; const template = current();
    draft = editableSettings(template.settings);
    history.reset(draft); $('history-status').textContent = '';
    $('name').value = identity === 'standard' ? text('new_name') : template.name;
    $('copy').checked = false; $('shared').checked = false;
    $('color-text').removeAttribute('aria-invalid'); $('name').removeAttribute('aria-invalid');
    error(''); sync(); showHtml(); preview(false);
  }
  async function readResponse(response, fallback = 'save_failed') {
    let result;
    try { result = await response.json(); } catch (_) { throw new Error(text(fallback)); }
    if (!response.ok) { const e = new Error(result.error || text(fallback)); e.conflict = response.status === 409; throw e; }
    return result;
  }
  function refreshInvoiceDesign(result) {
    // Never acknowledge an intervening edit when the designer opens later.
    const revision = document.querySelector('#invoice-form [name="design_revision"]');
    if (!result.editor_change || revision.value !== result.editor_change.before) return;
    revision.value = result.editor_change.after;
    document.getElementById('export-design-conflict').hidden = true;
    if (typeof window.updatePreview === 'function') window.updatePreview(true);
  }
  function cancelDelete() {
    if (busy) return;
    pendingDelete = null; $('delete-dialog').close();
    // WebKit does not focus buttons clicked with a pointer, so the native
    // dialog cannot reliably restore focus to its opener on its own.
    $('delete').focus();
  }
  $('delete').addEventListener('click', () => {
    if (busy || !state || pendingDiscard || current().bundled) return;
    const template = current();
    pendingDelete = { id: template.id, revision: state.revision, scope: state.scope };
    $('delete-name').textContent = template.name;
    $('delete-usage').textContent = text(template.used_by.length ? 'delete_used' : 'delete_unused');
    $('delete-users').replaceChildren(...template.used_by.map(issuer => {
      const item = document.createElement('li'); item.textContent = issuer.label; return item;
    }));
    $('delete-users').hidden = !template.used_by.length;
    $('delete-unsaved').hidden = action() === 'assign';
    $('delete-dialog').showModal(); $('delete-cancel').focus();
  });
  $('delete-cancel').addEventListener('click', cancelDelete);
  $('delete-dialog').addEventListener('cancel', e => {
    e.preventDefault(); e.stopPropagation(); cancelDelete();
  });
  $('delete-confirm').addEventListener('click', async () => {
    if (busy || !pendingDelete) return;
    setBusy(true); error('');
    $('delete-cancel').disabled = true; $('delete-confirm').disabled = true;
    try {
      const result = await readResponse(await fetch(issuerUrl(config.saveUrl), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...pendingDelete, action: 'delete', confirm_delete: true, editor_issuer: config.issuer })
      }), 'delete_failed');
      state = result; pendingDelete = null; $('delete-dialog').close();
      previewCache.clear(); renderTemplates(); choose(state.assigned);
      baseline = snapshot(); selectSection('global'); selectTab('templates'); sync();
      $('status').textContent = text('deleted');
      refreshInvoiceDesign(result);
    } catch (e) {
      pendingDelete = null; $('delete-dialog').close();
      error(e instanceof TypeError ? text('delete_failed') : e.message, e.conflict);
    } finally {
      setBusy(false);
      $('delete-cancel').disabled = false; $('delete-confirm').disabled = false;
      // The deleted button is no longer available as the modal's focus return.
      dialog.querySelector('[data-template-id][aria-pressed="true"]')?.focus();
    }
  });
  async function load() {
    loading = true; state = null; setBusy(true); error('');
    clearPreview();
    $('status').textContent = '';
    $('logo-status').textContent = ''; $('logo-file').value = '';
    if (loadAbort) loadAbort.abort();
    const ctrl = new AbortController(); loadAbort = ctrl;
    try {
      const result = await readResponse(await fetch(issuerUrl(config.stateUrl), { cache: 'no-store', signal: ctrl.signal }));
      if (ctrl.signal.aborted || !dialog.open) return;
      // The form updates its scope after a confirmed directory move in this window.
      if (result.scope !== (window.ISSUER_SCOPE ?? config.scope) || result.issuer.id !== designIssuer) throw Object.assign(new Error(text('conflict')), { conflict: true });
      state = result;
      renderTemplates();
      choose(state.assigned); baseline = snapshot(); sync();
    } catch (e) { if (e.name !== 'AbortError') error(e.message, true); }
    finally { if (loadAbort === ctrl) { loading = false; setBusy(false); } }
  }
  function askDiscard(callback) {
    if (!dirty()) return callback();
    pendingDiscard = callback; $('discard').hidden = false; $('save').hidden = true; $('status').hidden = true;
    syncHistory(); syncIssuer();
    $('keep').focus();
  }
  function clearDiscard() { pendingDiscard = null; $('discard').hidden = true; $('save').hidden = false; $('status').hidden = false; syncHistory(); syncIssuer(); }
  function clearPreview() {
    zoomAnimation?.cancel(); zoomAnimation = null; scaleGeneration++; $('paper').style.transform = '';
    clearTimeout(previewTimer); previewAbort?.abort(); generation++;
    if (pdfUrl) URL.revokeObjectURL(pdfUrl); pdfUrl = null; $('pdf-frame').removeAttribute('src');
    $('frame').removeAttribute('srcdoc');
    previewCache.clear(); retainedView = null; htmlPending = false;
    pdfVisible = false; showHtml();
    $('preview-status').textContent = '';
    $('logo-placeholder').hidden = true;
    $('issuer-logo').hidden = true; $('issuer-logo').removeAttribute('src');
  }
  function close() {
    loadAbort?.abort(); clearPreview();
    state = null; baseline = null; clearDiscard(); dialog.close(); $('open').focus();
  }
  $('open').addEventListener('click', () => {
    designIssuer = config.issuer;
    previewCache.clear();
    dialog.showModal(); selectSection('global'); focused = false; showHtml(); $('sample').value = 'short'; $('sample-extra').checked = false; $('sample-extra').disabled = false; $('logo-preview').value = 'issuer'; $('logo-notice').hidden = true; clearDiscard(); load();
    $('canvas').scrollTo({ top: 0, left: 0 }); dialog.querySelector('.design-controls').scrollTop = 0;
  });
  $('close').addEventListener('click', () => { if (!busy || loading) askDiscard(close); });
  dialog.addEventListener('cancel', e => { e.preventDefault(); if (!busy || loading) askDiscard(close); });
  $('keep').addEventListener('click', clearDiscard);
  $('discard-confirm').addEventListener('click', () => { const callback = pendingDiscard; clearDiscard(); if (callback) callback(); });
  $('reload').addEventListener('click', () => askDiscard(load));
  $('issuer')?.addEventListener('change', () => {
    const next = $('issuer').value;
    $('issuer').value = designIssuer;
    if (busy || pendingDiscard || next === designIssuer) return;
    askDiscard(() => {
      designIssuer = next;
      $('sample').value = 'short'; $('sample-extra').disabled = false;
      $('logo-preview').value = 'issuer'; $('logo-notice').hidden = true;
      const tab = activeTab;
      selectSection('global'); selectTab(tab);
      load();
    });
  });
  function switchTemplate(identity) {
    if (identity === targetTemplate().id) return;
    const altered = action() !== 'assign';
    if (altered) askDiscard(() => choose(identity)); else choose(identity);
  }
  $('name').addEventListener('input', () => { $('name').removeAttribute('aria-invalid'); sync(); });
  $('copy').addEventListener('change', () => {
    if ($('copy').checked) { $('name').disabled = false; $('name').focus(); $('name').select(); }
    sync();
  });
  function draftChanged() {
    $('shared').checked = false;
    $('section-reset-status').textContent = ''; $('history-status').textContent = '';
    error(''); sync(); showHtml(); preview();
  }
  function setFooterVersion(version) {
    draft.footer_version = version;
    if (version === '1') {
      // The old layout has no four-column style or bank controls.
      if (draft.page_footer_style === 'four_columns') draft.page_footer_style = current().settings.page_footer_style;
      draft.page_footer_bank_align = current().settings.page_footer_bank_align;
      draft.page_footer_bank_labels = current().settings.page_footer_bank_labels;
    }
  }
  function setFooterPosition(position) {
    if (position === 'page' && compactClosing()) draft[closingVersion] = draft.footer_version;
    if (position === 'flow' && draft[closingVersion]) {
      setFooterVersion(draft[closingVersion]);
      delete draft[closingVersion];
    }
    draft.footer_position = position;
  }
  function edit(key, value, inputGroup = null) {
    if (key === 'accent') $('color-text').removeAttribute('aria-invalid');
    if (key === 'page_footer_style') {
      setFooterPosition(value === 'off' ? 'flow' : 'page');
      if (value !== 'off') draft.page_footer_style = value;
    } else if (key === 'footer_version') setFooterVersion(value);
    else draft[key] = value;
    history.push(draft, inputGroup);
    draftChanged();
  }
  dialog.querySelectorAll('[data-property]').forEach(b => b.addEventListener('click', () => edit(b.dataset.property, b.dataset.value)));
  dialog.querySelectorAll('[data-color]').forEach(b => b.addEventListener('click', () => edit('accent', b.dataset.color.toLowerCase())));
  $('color').addEventListener('input', e => edit('accent', e.target.value, 'color'));
  dialog.querySelectorAll('[data-line-property]').forEach(control => control.addEventListener('change', e => edit(control.dataset.lineProperty, e.target.value)));
  $('signoff').addEventListener('input', e => edit('signoff', e.target.value, 'signoff'));
  $('table-stripes').addEventListener('change', e => edit('table_stripes', e.target.checked ? 'on' : 'off'));
  $('date-labels').addEventListener('change', e => edit('date_labels', e.target.checked ? 'on' : 'off'));
  $('page-footer-bank-labels').addEventListener('change', e => edit('page_footer_bank_labels', e.target.checked ? 'on' : 'off'));
  for (const id of ['try-footer', 'try-closing']) {
    $(id).addEventListener('change', e => edit('footer_version', e.target.checked ? '2' : '1'));
  }
  const validAccent = value => /^#[0-9a-f]{6}$/i.test(value);
  $('color-text').addEventListener('input', e => {
    if (validAccent(e.target.value)) edit('accent', e.target.value.toLowerCase(), 'color-text');
    else e.target.setAttribute('aria-invalid', 'true');
  });
  for (const id of ['color', 'color-text', 'signoff']) {
    $(id).addEventListener('blur', () => history.breakGroup());
    $(id).addEventListener('change', () => history.breakGroup());
  }
  function travelHistory(direction) {
    if (busy || !state || pendingDiscard) return;
    const restored = history[direction]();
    if (!restored) return;
    if (restored.accent !== draft.accent) $('color-text').removeAttribute('aria-invalid');
    draft = restored; draftChanged();
    $('history-status').textContent = text(direction === 'undo' ? 'undone' : 'redone');
  }
  $('undo').addEventListener('click', () => travelHistory('undo'));
  $('redo').addEventListener('click', () => travelHistory('redo'));
  function historyShortcut(e) {
    if (!(e.metaKey || e.ctrlKey) || e.altKey || e.isComposing || busy || pendingDiscard) return;
    // Text fields keep the browser's own caret/selection-aware undo behavior.
    if (e.target.closest('input:not([type=checkbox]):not([type=color]), textarea, [contenteditable]:not([contenteditable=false])')) return;
    const key = e.key.toLowerCase();
    const direction = key === 'z' ? (e.shiftKey ? 'redo' : 'undo') : key === 'y' && e.ctrlKey && !e.shiftKey ? 'redo' : null;
    if (direction) { e.preventDefault(); travelHistory(direction); }
  }
  dialog.addEventListener('keydown', historyShortcut);
  $('reset').addEventListener('click', () => askDiscard(() => choose('standard')));
  function sectionProperties() {
    const panel = dialog.querySelector(`[data-options="${section}"]`);
    const properties = new Set([...panel.querySelectorAll('[data-property], [data-line-property]')]
      .map(control => control.dataset.property || control.dataset.lineProperty));
    if (section === 'global') properties.add('accent');
    if (section === 'details') properties.add('date_labels');
    if (section === 'footer') properties.add('signoff');
    if (section === 'table') properties.add('table_stripes');
    if (section === 'page_footer') {
      properties.add('footer_position');
      // Returning to an inline closing restores its own version via setFooterPosition.
      if (current().settings.footer_position === 'page' || (!compactClosing() && !draft[closingVersion])) {
        properties.add('footer_version');
      }
      properties.add('page_footer_bank_labels');
    }
    // Reset a compact closing in one step even if a different layout has
    // temporarily hidden its upgrade checkbox.
    if (section === 'footer' && draft.footer_position === 'flow' &&
        (draft.footer === 'compact' || current().settings.footer === 'compact')) {
      properties.add('footer_version');
    }
    return [...properties];
  }
  $('reset-section').addEventListener('click', () => {
    if (section === 'global') $('color-text').removeAttribute('aria-invalid');
    for (const key of sectionProperties()) {
      if (key === 'footer_version') setFooterVersion(current().settings[key]);
      else if (key === 'footer_position') setFooterPosition(current().settings[key]);
      else draft[key] = current().settings[key];
    }
    history.push(draft); draftChanged();
    $('section-reset-status').textContent = text(section === 'global' ? 'general_restored' : 'section_restored');
  });
  const canFocusSection = () => activeTab === 'editor' && section !== 'global';
  function selectTab(value) {
    history.breakGroup(); clearHover();
    activeTab = value;
    dialog.querySelectorAll('[data-design-tab]').forEach(tab => {
      const active = tab.dataset.designTab === value;
      tab.setAttribute('aria-selected', String(active)); tab.tabIndex = active ? 0 : -1;
      document.getElementById(tab.getAttribute('aria-controls')).hidden = !active;
    });
    dialog.querySelector('.design-controls').scrollTop = 0;
    focused = canFocusSection();
    syncNavigation(); highlight(); scale(true);
  }
  function selectSection(value, moveFocus = false, pageNumber = 1) {
    section = value;
    selectedPage = pageNumber;
    const general = value === 'global';
    $('reset-section').textContent = text(general ? 'reset_general' : 'reset_section');
    $('reset-section-hint').textContent = text(general ? 'reset_general_hint' : 'reset_section_hint');
    dialog.querySelector('.design-modules').hidden = !general;
    $('section-navigation').hidden = general;
    dialog.querySelectorAll('[data-module]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.module === value)));
    dialog.querySelectorAll('[data-options]').forEach(p => p.hidden = p.dataset.options !== value);
    dialog.querySelector(`[data-options="${value}"]`).insertBefore(
      dialog.querySelector('.design-section-reset'), general ? dialog.querySelector('.design-modules') : null);
    $('section-reset-status').textContent = '';
    if (state) sync();
    selectTab('editor');
    if (moveFocus) (general ? (dialog.querySelector('[data-property="font"][aria-pressed="true"]') || dialog.querySelector('[data-property="font"]')) : $('back')).focus({ preventScroll: true });
  }
  function backToGeneral() {
    if (pdfVisible) showHtml();
    selectSection('global', true);
  }
  $('back').addEventListener('click', backToGeneral);
  $('preview-back').addEventListener('click', backToGeneral);
  const tabs = [...dialog.querySelectorAll('[data-design-tab]')];
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => selectTab(tab.dataset.designTab));
    tab.addEventListener('keydown', e => {
      let next;
      if (e.key === 'ArrowRight') next = (index + 1) % tabs.length;
      else if (e.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
      else if (e.key === 'Home') next = 0;
      else if (e.key === 'End') next = tabs.length - 1;
      else return;
      e.preventDefault(); tabs[next].focus(); selectTab(tabs[next].dataset.designTab);
    });
  });
  dialog.querySelectorAll('[data-module]').forEach(b => b.addEventListener('click', () => { showHtml(); selectSection(b.dataset.module, true); }));
  function syncHover() {
    const module = activeTab === 'editor' && !pdfVisible ? hoveredModule || keyboardModule : null;
    dialog.querySelectorAll('[data-module]').forEach(node => node.toggleAttribute('data-hover', node.dataset.module === module));
    $('frame').contentDocument?.querySelectorAll('[data-design-module]').forEach(node => node.toggleAttribute('data-hover', node.dataset.designModule === module));
  }
  function clearHover() { hoveredModule = keyboardModule = null; syncHover(); }
  function linkHover(node, module) {
    node.addEventListener('pointerenter', e => { if (e.pointerType !== 'touch') { hoveredModule = module; syncHover(); } });
    node.addEventListener('pointerleave', () => { if (hoveredModule === module) hoveredModule = null; syncHover(); });
    node.addEventListener('focus', () => { if (node.matches(':focus-visible')) { keyboardModule = module; syncHover(); } });
    node.addEventListener('blur', () => { if (keyboardModule === module) keyboardModule = null; syncHover(); });
  }
  dialog.querySelectorAll('[data-module]').forEach(node => linkHover(node, node.dataset.module));
  function highlight() {
    const doc = $('frame').contentDocument;
    if (!doc) return;
    doc.querySelectorAll('[data-design-module]').forEach(node => {
      if (activeTab === 'editor' && node.dataset.designModule === section) node.setAttribute('data-selected', ''); else node.removeAttribute('data-selected');
    });
  }
  function syncNavigation() {
    $('preview-back').hidden = activeTab !== 'editor' || section === 'global';
  }
  function captureView() {
    const frame = $('frame'), doc = frame.contentDocument, canvas = $('canvas');
    const pages = [...(doc?.querySelectorAll('.designer-page') || [])];
    if (!pages.length || pdfVisible) return null;
    const ratio = new DOMMatrix(getComputedStyle(frame).transform).a;
    const origin = $('paper').getBoundingClientRect().top - canvas.getBoundingClientRect().top;
    const middle = (canvas.clientHeight / 2 - origin) / ratio;
    const page = pages.reduce((best, node) => Math.abs(node.offsetTop + node.offsetHeight / 2 - middle)
      < Math.abs(best.offsetTop + best.offsetHeight / 2 - middle) ? node : best);
    const target = focused && page.querySelector(`[data-design-module="${section}"]`) || page;
    return { ratio, page: Number(page.dataset.page), module: target.dataset.designModule,
      offset: origin + target.getBoundingClientRect().top * ratio };
  }
  function scale(animate = false, retained = null) {
    const serial = ++scaleGeneration;
    if (animate && zoomAnimation?.playState === 'running') {
      // Hold the current visual position immediately when reversing direction.
      const time = zoomAnimation.currentTime;
      zoomAnimation.pause(); zoomAnimation.currentTime = time;
    }
    if (!dialog.isConnected || !dialog.open || pdfVisible) return;
    const frame = $('frame'), doc = frame.contentDocument, canvas = $('canvas'), paper = $('paper');
    const pages = [...(doc?.querySelectorAll('.designer-page') || [])];
    if (!pages.length) return;
    paper.dataset.scaleState = 'pending';
    const padding = getComputedStyle(canvas);
    const width = Math.max(1, canvas.clientWidth - parseFloat(padding.paddingLeft) - parseFloat(padding.paddingRight));
    const height = Math.max(1, canvas.clientHeight - parseFloat(padding.paddingTop) - parseFloat(padding.paddingBottom));
    const pageWidth = pages[0].getBoundingClientRect().width;
    const pageHeight = Math.max(...pages.map(page => page.getBoundingClientRect().height));
    const gap = 24;
    let ratio = Math.min(width / pageWidth, height / pageHeight), target;
    if (focused) {
      const nodes = [...doc.querySelectorAll('[data-selected]')];
      const distance = node => Math.abs(Number(node.closest('[data-page]')?.dataset.page || 1) - selectedPage);
      target = nodes.reduce((nearest, node) => !nearest || distance(node) < distance(nearest) ? node : nearest, null);
    }
    // Fit one complete page; keep subsequent pages below it for scrolling.
    const documentWidth = pageWidth;
    const documentHeight = pages.length * pageHeight + (pages.length - 1) * gap;
    doc.body.style.width = documentWidth + 'px';
    frame.style.width = documentWidth + 'px'; frame.style.height = documentHeight + 'px';
    const valid = () => serial === scaleGeneration && dialog.open && dialog.isConnected && !pdfVisible && doc === frame.contentDocument;
    // Let the iframe settle before measuring the selected region.
    requestAnimationFrame(() => {
      if (!valid()) return;
      const previous = paper.getBoundingClientRect();
      zoomAnimation?.cancel(); zoomAnimation = null; paper.style.transform = '';
      const shouldAnimate = animate && previous.width && !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      const fromPrevious = next => `translate(${previous.left - next.left}px, ${previous.top - next.top}px) scale(${previous.width / next.width})`;
      const bounds = target?.getBoundingClientRect();
      const anchorPage = retained && pages[Math.min(retained.page, pages.length) - 1];
      const anchor = anchorPage && (retained.module && anchorPage.querySelector(`[data-design-module="${retained.module}"]`) || anchorPage);
      // Keep the entire page within the viewport, even when a narrow region
      // is selected. Section focus only needs to pan vertically.
      if (bounds) ratio = Math.min(width / pageWidth, width / (bounds.width + 32), height / (bounds.height + 32));
      if (anchor) ratio = Math.min(retained.ratio, width / pageWidth);
      frame.style.transform = 'scale(' + ratio + ')';
      paper.style.width = documentWidth * ratio + 'px'; paper.style.height = documentHeight * ratio + 'px';
      const inset = Math.max(0, (height - pageHeight * ratio) / 2);
      // Include breathing room at the ends so even the first header or last
      // footer can be centered instead of hitting the scroll limit.
      const top = bounds ? Math.max(0, (height - bounds.height * ratio) / 2 - bounds.top * ratio) : inset;
      const bottom = bounds ? Math.max(0, (height - bounds.height * ratio) / 2 - (documentHeight - bounds.bottom) * ratio) : inset;
      paper.style.marginTop = top + 'px'; paper.style.marginBottom = bottom + 'px';
      // Keep the old visual position while the browser updates its scroll
      // range. Both Chromium and WebKit can clamp to the previous range if we
      // scroll in the same frame as resizing, even after a layout read.
      if (shouldAnimate) paper.style.transform = fromPrevious(paper.getBoundingClientRect());
      requestAnimationFrame(() => {
        if (!valid()) return;
        // Commit the new scrollable range before scrolling: newer Chromium clamps
        // a last-page target to the old overview range, outside the viewport.
        requestAnimationFrame(() => {
          if (!valid()) return;
          paper.style.transform = '';
          const paperBox = paper.getBoundingClientRect(), canvasBox = canvas.getBoundingClientRect();
          if (anchor) {
            canvas.scrollTo({ top: Math.max(0, canvas.scrollTop + paperBox.top - canvasBox.top
              + anchor.getBoundingClientRect().top * ratio - retained.offset), left: 0, behavior: 'instant' });
          } else if (bounds) {
            canvas.scrollTo({
              top: Math.max(0, canvas.scrollTop + paperBox.top - canvasBox.top + (bounds.top + bounds.height / 2) * ratio - canvas.clientHeight / 2),
              left: 0,
              behavior: 'instant'
            });
          } else canvas.scrollTo({ top: 0, left: 0, behavior: 'instant' });
          if (shouldAnimate) {
            zoomAnimation = paper.animate([
              { transform: fromPrevious(paper.getBoundingClientRect()) },
              { transform: 'translate(0, 0) scale(1)' }
            ], { duration: 240, easing: 'cubic-bezier(.4, 0, .2, 1)' });
            const animation = zoomAnimation;
            animation.onfinish = () => {
              animation.cancel();
              if (zoomAnimation === animation) {
                zoomAnimation = null;
                if (valid()) paper.dataset.scaleState = 'ready';
              }
            };
          } else paper.dataset.scaleState = 'ready';
        });
      });
    });
  }
  $('frame').addEventListener('load', () => {
    const doc = $('frame').contentDocument;
    if (!doc || !dialog.open) return;
    doc.querySelectorAll('[data-design-module]').forEach(node => {
      node.tabIndex = 0; node.setAttribute('role', 'button');
      if (!node.hasAttribute('aria-label')) node.setAttribute('aria-label', text(node.dataset.designModule));
      linkHover(node, node.dataset.designModule);
      const select = () => selectSection(node.dataset.designModule, true, Number(node.closest('[data-page]')?.dataset.page || 1));
      node.addEventListener('click', select);
      node.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(); } });
    });
    doc.addEventListener('keydown', historyShortcut);
    doc.addEventListener('keydown', e => { if (e.key === 'Escape' && !busy) { e.preventDefault(); askDiscard(close); } });
    const retained = retainedView; retainedView = null;
    highlight(); syncHover(); scale(false, retained);
  });
  if (window.ResizeObserver) {
    let scalePending = false, stageSize = '';
    new ResizeObserver(entries => {
      const { width, height } = entries[0].contentRect;
      const size = `${width}:${height}`;
      if (size === stageSize) return;
      stageSize = size;
      if (scalePending) return;
      scalePending = true;
      // Observe the stable stage size, not the canvas whose scrollbar/height
      // changes while scaling. Apply the fit after resize delivery completes.
      requestAnimationFrame(() => { scalePending = false; scale(); });
    }).observe(dialog.querySelector('.design-stage'));
  }
  window.addEventListener('message', e => {
    const doc = $('frame').contentDocument;
    if (!dialog.open || pdfVisible || displayedGeneration !== generation
        || e.source !== $('frame').contentWindow || e.origin !== location.origin
        || e.data?.type !== 'designer-pages' || e.data.identity !== doc?.body?.dataset.previewId) return;
    $('preview-status').textContent = e.data.state === 'ready' ? '' : text('preview_failed');
    $('logo-placeholder').hidden = !doc.body.hasAttribute('data-logo-placeholder');
    // PDF pages and hit areas have fixed dimensions from iframe load onward.
    // Painting a canvas must not recenter a preview the user has scrolled.
  });
  function data(pdf = false) {
    const invoice = document.getElementById('invoice-form');
    // Samples only need the language and dates. Keep line items, customer and
    // revision context exclusive to the active issuer's current invoice.
    const currentInvoice = designIssuer === config.issuer && $('sample').value === 'current';
    const form = currentInvoice ? new URLSearchParams(new FormData(invoice)) : new URLSearchParams();
    if (!currentInvoice) for (const key of ['language', 'issue_date', 'due_date']) {
      const field = invoice.elements.namedItem(key);
      if (field && !field.disabled) form.set(key, field.value);
    }
    form.set('issuer', designIssuer);
    form.set('design', JSON.stringify(draft)); form.set('design_scope', state.scope); form.set('design_sample', $('sample').value);
    form.set('design_sample_extra', $('sample-extra').checked ? '1' : '0');
    form.set('design_logo', $('logo-preview').value);
    if (!pdf) form.set('design_pages', '1');
    if (pdf) form.set('design_pdf', '1');
    return form;
  }
  function showHtml() {
    const returningFromPdf = pdfVisible;
    pdfVisible = false; $('pdf-frame').hidden = true; $('paper').hidden = false;
    $('pdf').textContent = text('pdf');
    if (!canFocusSection()) focused = false;
    syncNavigation();
    if (returningFromPdf) {
      // Opening the PDF cancels any delayed or in-flight HTML preview.
      if (htmlPending) preview(preservePreview);
      else { displayedGeneration = generation; scale(); }
    }
  }
  function preview(preserve = true) {
    preservePreview = preserve;
    clearTimeout(previewTimer); if (previewAbort) previewAbort.abort();
    generation++;
    if (!state || !dialog.open) return;
    htmlPending = true;
    $('preview-status').textContent = text('loading');
    previewTimer = setTimeout(() => render(false), 100);
  }
  async function render(pdf) {
    if (previewAbort) previewAbort.abort();
    const ctrl = new AbortController(); previewAbort = ctrl; const serial = ++generation;
    $('preview-status').textContent = text('loading');
    try {
      const form = data(pdf);
      const cacheKey = pdf ? null : form.toString();
      let value = cacheKey && previewCache.get(cacheKey);
      if (!value) {
        const response = await fetch(issuerUrl(config.previewUrl), { method: 'POST', body: form, signal: ctrl.signal });
        if (!response.ok) throw new Error(text('preview_failed'));
        value = pdf ? await response.blob() : await response.text();
      }
      if (ctrl.signal.aborted || serial !== generation || !dialog.open) return;
      if (cacheKey) {
        // Retain the two most recent previews in this dialog session. Changes to
        // invoice data, examples or design settings produce a different key.
        previewCache.delete(cacheKey); previewCache.set(cacheKey, value);
        while (previewCache.size > 2) previewCache.delete(previewCache.keys().next().value);
      }
      if (pdf) {
        if (pdfUrl) URL.revokeObjectURL(pdfUrl); pdfUrl = URL.createObjectURL(value);
        $('pdf-frame').src = pdfUrl; $('pdf-frame').hidden = false; $('paper').hidden = true;
        zoomAnimation?.cancel(); zoomAnimation = null; $('paper').style.transform = '';
        pdfVisible = true; clearHover(); $('pdf').textContent = text('back_preview'); syncNavigation();
      } else {
        retainedView = preservePreview ? captureView() : null;
        // The iframe is being replaced, but a hovered/focused sidebar button
        // can still point at its corresponding regions in the new preview.
        hoveredModule = dialog.querySelector('[data-module]:hover')?.dataset.module || null;
        keyboardModule = dialog.querySelector('[data-module]:focus-visible')?.dataset.module || null;
        syncHover();
        htmlPending = false; displayedGeneration = serial; $('frame').srcdoc = value;
      }
      if (pdf) $('preview-status').textContent = '';
    } catch (e) { if (e.name !== 'AbortError' && serial === generation) $('preview-status').textContent = text('preview_failed'); }
  }
  $('sample').addEventListener('change', () => { $('sample-extra').disabled = $('sample').value === 'current'; showHtml(); preview(false); });
  $('sample-extra').addEventListener('change', () => { showHtml(); preview(); });
  $('logo-preview').addEventListener('change', () => {
    $('logo-notice').hidden = $('logo-preview').value === 'issuer'; showHtml(); preview();
  });
  async function changeLogo(file) {
    if (!state || busy || pendingDiscard) return;
    setBusy(true); error(''); $('logo-status').textContent = '';
    try {
      let logo = '';
      if (file) {
        if (!['image/png', 'image/jpeg', 'image/svg+xml'].includes(file.type)) throw new Error(text('logo_invalid'));
        if (file.size > 512 * 1024) throw new Error(text('logo_too_large'));
        logo = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result || ''));
          reader.onerror = () => reject(new Error(text('logo_invalid')));
          reader.readAsDataURL(file);
        });
      }
      const before = state.issuer.revision;
      const result = await readResponse(await window.ChangeConfirmation.fetch(issuerUrl(config.logoUrl), {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ logo, revision: before, scope: state.scope })
      }), 'logo_save_failed');
      state.issuer = result.issuer;
      // Only advance this tab's master-data revision when it still describes
      // the same saved details. Unsaved fields are preserved, never posted here.
      if (designIssuer === config.issuer) {
        const revision = document.querySelector('#settings-form [name="seller_revision"]');
        // Revisions export the archived seller, including its original logo.
        // A change to today's issuer must not replace that snapshot's revision.
        if (!window.REVISION_TICKET && revision?.value === before) revision.value = result.issuer.revision;
        if (typeof window.updatePreview === 'function') window.updatePreview(true);
      }
      $('logo-preview').value = 'issuer'; $('logo-notice').hidden = true;
      previewCache.clear(); showHtml(); preview();
      $('logo-status').textContent = text(logo ? 'logo_saved' : 'logo_removed');
    } catch (e) {
      if (e.name !== 'AbortError') error(e instanceof TypeError ? text('logo_save_failed') : e.message, e.conflict);
    } finally {
      $('logo-file').value = ''; setBusy(false); $('logo-upload').focus();
    }
  }
  $('logo-upload').addEventListener('click', () => $('logo-file').click());
  $('logo-file').addEventListener('change', () => {
    const file = $('logo-file').files?.[0];
    if (file) changeLogo(file);
  });
  $('logo-remove').addEventListener('click', () => changeLogo(null));
  $('pdf').addEventListener('click', () => {
    if (!state) return;
    if (pdfVisible) showHtml(); else { clearTimeout(previewTimer); render(true); }
  });
  $('save').addEventListener('click', async () => {
    if (!state || busy) return;
    if (!validAccent($('color-text').value)) { error(text('invalid')); selectSection('global'); $('color-text').focus(); return; }
    const operation = action();
    if (operation !== 'assign' && !$('name').value.trim()) { error(text('name_required')); selectTab('templates'); $('name').setAttribute('aria-invalid', 'true'); $('name').focus(); return; }
    if (!$('shared-row').hidden && !$('shared').checked) { error(text('shared_confirm')); selectTab('templates'); $('shared').focus(); return; }
    setBusy(true); error('');
    try {
      const result = await readResponse(await fetch(issuerUrl(config.saveUrl), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
        action: operation, id: targetTemplate().id, settings: draft, name: $('name').value, revision: state.revision,
        scope: state.scope, confirm_shared: $('shared').checked, editor_issuer: config.issuer
      }) }));
      state = result; baseline = snapshot();
      refreshInvoiceDesign(result);
      close();
      if (typeof window.toast === 'function') window.toast(text('saved'));
      else document.getElementById('a11y-live').textContent = text('saved');
    } catch (e) { error(e.message, e.conflict); }
    finally { setBusy(false); }
  });
  window.addEventListener('beforeunload', e => { if (dialog.open && !loading && dirty()) { e.preventDefault(); e.returnValue = ''; } });
})();
