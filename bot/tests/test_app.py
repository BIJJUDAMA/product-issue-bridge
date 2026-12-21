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


class WebhookTests(unittest.IsolatedAsyncioTestCase):
    async def test_discord_commands_are_registered(self):
        bot = create_discord_bot(None, {})
        self.assertEqual({command.name for command in bot.tree.get_commands()}, {'issues', 'issue', 'requests'})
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
            other = body.replace(b'Owner/Repo', b'Owner/Other')
            signature = 'sha256=' + hmac.new(b'secret', other, hashlib.sha256).hexdigest()
            response = await client.post('/webhooks/github', data=other, headers={**headers, 'X-Hub-Signature-256': signature})
            self.assertEqual(response.status, 403)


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
