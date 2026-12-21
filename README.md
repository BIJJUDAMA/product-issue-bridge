# Product issue bridge

A single Node service can receive GitHub webhooks for many repositories, record new issues and `/product` issue or pull-request comments in PostgreSQL (including Neon), and notify one or more Discord channels per repository. `/product text` only records the request; it does not change GitHub or trigger actions. Anyone allowed to comment can submit a request, so treat it as untrusted input.

## Configuration

Use Node 22 or newer and run `npm ci`, then provide the environment variables in `.env.example` to the process (the app does not load `.env` automatically). `DATABASE_URL` is a Neon PostgreSQL connection string with SSL. `GITHUB_WEBHOOK_SECRET` is a long random shared secret. `DISCORD_ROUTES` is a JSON object: each lowercase `owner/repository` maps to an array of Discord incoming webhook URLs, e.g. `{"team/product":["https://discord.com/api/webhooks/ID/TOKEN"]}`. A repository needs a route to accept events; multiple repositories can point to the same channel and each can have multiple destinations. URLs are credentials: store them as secrets, not in Git. Instances sharing a database must use the same routing configuration and webhook secret.

Start with `npm start`; `GET /health` checks the database. Tables are created on startup. Changes to `DISCORD_ROUTES` require a restart. Outbox entries retain their destination from the moment the issue is recorded; changing routes does not reroute queued entries.

An empty array (for example `{"team/product":[]}`) allows a repository's issues and commands to be stored before any Discord channel is connected; past issues are not sent when a channel is added later.

For command-line environments that make JSON quoting difficult, `DISCORD_ROUTES_BASE64` may instead contain the UTF-8 JSON encoded as base64. If both variables are set, `DISCORD_ROUTES` takes precedence. Base64 does not protect the webhook URLs; handle it as a secret.

For each GitHub repository, create a webhook pointing to `https://YOUR-APP/webhooks/github`, with content type `application/json`, the same secret, and **Issues** and **Issue comments** events. Add the repository to `DISCORD_ROUTES` and create its Discord channel webhook first. Use a separate deployment and secret when repositories do not belong to the same trust boundary: all repositories using this deployment share the signing secret.

Deploy to FadeHost as a Node web app with a public web address and port 8080, setting the variables as private environment values. FadeHost deploys from a Git repository; connect GitHub in its panel if the repository is private. Do not put credentials in Git or paste them into issue comments.

## Data and delivery

`issues` contains repository, issue number, title, URL, author, and creation time. `product_commands` contains comment ID, repository, issue number, author, arguments, comment URL and creation time. `github_deliveries` deduplicates delivery IDs, and `notification_outbox` stores pending/sent notifications, including Discord webhook credentials. Restrict database access accordingly. There is no retention policy or administrative UI yet.

Notifications are retried with backoff. A crash after Discord accepts a message but before the database records success can cause a duplicate; delivery is at least once. GitHub does not automatically redeliver every failed webhook, so monitor deliveries and manually redeliver failures. Removing or rotating a Discord webhook also requires addressing any queued entries containing the old URL.
