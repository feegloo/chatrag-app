"""Configure and exercise the GCP daily wake schedule using the runtime identity."""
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
name = 'chatrag-configure-wake-' + run_id
job = {'apiVersion': 'run.googleapis.com/v1', 'kind': 'Job',
       'metadata': {'name': name}, 'spec': job['spec']}
task = job['spec']['template']['spec']['template']['spec']
task.update(maxRetries=0, timeoutSeconds='600')
container = task['containers'][0]
bucket = next(e['value'] for e in container['env'] if e['name'] == 'GCS_BUCKET')
report_object = 'verification-results/daily-wake-' + run_id + '.json'
code = r'''
import base64
import datetime
import json
import os
import time

import google.auth
from google.auth.transport.requests import AuthorizedSession
from google.cloud import storage

credentials, project = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
session = AuthorizedSession(credentials)
root = 'https://cloudscheduler.googleapis.com/v1/'
parent = 'projects/' + project + '/locations/europe-west1'
name = parent + '/jobs/chatrag-daily-wake'
url = root + name
config = {
    'name': name,
    'description': 'Daily 17:50 Warsaw wake through the same public endpoint as the homepage.',
    'schedule': '50 17 * * *',
    'timeZone': 'Europe/Warsaw',
    'httpTarget': {
        'uri': 'https://chatrag.app/api/wake',
        'httpMethod': 'POST',
        'headers': {'Content-Type': 'application/json'},
        'body': base64.b64encode(b'{}').decode(),
    },
    'attemptDeadline': '180s',
    'retryConfig': {'retryCount': 5, 'maxRetryDuration': '600s',
                    'minBackoffDuration': '15s', 'maxBackoffDuration': '120s', 'maxDoublings': 3},
}
report = {'ok': False}
try:
    existing = session.get(url, timeout=60)
    if existing.status_code == 404:
        configured = session.post(root + parent + '/jobs', json=config, timeout=60)
    else:
        existing.raise_for_status()
        configured = session.patch(url, params={'updateMask': 'description,schedule,timeZone,httpTarget,attemptDeadline,retryConfig'}, json=config, timeout=60)
    configured.raise_for_status()
    if configured.json().get('state') == 'PAUSED':
        resumed = session.post(url + ':resume', json={}, timeout=60)
        resumed.raise_for_status()
    checked = session.get(url, timeout=60)
    checked.raise_for_status()
    actual = checked.json()
    assert actual['state'] == 'ENABLED'
    assert actual['schedule'] == config['schedule'] and actual['timeZone'] == config['timeZone']
    assert actual['httpTarget']['uri'] == config['httpTarget']['uri']
    assert actual['httpTarget']['httpMethod'] == 'POST'
    before = actual.get('lastAttemptTime')
    started = datetime.datetime.now(datetime.UTC).isoformat()
    test = session.post(url + ':run', json={}, timeout=60)
    test.raise_for_status()
    # Wait for the manual Scheduler attempt and its target response. Execution
    # logs provide additional HTTP evidence when Cloud Logging is available.
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        current = session.get(url, timeout=60)
        current.raise_for_status()
        actual = current.json()
        if actual.get('lastAttemptTime') and actual.get('lastAttemptTime') != before:
            time.sleep(10)
            finished = session.get(url, timeout=60)
            finished.raise_for_status()
            actual = finished.json()
            if actual.get('status', {}).get('code', 0) == 0:
                break
        time.sleep(5)
    else:
        raise RuntimeError('Scheduler wake test did not succeed: ' + str(actual.get('status')))
    logs = session.post('https://logging.googleapis.com/v2/entries:list', json={
        'resourceNames': ['projects/' + project],
        'filter': 'resource.type="cloud_scheduler_job" AND resource.labels.job_id="chatrag-daily-wake" AND timestamp>="' + started + '"',
        'orderBy': 'timestamp desc', 'pageSize': 20,
    }, timeout=60)
    evidence = []
    if logs.ok:
        evidence = [{'severity': e.get('severity'), 'payload': e.get('jsonPayload', {}),
                     'http_status': e.get('httpRequest', {}).get('status')}
                    for e in logs.json().get('entries', [])]
    report = {'ok': True, 'name': name, 'state': actual['state'],
              'schedule': actual['schedule'], 'timeZone': actual['timeZone'],
              'target': actual['httpTarget']['uri'], 'method': actual['httpTarget']['httpMethod'],
              'lastAttemptTime': actual.get('lastAttemptTime'),
              'status': actual.get('status', {}), 'nextRun': actual.get('scheduleTime'),
              'execution_logs': evidence}
except Exception as error:
    report = {'ok': False, 'error_type': type(error).__name__, 'detail': str(error)[:800]}
finally:
    storage.Client().bucket(os.environ['GCS_BUCKET']).blob(REPORT_OBJECT).upload_from_string(json.dumps(report), content_type='application/json')
'''.replace('REPORT_OBJECT', repr(report_object))
container['command'] = ['/app/python/.venv/bin/python']
container['args'] = ['-c', 'import base64;exec(base64.b64decode(' + repr(base64.b64encode(code.encode()).decode()) + '))']
container['resources'] = {'limits': {'cpu': '1', 'memory': '512Mi'}}
container['env'] = [e for e in container['env'] if e['name'] != 'INDEX_JOB_MANIFEST']
path = Path(os.environ['RUNNER_TEMP']) / 'configure-daily-wake.json'
path.write_text(json.dumps(job))
path.chmod(0o600)
try:
    gc('run', 'jobs', 'replace', str(path), '--region=' + region)
    gc('run', 'jobs', 'execute', name, '--wait', '--region=' + region)
    result = subprocess.run(['gcloud', 'storage', 'cat', 'gs://' + bucket + '/' + report_object],
                            capture_output=True, text=True, check=True)
    report = json.loads(result.stdout)
    print('DAILY_WAKE_CONFIGURED=' + json.dumps(report))
    if not report['ok']:
        raise RuntimeError(report['detail'])
finally:
    gc('run', 'jobs', 'delete', name, '--region=' + region)
    path.unlink(missing_ok=True)
