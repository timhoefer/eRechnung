const {test} = require('node:test');
const assert = require('node:assert/strict');
const {saveAction, createHistory} = require('../static/invoice_designer.js');
const settings = {font:'sans', accent:'#333333', header:'right'};
const standard = {id:'standard', name:'Standard', settings};
const saved = {id:'abc', name:'Editorial', settings};
test('using an unchanged template only assigns it, without rewriting shared settings', () => {
  assert.equal(saveAction(saved, {...settings}, 'Editorial', false), 'assign');
  assert.equal(saveAction(standard, {...settings}, 'My design', false), 'assign');
});
test('customizing the standard creates a template, editing a saved one updates it', () => {
  assert.equal(saveAction(standard, {...settings, font:'serif'}, 'My design', false), 'create');
  assert.equal(saveAction(saved, {...settings, font:'serif'}, 'Editorial', false), 'update');
  assert.equal(saveAction(saved, {...settings}, 'Renamed', false), 'update');
});
test('save as new always creates an independent copy', () => {
  assert.equal(saveAction(saved, {...settings}, 'Editorial', true), 'create');
});
test('included presets are assignable but edits always create a custom template', () => {
  const bundled = {id:'clear-v1', name:'Clear', settings, bundled:true};
  assert.equal(saveAction(bundled, {...settings}, 'Clear', false), 'assign');
  assert.equal(saveAction(bundled, {...settings, accent:'#365c50'}, 'Clear', false), 'create');
  assert.equal(saveAction(bundled, {...settings}, 'My copy', true), 'create');
});
test('history restores independent snapshots and branches after undo', () => {
  const history = createHistory();
  const initial = {...settings};
  history.reset(initial);
  initial.font = 'other';
  history.push({...settings, font:'serif'});
  history.push({...settings, font:'serif', header:'line'});
  assert.equal(history.undo().header, 'right');
  const restored = history.undo();
  assert.deepEqual(restored, settings);
  restored.accent = '#000000';
  assert.equal(history.undo(), null);
  assert.equal(history.redo().font, 'serif');
  history.push({...settings, density:'airy'});
  assert.equal(history.canRedo, false);
  assert.equal(history.redo(), null);
  assert.equal(history.undo().font, 'serif');
});
test('one continuous field edit is one step, separate gestures and resets remain undoable', () => {
  const history = createHistory();
  history.reset({signoff:''});
  for (const signoff of ['T', 'Th', 'Thanks']) history.push({signoff}, 'signoff');
  history.breakGroup();
  history.push({signoff:'Thanks!'}, 'signoff');
  history.push({signoff:''}); // reset section
  assert.deepEqual(history.undo(), {signoff:'Thanks!'});
  assert.deepEqual(history.undo(), {signoff:'Thanks'});
  assert.deepEqual(history.undo(), {signoff:''});
  assert.equal(history.canUndo, false);
  history.redo();
  history.push({signoff:'Thanks'}); // no-op must retain redo
  assert.equal(history.canRedo, true);
});
test('history is bounded and changing templates starts a fresh session', () => {
  const history = createHistory(2);
  history.reset({value:0});
  for (let value = 1; value <= 3; value++) history.push({value});
  assert.deepEqual(history.undo(), {value:2});
  assert.deepEqual(history.undo(), {value:1});
  assert.equal(history.undo(), null);
  history.reset({value:9});
  assert.equal(history.canUndo, false);
  assert.equal(history.canRedo, false);
});
test('native text undo that cancels a whole typing gesture leaves no empty step', () => {
  const history = createHistory();
  history.reset({signoff:''});
  history.push({signoff:'Thanks'}, 'signoff');
  history.push({signoff:''}, 'signoff');
  assert.equal(history.canUndo, false);
  history.push({signoff:'Regards'}, 'signoff');
  assert.deepEqual(history.undo(), {signoff:''});
});
