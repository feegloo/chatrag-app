"""Wake the backend through its normal endpoint, then verify SQL retrieval."""
import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

project = os.environ['PROJECT_ID']
region = 'europe-west1'
def gc(*arguments):
    run = subprocess.run(['gcloud', *arguments, '--project='+project, '--region='+region, '--format=json', '--quiet'], capture_output=True, text=True)
    if run.returncode: raise RuntimeError(run.stderr[-2000:])
    return json.loads(run.stdout or 'null')

deadline = time.monotonic() + 600
wake_accepted = False
while time.monotonic() < deadline:
    try:
        if not wake_accepted:
            request = urllib.request.Request('https://chatrag.app/api/wake', data=b'{}', headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(request, timeout=60) as response:
                assert response.status in (200, 202)
                wake_accepted = True
                print('BACKEND_WAKE_ACCEPTED=' + str(response.status), flush=True)
        with urllib.request.urlopen('https://chatrag.app/api/lifecycle/ready', timeout=20) as response:
            if response.status == 200 and json.load(response).get('ready') is True:
                print('BACKEND_READY=true', flush=True)
                break
    except urllib.error.HTTPError as error:
        if error.code not in (429, 503):
            raise
    except (TimeoutError, urllib.error.URLError):
        pass
    time.sleep(5)
else:
    raise RuntimeError('Backend did not become ready after the normal wake request')

service = gc('run','services','describe','chatrag')
active = next(t['revisionName'] for t in service['status']['traffic'] if t.get('percent') == 100)
revision = gc('run','revisions','describe',active)
safe_names = {'VECTOR_BACKEND','WORKER_MODE','OPENAI_CHAT_MODEL','OPENAI_EMBEDDING_MODEL'}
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
    results={}
    for cid in ['7oGhclnz27qE0gwf']+([EXTRA] if EXTRA else []):
        os.environ['RAG_AUDIT_CONVERSATION']=cid
        namespace={}
        exec(compile(base64.b64decode(CODE),'<read-only-rag-audit>','exec'),namespace)
        results[cid]=namespace.get('result',{})
    import psycopg2
    recovery=json.loads(storage.Client().bucket(os.environ['GCS_BUCKET']).blob('chroma-recovery/49804870437/report.json').download_as_bytes())
    expected={row['target']:row['exported'] for row in recovery}
    connection=psycopg2.connect(os.environ['DATABASE_URL'],connect_timeout=15)
    connection.set_session(readonly=True)
    with connection, connection.cursor() as cursor:
        cursor.execute('SELECT collection_name,count(*) FROM rag_vectors WHERE collection_name=ANY(%s) GROUP BY collection_name',(list(expected),))
        actual=dict(cursor.fetchall())
    connection.close()
    assert all(actual.get(name,0)>=count for name,count in expected.items()), 'Recovered vector preservation failed'
    outcome={'ok':True,'results':results,'chroma_recovery':{'collections':len(expected),'vectors':sum(actual.values()),'all_preserved':True}}
except Exception as error:
    detail=str(error).replace(os.environ.get('DATABASE_URL','UNUSED'),'[database]')
    outcome={'ok':False,'errorType':type(error).__name__,'detail':detail[-500:]}
storage.Client().bucket(os.environ['GCS_BUCKET']).blob(OBJECT).upload_from_string(json.dumps(outcome),content_type='application/json')
""".replace('CODE', repr(code)).replace('OBJECT',repr(object_name)).replace('EXTRA',repr(os.getenv('AUDIT_EXTRA_CONVERSATION','')))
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

# Read existing application logs; do not make a request to the application.
log_filter = ('resource.type="cloud_run_revision" AND resource.labels.service_name="chatrag" '
              'AND ("7oGhclnz27qE0gwf" OR "MvHd60enAp9oJeur")')
logs = subprocess.run(['gcloud','logging','read',log_filter,'--project='+project,
                       '--freshness=2h','--limit=120','--format=json'],
                      capture_output=True,text=True)
if logs.returncode:
    print('GCP_RAG_LOGS='+json.dumps({'available':False,'error':logs.stderr[-300:]}))
else:
    entries = json.loads(logs.stdout or '[]')
    evidence = []
    for entry in entries:
        message = entry.get('textPayload') or entry.get('jsonPayload',{}).get('message','')
        if any(marker in message for marker in ('[FULL PROMPT]','[Q&A LOG] conversation=', 'retriev', 'chunks')):
            evidence.append({'timestamp':entry.get('timestamp'),'message':message[:500]})
    print('GCP_RAG_LOGS='+json.dumps({'available':True,'entries_read':len(entries),'evidence':evidence},ensure_ascii=False))
