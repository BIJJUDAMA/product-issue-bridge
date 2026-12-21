import test from 'node:test';
import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import { createApp, parseProductCommand } from '../src/app.js';

test('accepts only standalone product commands', () => {
  assert.equal(parseProductCommand('/product investigate login'), 'investigate login');
  assert.equal(parseProductCommand('/product'), '');
  assert.equal(parseProductCommand('/production hello'), null);
  assert.equal(parseProductCommand('hello /product'), null);
});

test('webhook authenticates the raw body and routes configured repositories', async t => {
  const records = [];
  const app = createApp({ secret: 'secret', routes: { 'owner/repo': ['destination-a', 'destination-b'] }, store: { health: async () => {}, record: async r => records.push(r) } });
  const server = app.listen(0, '127.0.0.1');
  t.after(() => server.close());
  await new Promise(resolve => server.once('listening', resolve));
  const url = `http://127.0.0.1:${server.address().port}/webhooks/github`;
  const payload = JSON.stringify({ action: 'opened', repository: { full_name: 'Owner/Repo' }, issue: { number: 5, title: 'Test', html_url: 'https://github.com/owner/repo/issues/5' } });
  const signature = 'sha256=' + createHmac('sha256', 'secret').update(payload).digest('hex');
  const headers = { 'content-type': 'application/json', 'x-hub-signature-256': signature, 'x-github-delivery': 'abc', 'x-github-event': 'issues' };
  assert.equal((await fetch(url, { method: 'POST', headers: { ...headers, 'x-hub-signature-256': 'sha256=' + '0'.repeat(64) }, body: payload })).status, 401);
  assert.equal((await fetch(url, { method: 'POST', headers, body: payload })).status, 202);
  assert.deepEqual(records[0].destinations, ['destination-a', 'destination-b']);
  assert.equal(records[0].repo, 'owner/repo');
  const other = payload.replace('Owner/Repo', 'Owner/Other');
  headers['x-hub-signature-256'] = 'sha256=' + createHmac('sha256', 'secret').update(other).digest('hex');
  assert.equal((await fetch(url, { method: 'POST', headers, body: other })).status, 403);
});
