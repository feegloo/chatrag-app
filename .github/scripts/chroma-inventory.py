"""Locate historical Chroma configuration and durable snapshots without deleting data."""
import json
import os
import subprocess
import urllib.parse
import urllib.request
from collections import Counter

project = os.environ['PROJECT_ID']
token = subprocess.check_output(['gcloud','auth','print-access-token'],text=True).strip()
def gc(*arguments):
    process = subprocess.run(['gcloud', *arguments, '--project='+project, '--format=json', '--quiet'], capture_output=True, text=True)
    if process.returncode: return {'error':process.stderr[-600:]}
    return json.loads(process.stdout or 'null')

revisions = gc('run','revisions','list','--service=chatrag','--region=europe-west1')
summary = {'revision_modes':{},'historical_sources':[],'snapshots':[],'bucket_scan':[]}
if isinstance(revisions,list):
    modes = Counter()
    seen = set()
    for revision in revisions:
        containers = revision['spec'].get('containers',[])
        if not containers: continue
        env = {e['name']:e.get('value') for e in containers[0].get('env',[])}
        mode = env.get('CHROMA_MODE','default-local')
        modes[mode] += 1
        signature = (mode,bool(env.get('CHROMA_API_KEY')),bool(revision['spec'].get('volumes')))
        if signature not in seen:
            seen.add(signature)
            summary['historical_sources'].append({
                'revision':revision['metadata']['name'],'created':revision['metadata'].get('creationTimestamp'),
                'mode':mode,'has_cloud_api_key':bool(env.get('CHROMA_API_KEY')),
                'has_cloud_tenant':bool(env.get('CHROMA_TENANT')),
                'has_cloud_database':bool(env.get('CHROMA_DATABASE')),
                'persistent_directory':env.get('CHROMA_PERSIST_DIR'),
                'volumes':revision['spec'].get('volumes'),
            })
    summary['revision_modes'] = dict(modes)
else:
    summary['revision_error'] = revisions

buckets = gc('storage','buckets','list')
if isinstance(buckets,list):
    for bucket in buckets:
        name = bucket.get('name','').removeprefix('projects/_/buckets/')
        if not name or not any(word in name.lower() for word in ('chatrag','chroma','chatbotqa')): continue
        objects = []
        page_token = ''
        try:
            for _ in range(10):
                params = {'maxResults':'1000','fields':'items(name,size),nextPageToken'}
                if page_token: params['pageToken'] = page_token
                request = urllib.request.Request('https://storage.googleapis.com/storage/v1/b/'+name+'/o?'+urllib.parse.urlencode(params),headers={'Authorization':'Bearer '+token})
                with urllib.request.urlopen(request,timeout=60) as response: page = json.load(response)
                objects.extend(page.get('items',[]))
                page_token = page.get('nextPageToken','')
                if not page_token: break
        except Exception as error:
            summary['bucket_scan'].append({'bucket':name,'error':type(error).__name__})
            continue
        count = 0
        for item in objects:
            object_name = item.get('name',item.get('url','')) if isinstance(item,dict) else str(item)
            if any(word in object_name.lower() for word in ('chroma','sqlite','vector-backup','embedding-backup')):
                count += 1
                if count <= 30: summary['snapshots'].append({'bucket':name,'object':object_name})
        summary['bucket_scan'].append({'bucket':name,'listed':len(objects),'truncated':bool(page_token),'snapshot_candidates':count})
else:
    summary['bucket_error'] = buckets
job = gc('run','jobs','describe','chatrag-vector-migrate','--region=europe-west1')
if 'spec' in job:
    task = job['spec']['template']['spec']['template']['spec']
    args = task['containers'][0].get('args',[])
    summary['previous_migration_job'] = {
        'entrypoint':task['containers'][0].get('command'),
        'uses_schema_migration_only':any('migrate-vectors.js' in arg for arg in args),
        'last_execution':job.get('status',{}).get('latestCreatedExecution'),
    }
print('CHROMA_PRESERVATION_INVENTORY='+json.dumps(summary))
