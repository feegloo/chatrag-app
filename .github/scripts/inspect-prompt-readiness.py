"""Read-only deployment diagnostic; never starts/stops a database or calls OpenAI."""
import json
import os
import hashlib

import google.auth
from google.auth.transport.requests import AuthorizedSession
from google.cloud import storage
import psycopg2

creds, project = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
session = AuthorizedSession(creds)
root = f'https://sqladmin.googleapis.com/sql/v1beta4/projects/{project}'
response = session.get(root + '/instances/chatrag-db-instance', timeout=30)
state = response.json() if response.ok else {}
report = {'sql_api_http': response.status_code, 'state': state.get('state'),
          'activationPolicy': state.get('settings', {}).get('activationPolicy')}
operations = session.get(root + '/operations', params={'instance': 'chatrag-db-instance', 'maxResults': 3}, timeout=30)
report['operations'] = [{k: op.get(k) for k in ('operationType', 'status', 'startTime', 'endTime', 'error')}
                        for op in operations.json().get('items', [])] if operations.ok else []
for name in ('DATABASE_URL', 'MAIN_DATABASE_URL'):
    url = os.getenv(name)
    if not url:
        report[name] = {'configured': False}
        continue
    try:
        connection = psycopg2.connect(url, connect_timeout=8)
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            assert cursor.fetchone()[0] == 1
        connection.close()
        report[name] = {'connected': True}
    except Exception as error:
        message = str(error).lower()
        report[name] = {'connected': False, 'type': type(error).__name__,
                        'authentication_error': 'authentication failed' in message,
                        'timeout': 'timeout' in message or 'timed out' in message}
report['runtime_database_urls_equal'] = os.getenv('DATABASE_URL') == os.getenv('MAIN_DATABASE_URL')
storage.Client().bucket(os.environ['GCS_BUCKET']).blob(
    'indexing-artifacts/7oGhclnz27qE0gwf/prompt-readiness.json').upload_from_string(json.dumps(report), content_type='application/json')
print(json.dumps(report), flush=True)
