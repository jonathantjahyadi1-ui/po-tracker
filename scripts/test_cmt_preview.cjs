// Check the browser preview's stale-response and invalid-input behavior without dependencies.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

async function main() {
  const token = {value: 'previous-preview'};
  const price = {textContent: ''};
  const total = {textContent: ''};
  const error = {textContent: ''};
  const save = {disabled: false};
  const handlers = {};
  const pending = [];
  const elements = Object.fromEntries(Object.entries({
    date: '2026-11-26', product: '1', cmt: '2', quantity: '240', request_id: 'a'.repeat(32),
  }).map(([key, value]) => [key, {value}]));
  const form = {
    dataset: {previewUrl: '/preview/', receiptId: ''}, elements,
    querySelector: selector => ({
      '[data-cmt-token]': token, '[data-cmt-price]': price, '[data-cmt-total]': total,
      '[data-cmt-error]': error, '[data-cmt-save]': save,
    })[selector],
    addEventListener: (event, handler) => { handlers[event] = handler; },
  };
  vm.runInNewContext(fs.readFileSync('static/cmt.js', 'utf8'), {
    document: {querySelector: () => form}, Intl, URLSearchParams,
    setTimeout: () => 1, clearTimeout() {},
    fetch: url => new Promise(resolve => pending.push({url, resolve})),
  });
  handlers.change({target: {name: 'cmt'}});
  assert.equal(token.value, '');
  assert.equal(save.disabled, true);
  assert.match(pending[0].url, /quantity=240/);
  elements.quantity.value = '100';
  handlers.change({target: {name: 'cmt'}});
  pending[1].resolve({ok: true, json: async () => ({price: '28500', total: '2850000', token: 'new'})});
  await new Promise(setImmediate);
  assert.equal(token.value, 'new');
  assert.equal(save.disabled, false);
  assert.match(total.textContent, /2\.850\.000/);
  pending[0].resolve({ok: true, json: async () => ({price: '999', total: '999', token: 'outdated'})});
  await new Promise(setImmediate);
  assert.equal(token.value, 'new', 'Older replies must not overwrite the reviewed preview.');
  elements.quantity.value = '0';
  handlers.input({target: {name: 'quantity'}});
  assert.equal(token.value, '');
  assert.equal(save.disabled, true);
  handlers.change({target: {name: 'cmt'}});
  pending[2].resolve({ok: false, json: async () => ({error: 'Qty tidak valid.'})});
  await new Promise(setImmediate);
  assert.equal(error.textContent, 'Qty tidak valid.');
  assert.equal(token.value, '');
  assert.equal(save.disabled, true);
  let blocked = false;
  handlers.submit({submitter: {value: 'save'}, preventDefault() { blocked = true; }});
  assert.equal(blocked, true, 'A cleared preview must not be submitted.');
  console.log('CMT preview checks passed.');
}

main().catch(error => { console.error(error); process.exitCode = 1; });
