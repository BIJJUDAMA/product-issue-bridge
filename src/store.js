import { Pool } from '@neondatabase/serverless';
export function createStore(connectionString) {
  const pool = new Pool({ connectionString, max: 5 });
  pool.on('error', error => console.error('Database pool error:', error.message));
  return {
    async migrate() {
      await pool.query(`
        CREATE TABLE IF NOT EXISTS github_deliveries (delivery_id text PRIMARY KEY, event_type text NOT NULL, repository text NOT NULL, received_at timestamptz NOT NULL DEFAULT now());
        CREATE TABLE IF NOT EXISTS issues (repository text NOT NULL, issue_number integer NOT NULL, title text NOT NULL, url text NOT NULL, author text, created_at timestamptz, PRIMARY KEY(repository, issue_number));
        CREATE TABLE IF NOT EXISTS product_commands (comment_id bigint PRIMARY KEY, repository text NOT NULL, issue_number integer NOT NULL, author text, arguments text NOT NULL, comment_url text, created_at timestamptz);
        CREATE TABLE IF NOT EXISTS notification_outbox (id bigserial PRIMARY KEY, delivery_id text NOT NULL REFERENCES github_deliveries(delivery_id), destination text NOT NULL, content text NOT NULL, status text NOT NULL DEFAULT 'pending', attempts integer NOT NULL DEFAULT 0, next_attempt_at timestamptz NOT NULL DEFAULT now(), locked_until timestamptz, last_error text, UNIQUE(delivery_id, destination));
      `);
    },
    health: () => pool.query('SELECT 1'),
    async record({ delivery, event, repo, payload, command, destinations }) {
      const client = await pool.connect();
      try {
        await client.query('BEGIN');
        const inserted = await client.query('INSERT INTO github_deliveries(delivery_id,event_type,repository) VALUES($1,$2,$3) ON CONFLICT DO NOTHING RETURNING delivery_id', [delivery, event, repo]);
        if (inserted.rowCount) {
          const issue = payload.issue;
          if (event === 'issues') {
            await client.query('INSERT INTO issues(repository,issue_number,title,url,author,created_at) VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT(repository,issue_number) DO UPDATE SET title=EXCLUDED.title,url=EXCLUDED.url', [repo, issue.number, issue.title, issue.html_url, issue.user?.login, issue.created_at]);
            const content = `New product issue in ${repo}: #${issue.number} ${issue.title}\n${issue.html_url}`.slice(0, 1900);
            for (const url of destinations) await client.query('INSERT INTO notification_outbox(delivery_id,destination,content) VALUES($1,$2,$3) ON CONFLICT DO NOTHING', [delivery, url, content]);
          } else {
            const c = payload.comment;
            await client.query('INSERT INTO product_commands(comment_id,repository,issue_number,author,arguments,comment_url,created_at) VALUES($1,$2,$3,$4,$5,$6,$7) ON CONFLICT DO NOTHING', [c.id, repo, issue.number, c.user?.login, command, c.html_url, c.created_at]);
          }
        }
        await client.query('COMMIT');
      } catch (error) { await client.query('ROLLBACK'); throw error; } finally { client.release(); }
    },
    async claim() {
      const result = await pool.query(`UPDATE notification_outbox SET status='sending', locked_until=now()+interval '2 minutes', attempts=attempts+1 WHERE id=(SELECT id FROM notification_outbox WHERE (status='pending' AND next_attempt_at<=now()) OR (status='sending' AND locked_until<now()) ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *`);
      return result.rows[0];
    },
    sent: id => pool.query("UPDATE notification_outbox SET status='sent',locked_until=NULL WHERE id=$1", [id]),
    failed: (id, message) => pool.query("UPDATE notification_outbox SET status='pending',locked_until=NULL,last_error=$2,next_attempt_at=now()+interval '1 minute' * LEAST(attempts, 60) WHERE id=$1", [id, message.slice(0, 500)]),
    close: () => pool.end()
  };
}
