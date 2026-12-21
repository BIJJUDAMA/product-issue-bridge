import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
from urllib.parse import urlparse

import aiohttp
from aiohttp import web
import discord
from discord import app_commands
from app.database import Database

log = logging.getLogger("bridge")


def read_routes():
    raw = os.environ.get("DISCORD_ROUTES")
    if raw is None:
        raw = base64.b64decode(os.environ.get("DISCORD_ROUTES_BASE64", "e30=")).decode()
    routes = json.loads(raw)
    if not isinstance(routes, dict):
        raise ValueError("DISCORD_ROUTES must be an object")
    result = {}
    for repo, urls in routes.items():
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or not isinstance(urls, list):
            raise ValueError("Invalid repository route")
        for url in urls:
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.netloc != "discord.com" or not re.fullmatch(r"/api/webhooks/\d+/[\w-]+", parsed.path) or parsed.query or parsed.fragment:
                raise ValueError("Invalid Discord webhook URL")
        result[repo.lower()] = list(dict.fromkeys(urls))
    return result


def product_command(text):
    match = re.fullmatch(r"\s*/product(?:[ \t]+([^\r\n]*))?\s*", text or "", re.IGNORECASE)
    return (match.group(1) or "").strip() if match else None


def verify_signature(body, signature, secret):
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def create_app(db, secret, routes):
    app = web.Application(client_max_size=2 * 1024 * 1024)

    async def health(_request):
        try:
            await db.health()
            return web.json_response({"ok": True})
        except Exception:
            return web.json_response({"ok": False}, status=503)

    async def github(request):
        body = await request.read()
        if not verify_signature(body, request.headers.get("X-Hub-Signature-256"), secret):
            raise web.HTTPUnauthorized()
        delivery, event = request.headers.get("X-GitHub-Delivery"), request.headers.get("X-GitHub-Event")
        if not delivery or not event:
            raise web.HTTPBadRequest()
        try:
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise ValueError()
        except (ValueError, UnicodeDecodeError):
            raise web.HTTPBadRequest()
        if event == "ping":
            return web.Response(status=200)
        repo = (payload.get("repository") or {}).get("full_name", "").lower()
        if repo not in routes:
            raise web.HTTPForbidden()
        issue, comment = payload.get("issue") or {}, payload.get("comment") or {}
        command = product_command(comment.get("body")) if event == "issue_comment" and payload.get("action") == "created" else None
        is_issue = event == "issues" and payload.get("action") == "opened"
        if not is_issue and command is None:
            return web.Response(status=200)
        if not issue.get("number") or not issue.get("html_url") or (is_issue and not issue.get("title")) or (command is not None and not comment.get("id")):
            raise web.HTTPBadRequest()
        try:
            if is_issue:
                await db.record_issue(delivery, repo, issue, routes[repo])
            else:
                await db.record_command(delivery, repo, issue, comment, command)
        except Exception:
            log.exception("Could not persist GitHub delivery")
            raise web.HTTPInternalServerError()
        return web.Response(status=202)

    app.router.add_get("/health", health)
    app.router.add_post("/webhooks/github", github)
    return app


async def notification_worker(db, session):
    while True:
        try:
            job = await db.claim()
            if job:
                try:
                    async with session.post(job["destination"], json={"content": job["content"], "allowed_mentions": {"parse": []}}, timeout=aiohttp.ClientTimeout(total=15)) as response:
                        if response.status >= 300:
                            raise RuntimeError(f"Discord HTTP {response.status}")
                    await db.sent(job["id"])
                except Exception as exc:
                    await db.failed(job["id"], type(exc).__name__)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Notification worker failed")
        await asyncio.sleep(2)


def create_discord_bot(db, guild_repos):
    class Bot(discord.Client):
        def __init__(self):
            super().__init__(intents=discord.Intents.default())
            self.tree = app_commands.CommandTree(self)

        async def setup_hook(self):
            await self.tree.sync()

    bot = Bot()

    def repos_for(interaction):
        return guild_repos.get(str(interaction.guild_id), []) if interaction.guild_id else []

    async def send_rows(interaction, kind, number=None):
        repos = repos_for(interaction)
        if not repos:
            await interaction.response.send_message("No repositories are configured for this server.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            rows = await (db.list_requests(repos) if kind == "requests" else db.list_issues(repos, number))
            if kind == "requests":
                lines = [f"{r['repository']} #{r['issue_number']} — {str(r['arguments'])[:120]}" for r in rows]
            else:
                lines = [f"{r['repository']} #{r['issue_number']} — {str(r['title'])[:120]}\n{r['url']}" for r in rows]
            await interaction.followup.send(("\n".join(lines) or "No matching records yet.")[:1900], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            log.exception("Discord command query failed")
            await interaction.followup.send("Could not load records right now.", ephemeral=True)

    @bot.tree.command(name="issues", description="Show recent issues for this server")
    async def issues(interaction: discord.Interaction):
        await send_rows(interaction, "issues")

    @bot.tree.command(name="issue", description="Find an issue by number in this server's repositories")
    async def issue(interaction: discord.Interaction, number: int):
        await send_rows(interaction, "issues", number)

    @bot.tree.command(name="requests", description="Show recent product requests for this server")
    async def requests(interaction: discord.Interaction):
        await send_rows(interaction, "requests")

    return bot


async def run():
    secret = os.environ["GITHUB_WEBHOOK_SECRET"]
    routes = read_routes()
    guild_repos = json.loads(os.environ.get("DISCORD_GUILD_REPOS", "{}"))
    if not isinstance(guild_repos, dict) or any(not str(guild).isdigit() or not isinstance(repos, list) or any(not isinstance(r, str) or r.lower() not in routes for r in repos) for guild, repos in guild_repos.items()):
        raise ValueError("Invalid DISCORD_GUILD_REPOS")
    guild_repos = {str(k): [r.lower() for r in v] for k, v in guild_repos.items()}
    async with aiohttp.ClientSession() as session:
        db = Database(os.environ["DATABASE_URL"], session)
        await db.migrate()
        runner = web.AppRunner(create_app(db, secret, routes))
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", "8080"))).start()
        worker = asyncio.create_task(notification_worker(db, session))
        token = os.environ.get("DISCORD_BOT_TOKEN")
        bot = create_discord_bot(db, guild_repos) if token else None
        try:
            if bot:
                async with bot:
                    await bot.start(token)
            else:
                log.warning("DISCORD_BOT_TOKEN not set; Discord slash commands disabled")
                await asyncio.Event().wait()
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            await runner.cleanup()


def main():
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run())


if __name__ == "__main__":
    main()
