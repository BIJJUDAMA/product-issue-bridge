# Issuebridge

Issuebridge records GitHub issues and product requests in Neon, sends new-issue notifications to Discord channels, and provides Discord slash commands and a public issue dashboard. A single service supports multiple repositories and Discord servers.

## Run the bot

In the `bot/` directory, use Python 3.11 or newer. Install with `pip install .` and run `python -m app.main`. Set the environment variables below in your hosting provider; the application does not load `.env` automatically.

- `DATABASE_URL`: Neon PostgreSQL connection string with SSL. The service creates its tables at startup.
- `GITHUB_WEBHOOK_SECRET`: a long random secret, also configured on the GitHub webhooks.
- `DISCORD_ROUTES`: JSON mapping lowercase `owner/repo` to arrays of Discord incoming webhook URLs. Example: `{"team/product":["https://discord.com/api/webhooks/ID/TOKEN"]}`. An empty array records issues without sending notifications. You can supply the UTF-8 JSON encoded as `DISCORD_ROUTES_BASE64` instead.
- `DISCORD_BOT_TOKEN`: Discord application bot token. If omitted, GitHub ingestion still runs, but Discord slash commands are disabled.
- `DISCORD_GUILD_REPOS`: JSON mapping Discord server IDs to repository names, e.g. `{"123456789012345678":["team/product"]}`. Commands only return records mapped to the calling server; DMs are denied. Everyone able to use commands in a mapped server can see those repository records, so use appropriate Discord permissions.
- `PORT`: HTTP listening port, default `8080`.

Create a GitHub webhook per repository targeting `https://YOUR-SERVICE/webhooks/github` with JSON content, the configured secret, and the Issues and Issue comments events. `/product some request` in an issue or pull request comment stores the request; it does not execute actions. Anyone able to comment can submit a request. The Discord bot provides `/issues`, `/issue number`, and `/requests`; invite it with bot and applications.commands scopes. Commands are synchronized globally when the bot starts and may take time to appear.

Deploy the bot on FadeHost with `bot/` as the working directory and `python -m app.main` as the start command. Its GitHub webhook endpoint needs a public web address. All instances sharing a database should have the same routing configuration and webhook secret. Webhook tokens, bot token, and database URL are credentials; do not commit them. Discord webhook URLs are stored in the outbox table, so restrict database access.

## Dashboard

Deploy `dashboard/` as the Vercel project root. Set `DATABASE_URL` and `PUBLIC_REPOS` in Vercel. `PUBLIC_REPOS` is a JSON array of explicitly public repository names, e.g. `["team/product"]`; it defaults to an empty list. Anyone with the dashboard URL can read issue titles, authors, and links for those repositories. Do not include a private repository unless you intend to publish those details. The dashboard does not display `/product` requests.

## Operations

The service deduplicates webhook deliveries and persists notification jobs before acknowledging GitHub. Notification delivery is at least once: a crash after Discord accepts a message can produce a duplicate. Failed notifications retry with backoff. GitHub failures may require manual redelivery. Changing a route affects new issues only; queued notifications retain their original URL. There is no automated retention policy.

Run `python -m unittest discover -s tests -v`; set `TEST_DATABASE_URL` to run the integration test against a disposable Neon database. The test deletes its own test records.
