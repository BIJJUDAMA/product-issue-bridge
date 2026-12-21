import express from 'express';
import { createHmac, timingSafeEqual } from 'node:crypto';

export function validSignature(body, signature, secret) {
  if (!Buffer.isBuffer(body) || !/^sha256=[a-f0-9]{64}$/.test(signature || '')) return false;
  return timingSafeEqual(Buffer.from(signature.slice(7), 'hex'), createHmac('sha256', secret).update(body).digest());
}
export function parseProductCommand(body) {
  const match = /^\s*\/product(?:\s+([^\r\n]*))?\s*$/i.exec(body || '');
  return match ? (match[1] || '').trim() : null;
}
export function createApp({ store, secret, routes }) {
  const app = express();
  app.get('/health', async (_req, res) => {
    try { await store.health(); res.json({ ok: true }); } catch { res.status(503).json({ ok: false }); }
  });
  app.post('/webhooks/github', express.raw({ type: 'application/json', limit: '2mb' }), async (req, res) => {
    if (!validSignature(req.body, req.get('x-hub-signature-256'), secret)) return res.sendStatus(401);
    const delivery = req.get('x-github-delivery'), event = req.get('x-github-event');
    if (!delivery || !event) return res.sendStatus(400);
    let payload;
    try { payload = JSON.parse(req.body.toString('utf8')); } catch { return res.sendStatus(400); }
    if (event === 'ping') return res.sendStatus(200);
    const repo = payload.repository?.full_name?.toLowerCase();
    if (!repo || !Object.hasOwn(routes, repo)) return res.sendStatus(403);
    const isIssue = event === 'issues' && payload.action === 'opened';
    const command = event === 'issue_comment' && payload.action === 'created' ? parseProductCommand(payload.comment?.body) : null;
    if (!isIssue && command === null) return res.sendStatus(200);
    if (!payload.issue?.number || !payload.issue?.html_url || (command !== null && !payload.comment?.id)) return res.sendStatus(400);
    try { await store.record({ delivery, event, repo, payload, command, destinations: routes[repo] }); res.sendStatus(202); }
    catch (error) { console.error('Webhook persistence failed:', error.message); res.sendStatus(500); }
  });
  return app;
}
