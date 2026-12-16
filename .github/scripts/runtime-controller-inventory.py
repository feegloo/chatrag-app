"""Read controller dependencies through the existing runtime service account."""
import base64
import json
import os
import subprocess
from pathlib import Path

project = os.environ['PROJECT_ID']
region = 'europe-west1'

def gc(*arguments):
    result = subprocess.run(['gcloud', *arguments, '--project=' + project, '--region=' + region, '--format=json', '--quiet'], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr[-1200:])
    return json.loads(result.stdout or 'null')

code = '''import json, os, google.auth
from google.auth.transport.requests import AuthorizedSession
from google.cloud import storage
from urllib.parse import urlsplit, urlunsplit
credentials, project = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
session = AuthorizedSession(credentials)
report = {}
endpoints = {
 'schedulers': 'https://cloudscheduler.googleapis.com/v1/projects/' + project + '/locations/europe-west1/jobs',
 'topics': 'https://pubsub.googleapis.com/v1/projects/' + project + '/topics',
 'subscriptions': 'https://pubsub.googleapis.com/v1/projects/' + project + '/subscriptions',
 'queues': 'https://cloudtasks.googleapis.com/v2/projects/' + project + '/locations/europe-west1/queues',
}
for kind, url in endpoints.items():
 response = session.get(url, timeout=30)
 if not response.ok:
  report[kind] = {'http': response.status_code, 'message': response.json().get('error',{}).get('message','')[:250]}
  continue
 data = response.json()
 key = 'jobs' if kind == 'schedulers' else kind
 output = []
 for item in data.get(key, []):
  row = {k:item[k] for k in ('name','state','schedule','topic','deadLetterPolicy') if k in item}
  target = item.get('httpTarget',{}).get('uri') or item.get('pushConfig',{}).get('pushEndpoint')
  if target:
   parsed = urlsplit(target)
   row['target'] = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, '', ''))
  if item.get('pubsubTarget'):
   row['pubsub_topic'] = item['pubsubTarget'].get('topicName')
  output.append(row)
 report[kind] = {'items':output, 'has_more':bool(data.get('nextPageToken'))}
storage.Client().bucket(os.environ['GCS_BUCKET']).blob(OBJECT).upload_from_string(json.dumps(report),content_type='application/json')
'''
name = 'chatrag-controller-audit-' + os.environ['GITHUB_RUN_ID']
object_name = 'verification-results/runtime-controller-audit-' + os.environ['GITHUB_RUN_ID'] + '.json'
code = code.replace('OBJECT', repr(object_name))
code = 'import traceback\ntry:\n' + ''.join('    ' + line + '\n' for line in code.splitlines()) + '\nexcept Exception:\n    from google.cloud import storage\n    import os,json\n    storage.Client().bucket(os.environ["GCS_BUCKET"]).blob(' + repr(object_name) + ').upload_from_string(json.dumps({"runtime_error":traceback.format_exc()}))\n    raise\n'
job = gc('run', 'jobs', 'describe', 'chatrag-index-on-demand')
job = {'apiVersion':'run.googleapis.com/v1','kind':'Job','metadata':{'name':name},'spec':job['spec']}
task = job['spec']['template']['spec']['template']['spec']
task.update(maxRetries=0,timeoutSeconds='180')
container = task['containers'][0]
container['command'] = ['/app/python/.venv/bin/python']
container['args'] = ['-c', 'import base64;exec(base64.b64decode(' + repr(base64.b64encode(code.encode()).decode()) + '))']
container['resources'] = {'limits': {'cpu':'1','memory':'512Mi'}}
path = Path(os.environ['RUNNER_TEMP']) / 'runtime-controller-audit.json'
path.write_text(json.dumps(job))
path.chmod(0o600)
bucket = next(e['value'] for e in container['env'] if e['name']=='GCS_BUCKET')
try:
    gc('run','jobs','replace',str(path))
    try:
        gc('run','jobs','execute',name,'--wait')
    finally:
        detail = subprocess.run(['gcloud','storage','cat','gs://' + bucket + '/' + object_name],capture_output=True,text=True)
        if detail.returncode == 0:
            print('RUNTIME_CONTROLLER_INVENTORY=' + detail.stdout.strip())
    result = subprocess.run(['gcloud','storage','cat','gs://' + bucket + '/' + object_name],capture_output=True,text=True,check=True)
    print('RUNTIME_CONTROLLER_INVENTORY=' + result.stdout.strip())
finally:
    gc('run','jobs','delete',name)
    path.unlink(missing_ok=True)
