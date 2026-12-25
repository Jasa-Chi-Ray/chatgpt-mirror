import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { webcrypto } from 'node:crypto';
import vm from 'node:vm';
import test from 'node:test';

const source = readFileSync(new URL('./native-bootstrap.js', import.meta.url), 'utf8');
function fixture() {
  const calls = [];
  const window = { fetch(input, options) { calls.push({ input, options }); return Promise.resolve('unchanged'); } };
  const context = vm.createContext({ window, Request, Headers, URL, Uint8Array, crypto: webcrypto,
    location: { href: 'https://mirror.example/c/example', origin: 'https://mirror.example' },
    document: { currentScript: { getAttribute() { return null; } } } });
  vm.runInContext(source, context);
  return { calls, window, context };
}
test('only same-origin generation POST receives an independent operation identifier', async () => {
  const { window, calls } = fixture();
  await window.fetch('/__codex-api/f/conversation', { method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}' });
  await window.fetch('/backend-api/conversation', { method: 'post', body: '{}' });
  const ids = calls.map(call => call.options.headers.get('X-Mirror-Operation-ID'));
  assert.match(ids[0], /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/);
  assert.notEqual(ids[0], ids[1]);
  assert.equal(calls[0].options.headers.get('content-type'), 'application/json');
  assert.equal(calls[0].options.body, '{}');
  for (const [url, method] of [['https://other.example/__codex-api/f/conversation', 'POST'], ['/__codex-api/files', 'POST'], ['/__codex-api/conversation', 'GET']]) {
    const options = { method };
    await window.fetch(url, options);
    assert.equal(calls.at(-1).options, options);
  }
});
test('Request body, credentials and explicit operation identifiers are preserved', async () => {
  const { window, calls, context } = fixture();
  const request = new Request('https://mirror.example/__codex-api/conversation', {
    method: 'POST', body: 'original body', credentials: 'include', headers: { 'x-existing': 'retained' }
  });
  await window.fetch(request);
  assert.equal(calls[0].input, request);
  assert.equal(calls[0].options.headers.get('x-existing'), 'retained');
  assert.equal(await request.clone().text(), 'original body');
  assert.equal(request.credentials, 'include');
  await window.fetch(request, { headers: { 'X-Mirror-Operation-ID': 'existing-operation' } });
  assert.equal(calls[1].options.headers.get('X-Mirror-Operation-ID'), 'existing-operation');
  const wrapped = window.fetch;
  vm.runInContext(source, context);
  assert.equal(window.fetch, wrapped);
});
