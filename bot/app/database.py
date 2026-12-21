"""PostgreSQL-backed durable event store."""
import asyncio
import re
from urllib.parse import urlparse
import psycopg
from psycopg.rows import dict_row


class Database:
    def __init__(self, connection_string: str, session=None):
        parsed = urlparse(connection_string)
        if parsed.scheme not in ("postgres", "postgresql") or not parsed.hostname or not parsed.hostname.endswith(".neon.tech"):
            raise ValueError("DATABASE_URL must be a Neon PostgreSQL connection string")
        self.connection_string = connection_string

    async def query(self, sql: str, params: list | None = None):
        values = params or []
        ordered = []
        def placeholder(match):
            ordered.append(values[int(match.group(1)) - 1])
            return '%s'
        statement = re.sub(r'\$(\d+)', placeholder, sql)
        def execute():
            with psycopg.connect(self.connection_string, connect_timeout=10, row_factory=dict_row) as conn:
                with conn.cursor() as cursor:
                    cursor.execute(statement, ordered)
                    return cursor.fetchall() if cursor.description else []
        return await asyncio.to_thread(execute)

    async def health(self):
        await self.query("SELECT 1")

    async def migrate(self):
        statements = [
            "CREATE TABLE IF NOT EXISTS github_deliveries (delivery_id text PRIMARY KEY, event_type text NOT NULL, repository text NOT NULL, received_at timestamptz NOT NULL DEFAULT now())",
            "CREATE TABLE IF NOT EXISTS issues (repository text NOT NULL, issue_number integer NOT NULL, title text NOT NULL, url text NOT NULL, author text, created_at timestamptz, PRIMARY KEY(repository, issue_number))",
            "CREATE TABLE IF NOT EXISTS product_commands (comment_id bigint PRIMARY KEY, repository text NOT NULL, issue_number integer NOT NULL, author text, arguments text NOT NULL, comment_url text, created_at timestamptz)",
            "CREATE TABLE IF NOT EXISTS notification_outbox (id bigserial PRIMARY KEY, delivery_id text NOT NULL REFERENCES github_deliveries(delivery_id), destination text NOT NULL, content text NOT NULL, status text NOT NULL DEFAULT 'pending', attempts integer NOT NULL DEFAULT 0, next_attempt_at timestamptz NOT NULL DEFAULT now(), locked_until timestamptz, last_error text, UNIQUE(delivery_id, destination))",
            "CREATE TABLE IF NOT EXISTS discord_feedback_channels (guild_id text NOT NULL, channel_id text NOT NULL, configured_by text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (guild_id, channel_id))",
            "CREATE TABLE IF NOT EXISTS discord_feedback (id bigserial PRIMARY KEY, guild_id text NOT NULL, channel_id text NOT NULL, source_id text NOT NULL, source_kind text NOT NULL, message_id text, author_id text NOT NULL, content text NOT NULL, source_url text, created_at timestamptz NOT NULL DEFAULT now(), UNIQUE (guild_id, source_kind, source_id))",
            "CREATE TABLE IF NOT EXISTS github_issue_jobs (feedback_id bigint PRIMARY KEY REFERENCES discord_feedback(id), repository text NOT NULL, status text NOT NULL DEFAULT 'pending', issue_url text, last_error text, created_at timestamptz NOT NULL DEFAULT now())",
            "CREATE TABLE IF NOT EXISTS github_events (delivery_id text PRIMARY KEY, repository text NOT NULL, installation_id bigint, event_type text NOT NULL, action text, payload jsonb NOT NULL, received_at timestamptz NOT NULL DEFAULT now())",
        ]
        for statement in statements:
            await self.query(statement)

    async def save_github_event(self, delivery, repo, installation_id, event, payload):
        await self.query("INSERT INTO github_events(delivery_id,repository,installation_id,event_type,action,payload) VALUES($1,$2,$3,$4,$5,$6::jsonb) ON CONFLICT(delivery_id) DO NOTHING", [delivery, repo, installation_id, event, payload.get('action'), __import__('json').dumps(payload)])

    async def configure_channel(self, guild_id, channel_id, user_id, enabled):
        if enabled:
            await self.query("INSERT INTO discord_feedback_channels(guild_id,channel_id,configured_by) VALUES($1,$2,$3) ON CONFLICT DO NOTHING", [guild_id, channel_id, user_id])
        else:
            await self.query("DELETE FROM discord_feedback_channels WHERE guild_id=$1 AND channel_id=$2", [guild_id, channel_id])

    async def channel_enabled(self, guild_id, channel_id):
        return bool(await self.query("SELECT 1 FROM discord_feedback_channels WHERE guild_id=$1 AND channel_id=$2", [guild_id, channel_id]))

    async def save_discord_feedback(self, guild_id, channel_id, source_id, source_kind, message_id, author_id, content, source_url, publish_repository=None):
        if publish_repository:
            rows = await self.query("""WITH saved AS (INSERT INTO discord_feedback(guild_id,channel_id,source_id,source_kind,message_id,author_id,content,source_url)
              SELECT $1,$2,$3,$4,$5,$6,$7,$8 WHERE EXISTS (SELECT 1 FROM discord_feedback_channels WHERE guild_id=$1 AND channel_id=$2)
              ON CONFLICT(guild_id,source_kind,source_id) DO NOTHING RETURNING id)
              INSERT INTO github_issue_jobs(feedback_id,repository) SELECT id,$9 FROM saved RETURNING feedback_id""", [guild_id, channel_id, source_id, source_kind, message_id, author_id, content, source_url, publish_repository])
            return bool(rows)
        rows = await self.query("""INSERT INTO discord_feedback(guild_id,channel_id,source_id,source_kind,message_id,author_id,content,source_url)
          SELECT $1,$2,$3,$4,$5,$6,$7,$8 WHERE EXISTS (SELECT 1 FROM discord_feedback_channels WHERE guild_id=$1 AND channel_id=$2)
          ON CONFLICT(guild_id,source_kind,source_id) DO NOTHING RETURNING id""", [guild_id, channel_id, source_id, source_kind, message_id, author_id, content, source_url])
        return bool(rows)

    async def claim_github_issue(self):
        rows = await self.query("""UPDATE github_issue_jobs SET status='sending' WHERE feedback_id=(
          SELECT feedback_id FROM github_issue_jobs WHERE status='pending' ORDER BY feedback_id FOR UPDATE SKIP LOCKED LIMIT 1)
          RETURNING feedback_id,repository,(SELECT content FROM discord_feedback WHERE id=feedback_id) AS content""")
        return rows[0] if rows else None

    async def complete_github_issue(self, feedback_id, url):
        await self.query("UPDATE github_issue_jobs SET status='published',issue_url=$2 WHERE feedback_id=$1", [feedback_id, url])

    async def fail_github_issue(self, feedback_id, message):
        await self.query("UPDATE github_issue_jobs SET status='needs_review',last_error=$2 WHERE feedback_id=$1", [feedback_id, message[:300]])

    async def list_discord_feedback(self, guild_id, channel_id, feedback_id=None):
        if feedback_id is None:
            return await self.query("SELECT id,content,source_url FROM discord_feedback WHERE guild_id=$1 AND channel_id=$2 ORDER BY id DESC LIMIT 10", [guild_id, channel_id])
        return await self.query("SELECT id,content,source_url FROM discord_feedback WHERE guild_id=$1 AND channel_id=$2 AND id=$3", [guild_id, channel_id, feedback_id])

    async def record_issue(self, delivery, repo, issue, destinations):
        content = f"New product issue in {repo}: #{issue['number']} {issue['title']}\n{issue['html_url']}"[:1900]
        await self.query("""WITH new_delivery AS (
            INSERT INTO github_deliveries(delivery_id,event_type,repository) VALUES($1,'issues',$2) ON CONFLICT DO NOTHING RETURNING delivery_id
          ), saved_issue AS (
            INSERT INTO issues(repository,issue_number,title,url,author,created_at)
            SELECT $2,$3,$4,$5,$6,$7::timestamptz FROM new_delivery
            ON CONFLICT(repository,issue_number) DO UPDATE SET title=EXCLUDED.title,url=EXCLUDED.url RETURNING repository
          ) INSERT INTO notification_outbox(delivery_id,destination,content)
            SELECT new_delivery.delivery_id, value, $8 FROM new_delivery CROSS JOIN jsonb_array_elements_text($9::jsonb) AS value
            ON CONFLICT DO NOTHING""", [delivery, repo, issue["number"], issue["title"], issue["html_url"], (issue.get("user") or {}).get("login"), issue.get("created_at"), content, __import__("json").dumps(destinations)])

    async def record_command(self, delivery, repo, issue, comment, arguments):
        await self.query("""WITH new_delivery AS (
          INSERT INTO github_deliveries(delivery_id,event_type,repository) VALUES($1,'issue_comment',$2) ON CONFLICT DO NOTHING RETURNING delivery_id
          ) INSERT INTO product_commands(comment_id,repository,issue_number,author,arguments,comment_url,created_at)
          SELECT $3,$2,$4,$5,$6,$7,$8::timestamptz FROM new_delivery ON CONFLICT DO NOTHING""", [delivery, repo, comment["id"], issue["number"], (comment.get("user") or {}).get("login"), arguments, comment.get("html_url"), comment.get("created_at")])

    async def claim(self):
        rows = await self.query("""UPDATE notification_outbox SET status='sending', locked_until=now()+interval '2 minutes', attempts=attempts+1
          WHERE id=(SELECT id FROM notification_outbox WHERE (status='pending' AND next_attempt_at<=now()) OR (status='sending' AND locked_until<now()) ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING id,destination,content""")
        return rows[0] if rows else None

    async def sent(self, job_id):
        await self.query("UPDATE notification_outbox SET status='sent',locked_until=NULL WHERE id=$1", [job_id])

    async def failed(self, job_id, message):
        await self.query("UPDATE notification_outbox SET status='pending',locked_until=NULL,last_error=$2,next_attempt_at=now()+interval '1 minute' * LEAST(attempts,60) WHERE id=$1", [job_id, message[:500]])

    async def list_issues(self, repos, number=None):
        if number is None:
            return await self.query("SELECT repository,issue_number,title,url,author,created_at FROM issues WHERE repository = ANY(SELECT jsonb_array_elements_text($1::jsonb)) ORDER BY created_at DESC NULLS LAST LIMIT 20", [__import__("json").dumps(repos)])
        return await self.query("SELECT repository,issue_number,title,url,author,created_at FROM issues WHERE repository = ANY(SELECT jsonb_array_elements_text($1::jsonb)) AND issue_number=$2 ORDER BY repository LIMIT 20", [__import__("json").dumps(repos), number])

    async def list_requests(self, repos):
        return await self.query("SELECT repository,issue_number,author,arguments,comment_url,created_at FROM product_commands WHERE repository = ANY(SELECT jsonb_array_elements_text($1::jsonb)) ORDER BY created_at DESC NULLS LAST LIMIT 20", [__import__("json").dumps(repos)])
