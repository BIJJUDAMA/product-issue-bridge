import hashlib
import hmac
import json
import os
import unittest
import uuid

import aiohttp
from aiohttp.test_utils import TestClient, TestServer
from app.database import Database
from app.main import create_app, create_discord_bot, product_command


class MemoryStore:
    def __init__(self):
        self.events = []

    async def health(self):
        pass

    async def record_issue(self, *args):
        self.events.append(args)

    async def record_command(self, *args):
        self.events.append(args)

    async def save_github_event(self, *args):
        self.github_event = args

    async def save_discord_feedback(self, *args):
        self.discord_feedback = args
        return True

    async def configure_channel(self, *args):
        self.channel_configuration = args

    async def channel_enabled(self, *args):
        return True

    async def list_discord_feedback(self, guild_id, channel_id, feedback_id=None):
        self.feedback_query = (guild_id, channel_id, feedback_id)
        return [{'id': 7, 'content': 'Feedback from this channel', 'source_url': None}]


class WebhookTests(unittest.IsolatedAsyncioTestCase):
    async def test_discord_commands_are_registered(self):
        bot = create_discord_bot(None, {})
        self.assertEqual({command.name for command in bot.tree.get_commands()}, {'issues', 'issue', 'requests', 'feedback', 'feedback-channel', 'Submit feedback'})
        await bot.close()

    async def test_signature_routing_and_commands(self):
        self.assertEqual(product_command('/product investigate login'), 'investigate login')
        self.assertEqual(product_command('/product'), '')
        self.assertIsNone(product_command('/production nope'))
        store = MemoryStore()
        async with TestClient(TestServer(create_app(store, 'secret', {'owner/repo': ['channel-a', 'channel-b']}))) as client:
            body = json.dumps({'action': 'opened', 'repository': {'full_name': 'Owner/Repo'}, 'issue': {'number': 1, 'title': 'Problem', 'html_url': 'https://github.com/owner/repo/issues/1'}}).encode()
            signature = 'sha256=' + hmac.new(b'secret', body, hashlib.sha256).hexdigest()
            headers = {'X-GitHub-Event': 'issues', 'X-GitHub-Delivery': 'abc', 'X-Hub-Signature-256': signature}
            response = await client.post('/webhooks/github', data=body, headers={**headers, 'X-Hub-Signature-256': 'bad'})
            self.assertEqual(response.status, 401)
            response = await client.post('/webhooks/github', data=body, headers=headers)
            self.assertEqual(response.status, 202)
            self.assertEqual(store.events[0][1], 'owner/repo')
            self.assertEqual(store.events[0][3], ['channel-a', 'channel-b'])
            self.assertEqual(store.github_event[3], 'issues')
            other = body.replace(b'Owner/Repo', b'Owner/Other')
            signature = 'sha256=' + hmac.new(b'secret', other, hashlib.sha256).hexdigest()
            response = await client.post('/webhooks/github', data=other, headers={**headers, 'X-Hub-Signature-256': signature})
            self.assertEqual(response.status, 403)

    async def test_github_app_discussion_recorded_for_installed_repo(self):
        store = MemoryStore()
        async with TestClient(TestServer(create_app(store, 'secret', {}))) as client:
            body = json.dumps({'action': 'created', 'installation': {'id': 42}, 'repository': {'full_name': 'Team/Product'}, 'discussion': {'title': 'Idea'}}).encode()
            signature = 'sha256=' + hmac.new(b'secret', body, hashlib.sha256).hexdigest()
            response = await client.post('/webhooks/github', data=body, headers={'X-GitHub-Event': 'discussion', 'X-GitHub-Delivery': 'discussion-1', 'X-Hub-Signature-256': signature})
            self.assertEqual(response.status, 200)
            self.assertEqual(store.github_event[:4], ('discussion-1', 'team/product', 42, 'discussion'))

    async def test_monitored_messages_are_saved_with_attribution(self):
        from types import SimpleNamespace
        store = MemoryStore()
        bot = create_discord_bot(store, {}, monitor_messages=True)
        message = SimpleNamespace(guild=SimpleNamespace(id=1), channel=SimpleNamespace(id=2), author=SimpleNamespace(id=3, bot=False), id=4, content='Please add PDF export.', jump_url='https://discord.com/channels/1/2/4')
        await bot.on_message(message)
        self.assertEqual(store.discord_feedback, ('1', '2', '4', 'message', '4', '3', 'Please add PDF export.', 'https://discord.com/channels/1/2/4'))
        await bot.close()

    async def test_channel_setup_requires_server_manager(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        store = MemoryStore()
        bot = create_discord_bot(store, {})
        interaction = SimpleNamespace(guild_id=1, permissions=SimpleNamespace(manage_guild=False), user=SimpleNamespace(id=3), response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))
        channel = SimpleNamespace(id=2, guild=SimpleNamespace(id=1), mention='#feedback')
        command = bot.tree.get_command('feedback-channel')
        await command.callback(interaction, channel, True)
        self.assertFalse(hasattr(store, 'channel_configuration'))
        interaction.permissions.manage_guild = True
        await command.callback(interaction, channel, True)
        self.assertEqual(store.channel_configuration, ('1', '2', '3', True))
        await bot.close()

    async def test_issues_lists_only_the_current_channel(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        store = MemoryStore()
        bot = create_discord_bot(store, {})
        interaction = SimpleNamespace(guild_id=1, channel_id=2, permissions=SimpleNamespace(read_message_history=False), response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()), followup=SimpleNamespace(send=AsyncMock()))
        command = bot.tree.get_command('issues')
        await command.callback(interaction)
        self.assertFalse(hasattr(store, 'feedback_query'))
        interaction.permissions.read_message_history = True
        await command.callback(interaction)
        self.assertEqual(store.feedback_query, ('1', '2', None))
        self.assertIn('Feedback from this channel', interaction.followup.send.await_args.args[0])
        await bot.close()


@unittest.skipUnless(os.environ.get('TEST_DATABASE_URL'), 'TEST_DATABASE_URL not set')
class NeonTests(unittest.IsolatedAsyncioTestCase):
    async def test_persistence_and_deduplication(self):
        async with aiohttp.ClientSession() as session:
            db = Database(os.environ['TEST_DATABASE_URL'], session)
            await db.migrate()
            delivery = str(uuid.uuid4())
            repo = 'test/' + str(uuid.uuid4())
            issue = {'number': 1, 'title': 'Test', 'html_url': 'https://github.com/test/test/issues/1', 'user': {'login': 'test'}}
            try:
                await db.record_issue(delivery, repo, issue, ['a', 'b'])
                await db.record_issue(delivery, repo, issue, ['a', 'b'])
                rows = await db.query('SELECT count(*)::int AS n FROM notification_outbox WHERE delivery_id=$1', [delivery])
                self.assertEqual(int(rows[0]['n']), 2)
                self.assertEqual(len(await db.list_issues([repo])), 1)
            finally:
                await db.query('DELETE FROM notification_outbox WHERE delivery_id=$1', [delivery])
                await db.query('DELETE FROM github_deliveries WHERE delivery_id=$1', [delivery])
                await db.query('DELETE FROM issues WHERE repository=$1', [repo])


if __name__ == '__main__':
    unittest.main()
