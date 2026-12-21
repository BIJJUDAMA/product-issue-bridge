import test from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { Pool } from '@neondatabase/serverless';
import { createStore } from '../src/store.js';

test('Neon persists and deduplicates GitHub deliveries and queues each destination', { skip: !process.env.TEST_DATABASE_URL }, async () => {
  const store = createStore(process.env.TEST_DATABASE_URL);
  const pool = new Pool({ connectionString: process.env.TEST_DATABASE_URL });
  const delivery = randomUUID();
  const repo = `test/${randomUUID()}`;
  const payload = { issue: { number: 1, title: 'Test', html_url: 'https://github.com/test/test/issues/1', user: { login: 'test' }, created_at: new Date().toISOString() } };
  try {
    await store.migrate();
    const item = { delivery, event: 'issues', repo, payload, command: null, destinations: ['https://example.com/a', 'https://example.com/b'] };
    await store.record(item);
    await store.record(item);
    const issue = await pool.query('SELECT count(*)::int AS count FROM issues WHERE repository=$1', [repo]);
    const jobs = await pool.query('SELECT count(*)::int AS count FROM notification_outbox WHERE delivery_id=$1', [delivery]);
    assert.equal(issue.rows[0].count, 1);
    assert.equal(jobs.rows[0].count, 2);
  } finally {
    await pool.query('DELETE FROM notification_outbox WHERE delivery_id=$1', [delivery]);
    await pool.query('DELETE FROM github_deliveries WHERE delivery_id=$1', [delivery]);
    await pool.query('DELETE FROM issues WHERE repository=$1', [repo]);
    await pool.end();
    await store.close();
  }
});
