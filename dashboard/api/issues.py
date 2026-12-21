import json
import os
from http.server import BaseHTTPRequestHandler
import psycopg
from psycopg.rows import dict_row


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            repos = json.loads(os.environ.get('PUBLIC_REPOS', '[]'))
            if not isinstance(repos, list) or any(not isinstance(repo, str) for repo in repos):
                raise ValueError('Invalid PUBLIC_REPOS')
            if not repos:
                return self.respond(200, {'issues': []})
            connection = os.environ['DATABASE_URL']
            query = 'SELECT repository,issue_number,title,url,author,created_at FROM issues WHERE repository = ANY(%s) ORDER BY created_at DESC NULLS LAST LIMIT 100'
            with psycopg.connect(connection, connect_timeout=10, row_factory=dict_row) as conn:
                rows = conn.execute(query, ([repo.lower() for repo in repos],)).fetchall()
            for row in rows:
                if row['created_at'] is not None:
                    row['created_at'] = row['created_at'].isoformat()
            self.respond(200, {'issues': rows})
        except Exception:
            self.respond(503, {'error': 'Issues are temporarily unavailable.'})

    def respond(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
