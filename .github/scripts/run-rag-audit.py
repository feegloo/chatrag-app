"""Run a temporary read-only probe in the existing SQL private network."""
import base64
import json
import os
import subprocess
from pathlib import Path

project = os.environ['PROJECT_ID']
region = 'europe-west1'
def gc(*arguments):
    run = subprocess.run(['gcloud', *arguments, '--project='+project, '--region='+region, '--format=json', '--quiet'], capture_output=True, text=True)
    if run.returncode: raise RuntimeError(run.stderr[-2000:])
    return json.loads(run.stdout or 'null')

service = gc('run','services','describe','chatrag')
active = next(t['revisionName'] for t in service['status']['traffic'] if t.get('percent') == 100)
revision = gc('run','revisions','describe',active)
safe_names = {'CHROMA_MODE','WORKER_MODE','OPENAI_CHAT_MODEL','OPENAI_EMBEDDING_MODEL'}
print('PRODUCTION_RUNTIME='+json.dumps({'revision':active,'limits':revision['spec']['containers'][0]['resources']['limits'],'settings':{e['name']:e.get('value') for e in revision['spec']['containers'][0].get('env',[]) if e['name'] in safe_names}}))
job = gc('run','jobs','describe','chatrag-index-on-demand')
name = 'chatrag-rag-audit-'+os.environ['GITHUB_RUN_ID']
job = {'apiVersion':'run.googleapis.com/v1','kind':'Job','metadata':{'name':name},'spec':job['spec']}
task = job['spec']['template']['spec']['template']['spec']
task.update(maxRetries=0,timeoutSeconds='300')
container = task['containers'][0]
container['resources'] = {'limits':{'cpu':'1','memory':'1Gi'}}
code = base64.b64encode(Path('.github/scripts/audit-lalka-rag.py').read_bytes()).decode()
container['command'] = ['/app/python/.venv/bin/python']
container['args'] = ['-c', "import base64;exec(compile(base64.b64decode('"+code+"'),'<read-only-rag-audit>','exec'))"]
container['env'] = [e for e in container.get('env',[]) if e['name'] != 'INDEX_JOB_MANIFEST']
path = Path(os.environ['RUNNER_TEMP']) / 'rag-audit.json'
path.write_text(json.dumps(job))
try:
    gc('run','jobs','replace',str(path))
    execution = gc('run','jobs','execute',name,'--wait')
    execution_name = execution['metadata']['name']
    print('AUDIT_EXECUTION='+execution_name)
    logs = subprocess.run(['gcloud','logging','read',f'resource.type="cloud_run_job" AND resource.labels.job_name="{name}"','--project='+project,'--freshness=30m','--limit=30','--format=value(textPayload)'], capture_output=True, text=True)
    if logs.returncode == 0:
        print(logs.stdout)
    else:
        # Job execution logs are also accessible through the Cloud Run CLI.
        fallback = subprocess.run(['gcloud','beta','run','jobs','executions','logs','read',execution_name,'--project='+project,'--region='+region,'--limit=40'], capture_output=True, text=True)
        print(fallback.stdout)
        if fallback.returncode: raise RuntimeError(fallback.stderr[-1000:])
finally:
    gc('run','jobs','delete',name)
    path.unlink(missing_ok=True)
