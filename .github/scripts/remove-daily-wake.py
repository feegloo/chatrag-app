"""Remove the GCP daily wake schedule and verify it no longer exists."""
import base64
import json
import os
import subprocess
from pathlib import Path

project = os.environ['PROJECT_ID']
region = 'europe-west1'
run_id = os.environ['GITHUB_RUN_ID']


def gc(*arguments):
    result = subprocess.run(
        ['gcloud', *arguments, '--project=' + project, '--format=json', '--quiet'],
        capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr[-1200:])
    return json.loads(result.stdout or 'null')


# Reuse the indexer's identity, which can configure Scheduler. No IAM grants
# or credentials are added, and the temporary configuration job is deleted.
job = gc('run', 'jobs', 'describe', 'chatrag-index-on-demand', '--region=' + region)
name = 'chatrag-remove-wake-' + run_id
job = {'apiVersion': 'run.googleapis.com/v1', 'kind': 'Job',
       'metadata': {'name': name}, 'spec': job['spec']}
task = job['spec']['template']['spec']['template']['spec']
task.update(maxRetries=0, timeoutSeconds='600')
container = task['containers'][0]
bucket = next(e['value'] for e in container['env'] if e['name'] == 'GCS_BUCKET')
report_object = 'verification-results/remove-daily-wake-' + run_id + '.json'
code = r'''
import json
import os
import google.auth
from google.auth.transport.requests import AuthorizedSession
from google.cloud import storage

credentials, project = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
session = AuthorizedSession(credentials)
name = 'projects/' + project + '/locations/europe-west1/jobs/chatrag-daily-wake'
url = 'https://cloudscheduler.googleapis.com/v1/' + name
report = {'ok': False}
try:
    response = session.delete(url, timeout=60)
    if response.status_code != 404:
        response.raise_for_status()
    verification = session.get(url, timeout=60)
    if verification.status_code != 404:
        verification.raise_for_status()
        raise RuntimeError('Scheduler still exists after deletion')
    report = {'ok': True, 'name': name, 'deleted': True, 'verification_http_status': 404}
except Exception as error:
    report = {'ok': False, 'error_type': type(error).__name__, 'detail': str(error)[:800]}
finally:
    storage.Client().bucket(os.environ['GCS_BUCKET']).blob(REPORT_OBJECT).upload_from_string(json.dumps(report), content_type='application/json')
'''.replace('REPORT_OBJECT', repr(report_object))
container['command'] = ['/app/python/.venv/bin/python']
container['args'] = ['-c', 'import base64;exec(base64.b64decode(' + repr(base64.b64encode(code.encode()).decode()) + '))']
container['resources'] = {'limits': {'cpu': '1', 'memory': '512Mi'}}
container['env'] = [e for e in container['env'] if e['name'] != 'INDEX_JOB_MANIFEST']
path = Path(os.environ['RUNNER_TEMP']) / 'remove-daily-wake.json'
path.write_text(json.dumps(job))
path.chmod(0o600)
try:
    gc('run', 'jobs', 'replace', str(path), '--region=' + region)
    gc('run', 'jobs', 'execute', name, '--wait', '--region=' + region)
    result = subprocess.run(['gcloud', 'storage', 'cat', 'gs://' + bucket + '/' + report_object],
                            capture_output=True, text=True, check=True)
    report = json.loads(result.stdout)
    print('DAILY_WAKE_REMOVED=' + json.dumps(report))
    if not report['ok']:
        raise RuntimeError(report['detail'])
finally:
    gc('run', 'jobs', 'delete', name, '--region=' + region)
    path.unlink(missing_ok=True)
