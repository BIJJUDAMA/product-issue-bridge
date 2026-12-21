import { createApp } from './app.js';
import { createStore } from './store.js';
const { DATABASE_URL, GITHUB_WEBHOOK_SECRET, DISCORD_ROUTES, DISCORD_ROUTES_BASE64, PORT = '8080' } = process.env;
if (!DATABASE_URL || !GITHUB_WEBHOOK_SECRET || (!DISCORD_ROUTES && !DISCORD_ROUTES_BASE64)) throw new Error('DATABASE_URL, GITHUB_WEBHOOK_SECRET and Discord routes are required');
const rawRoutes = JSON.parse(DISCORD_ROUTES ?? Buffer.from(DISCORD_ROUTES_BASE64, 'base64').toString('utf8'));
if (!rawRoutes || Array.isArray(rawRoutes) || typeof rawRoutes !== 'object') throw new Error('DISCORD_ROUTES must be an object');
const routes = Object.create(null);
for (const [repo, urls] of Object.entries(rawRoutes)) {
  if (!/^[\w.-]+\/[\w.-]+$/.test(repo) || !Array.isArray(urls)) throw new Error('Invalid Discord route');
  for (const url of urls) {
    const parsed = new URL(url);
    if (parsed.protocol !== 'https:' || parsed.hostname !== 'discord.com' || parsed.port || parsed.username || parsed.password || !/^\/api\/webhooks\/\d+\/[\w-]+$/.test(parsed.pathname) || parsed.search || parsed.hash) throw new Error('Invalid Discord webhook URL');
  }
  routes[repo.toLowerCase()] = [...new Set(urls)];
}
const store = createStore(DATABASE_URL);
await store.migrate();
const server = createApp({ store, secret: GITHUB_WEBHOOK_SECRET, routes }).listen(Number(PORT), '0.0.0.0', () => console.log(`Listening on ${PORT}`));
let stopped = false;
async function worker() {
  if (stopped) return;
  try {
    const job = await store.claim();
    if (job) {
      try {
        const response = await fetch(job.destination, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ content: job.content, allowed_mentions: { parse: [] } }), signal: AbortSignal.timeout(15000) });
        if (!response.ok) throw new Error(`Discord HTTP ${response.status}`);
        await store.sent(job.id);
      } catch (error) { await store.failed(job.id, error.message); }
    }
  } catch (error) { console.error('Notification worker failed:', error.message); }
  if (!stopped) setTimeout(worker, 2000);
}
worker();
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => { stopped = true; server.close(() => store.close().finally(() => process.exit(0))); });
