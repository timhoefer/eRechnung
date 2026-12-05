const {test} = require('node:test');
const assert = require('node:assert/strict');
const {saveAction} = require('../static/invoice_designer.js');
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
