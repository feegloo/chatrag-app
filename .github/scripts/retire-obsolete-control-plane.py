"""Remove explicitly retired control-plane resources using the runtime identity."""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

import google.auth
from google.auth.transport.requests import AuthorizedSession
from google.cloud import storage

plan = RETIREMENT_PLAN
project = plan['project']
credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
report = {'schedulers': [], 'topics': [], 'functions': [], 'registry_packages': [], 'registry_versions': [], 'failures': []}

def list_all(url, key):
    session = AuthorizedSession(credentials)
    items = []
    for _ in range(100):
        response = session.get(url, timeout=60)
        response.raise_for_status()
        body = response.json()
        items.extend(body.get(key, []))
        token = body.get('nextPageToken')
        if not token:
            return items
        from urllib.parse import urlencode
        url = url.split('?', 1)[0] + '?' + urlencode({'pageToken':token})
    raise RuntimeError('Incomplete control-plane inventory')

def delete_resource(url, label, name, operation_root=None):
    session = AuthorizedSession(credentials)
    response = session.delete(url, timeout=90)
    if response.status_code == 404:
        return True
    if not response.ok:
        report['failures'].append({'resource':name,'http':response.status_code,'detail':response.json().get('error',{}).get('message','')[:250]})
        return False
    body = response.json() if response.content else {}
    if operation_root and body.get('name') and not body.get('done'):
        operation_url = operation_root + body['name']
        for _ in range(120):
            operation = session.get(operation_url, timeout=60)
            operation.raise_for_status()
            body = operation.json()
            if body.get('done'):
                break
            time.sleep(2)
        else:
            report['failures'].append({'resource':name,'error':'Deletion operation did not complete'})
            return False
    if body.get('error'):
        report['failures'].append({'resource':name,'error':body['error']})
        return False
    report[label].append(name)
    return True

try:
    scheduler_root = 'https://cloudscheduler.googleapis.com/v1/'
    scheduler_name = 'projects/' + project + '/locations/europe-west1/jobs/chatrag-cloudsql-idle'
    schedulers = list_all(scheduler_root + 'projects/' + project + '/locations/europe-west1/jobs', 'jobs')
    for scheduler in schedulers:
        if scheduler['name'] == scheduler_name:
            if scheduler.get('state') != 'PAUSED':
                report['failures'].append({'resource':scheduler_name,'error':'Scheduler was reactivated since audit'})
            else:
                delete_resource(scheduler_root + scheduler_name, 'schedulers', scheduler_name)

    pubsub_root = 'https://pubsub.googleapis.com/v1/'
    retired_topics = {'chatrag-answer-topic','chatrag-worker-topic','chatrag-indexing','chatrag-indexing-dlq'}
    subscriptions = list_all(pubsub_root + 'projects/' + project + '/subscriptions', 'subscriptions')
    topics = list_all(pubsub_root + 'projects/' + project + '/topics', 'topics')
    for topic in topics:
        if topic['name'].rsplit('/',1)[-1] in retired_topics:
            if any(subscription.get('topic') == topic['name'] for subscription in subscriptions):
                report['failures'].append({'resource':topic['name'],'error':'Topic gained a subscription since audit'})
            else:
                delete_resource(pubsub_root + topic['name'], 'topics', topic['name'])

    functions_root = 'https://cloudfunctions.googleapis.com/v2/'
    function_name = 'projects/' + project + '/locations/europe-west1/functions/chatrag-upload'
    function_removed = delete_resource(functions_root + function_name, 'functions', function_name, functions_root)

    def delete_artifact(item):
        if item['kind'] == 'function_package' and not function_removed:
            return
        url = 'https://artifactregistry.googleapis.com/v1/' + item['name']
        label = 'registry_versions' if item['kind'] == 'version' else 'registry_packages'
        if item['kind'] == 'version':
            url += '?force=true'
        delete_resource(url, label, item['name'], 'https://artifactregistry.googleapis.com/v1/')

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(delete_artifact, plan['registry']))
    report['remaining_schedulers'] = [r['name'] for r in list_all(scheduler_root + 'projects/' + project + '/locations/europe-west1/jobs', 'jobs')]
    report['remaining_topics'] = [r['name'] for r in list_all(pubsub_root + 'projects/' + project + '/topics', 'topics')]
    report['remaining_subscriptions'] = [r['name'] for r in list_all(pubsub_root + 'projects/' + project + '/subscriptions', 'subscriptions')]
except Exception as error:
    report['failures'].append({'error_type':type(error).__name__,'detail':str(error)[:350]})
finally:
    storage.Client().bucket(os.environ['GCS_BUCKET']).blob(REPORT_OBJECT).upload_from_string(json.dumps(report),content_type='application/json')
