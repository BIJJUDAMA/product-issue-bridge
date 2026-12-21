# Issuebridge

Athena collects Discord feedback and GitHub events in Neon. The Discord and GitHub sources are independently configured and support multiple servers and repositories. No UH2 ingestion API or semantic processing is required.

## Run the bot

In the `bot/` directory, use Python 3.11 or newer. Install with `pip install .` and run `python -m app.main`. Set the environment variables below in your hosting provider; the application does not load `.env` automatically.

- `DATABASE_URL`: Neon PostgreSQL connection string with SSL. The service creates its tables at startup.
- `GITHUB_WEBHOOK_SECRET`: a long random secret, also configured on the GitHub webhooks.
- `DISCORD_ROUTES`: JSON mapping lowercase `owner/repo` to arrays of Discord incoming webhook URLs. Example: `{"team/product":["https://discord.com/api/webhooks/ID/TOKEN"]}`. An empty array records issues without sending notifications. You can supply the UTF-8 JSON encoded as `DISCORD_ROUTES_BASE64` instead.
- `DISCORD_BOT_TOKEN`: Discord application bot token. If omitted, GitHub ingestion still runs, but Discord slash commands are disabled.
- `DISCORD_MONITOR_MESSAGES`: set `true` after enabling the Message Content privileged intent for the application in the Discord Developer Portal. Without it, automatic message collection is disabled; explicit `/feedback` works.
- `GITHUB_PUBLISH_REPOSITORY`: public `owner/repository` for explicit `/feedback` submissions.
- `GITHUB_PUBLISH_TOKEN`: fine-grained token with Issues read/write on that repository. When absent, explicit submissions are saved and queued until the token is configured.
- `PORT`: HTTP listening port, default `8080`.

Invite the bot with `bot` and `applications.commands` scopes. A server manager uses `/feedback-channel` to enable or disable a channel. In enabled channels, the bot records non-bot text messages when message monitoring is enabled. `/feedback` queues the submitted text for publication as a public GitHub issue; users should not include private information. The **Submit feedback** message menu saves a message with its author and original link in the database only. Automatic collection and message-menu submissions are not published. Only explicitly enabled channels are collected. Data already collected is retained when a channel is disabled. Discord gateway events may be missed while the bot is offline; this service does not backfill history.

GitHub events are saved in `github_events` with delivery ID, repository, installation ID if present, event/action and full payload. Supported types include issues, issue comments, discussions and discussion comments, pull requests and reviews, checks, workflows and releases. The current repository webhook uses the configured secret. To receive events from other repositories through a GitHub App, the App must be registered separately with this endpoint and secret, appropriate permissions and event subscriptions, then installed on those repositories. GitHub App registration and installation UI are not implemented here. `/product` comments and new issues additionally populate the existing issue tables.

Deploy the bot on FadeHost with `bot/` as the working directory and `python -m app.main` as the start command. Its GitHub webhook endpoint needs a public web address. All instances sharing a database should have the same routing configuration and webhook secret. Webhook tokens, bot token, and database URL are credentials; do not commit them. Discord webhook URLs are stored in the outbox table, so restrict database access.

## Dashboard

Deploy `dashboard/` as the Vercel project root. Set `DATABASE_URL` and `PUBLIC_REPOS` in Vercel. `PUBLIC_REPOS` is a JSON array of explicitly public repository names, e.g. `["team/product"]`; it defaults to an empty list. Anyone with the dashboard URL can read issue titles, authors, and links for those repositories. Do not include a private repository unless you intend to publish those details. The dashboard does not display `/product` requests.

## Operations

The service deduplicates GitHub deliveries and Discord message IDs. Full GitHub payloads and Discord message content are stored, potentially including private data; restrict database access and configure a retention policy appropriate to your community. GitHub failures may require manual redelivery. Existing GitHub-to-Discord notifications use at-least-once delivery; a crash can cause duplicates. There is no automated retention policy.

Explicit issue submissions are queued atomically with feedback. A job that encounters an error is marked `needs_review` rather than retried automatically, because GitHub may have created an issue before a network failure. A job left `sending` after a restart similarly requires review before retrying to avoid duplicates. The dashboard shows GitHub issues received by the webhook; webhook failures may require redelivery in GitHub.

Run `python -m unittest discover -s tests -v`; set `TEST_DATABASE_URL` to run the integration test against a disposable Neon database. The test deletes its own test records.
