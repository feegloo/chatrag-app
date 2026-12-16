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
object_name = 'verification-results/rag-audit-'+os.environ['GITHUB_RUN_ID']+'.json'
bootstrap = """import base64,json,os
from google.cloud import storage
namespace={}
try:
    exec(compile(base64.b64decode(CODE),'<read-only-rag-audit>','exec'),namespace)
    outcome={'ok':True,'result':namespace.get('result',{})}
except Exception as error:
    detail=str(error).replace(os.environ.get('DATABASE_URL','UNUSED'),'[database]')
    outcome={'ok':False,'errorType':type(error).__name__,'detail':detail[-500:]}
storage.Client().bucket(os.environ['GCS_BUCKET']).blob(OBJECT).upload_from_string(json.dumps(outcome),content_type='application/json')
""".replace('CODE', repr(code)).replace('OBJECT',repr(object_name))
container['command'] = ['/app/python/.venv/bin/python']
container['args'] = ['-c', bootstrap]
container['env'] = [e for e in container.get('env',[]) if e['name'] != 'INDEX_JOB_MANIFEST']
path = Path(os.environ['RUNNER_TEMP']) / 'rag-audit.json'
path.write_text(json.dumps(job))
try:
    gc('run','jobs','replace',str(path))
    execution = gc('run','jobs','execute',name,'--wait')
    execution_name = execution['metadata']['name']
    print('AUDIT_EXECUTION='+execution_name)
    bucket = next(e['value'] for e in container['env'] if e['name']=='GCS_BUCKET')
    read = subprocess.run(['gcloud','storage','cat','gs://'+bucket+'/'+object_name], capture_output=True, text=True, check=True)
    outcome = json.loads(read.stdout)
    print('LALKA_RAG_AUDIT='+json.dumps(outcome,ensure_ascii=False))
    subprocess.run(['gcloud','storage','rm','gs://'+bucket+'/'+object_name,'--quiet'], capture_output=True, check=True)
    if not outcome['ok']: raise RuntimeError(outcome['errorType']+': '+outcome['detail'])
finally:
    gc('run','jobs','delete',name)
    path.unlink(missing_ok=True)
