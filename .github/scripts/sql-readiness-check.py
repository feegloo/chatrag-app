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
name = 'chatrag-sql-check-' + run_id
job = {'apiVersion': 'run.googleapis.com/v1', 'kind': 'Job',
       'metadata': {'name': name}, 'spec': job['spec']}
task = job['spec']['template']['spec']['template']['spec']
task.update(maxRetries=0, timeoutSeconds='600')
container = task['containers'][0]
bucket = next(e['value'] for e in container['env'] if e['name'] == 'GCS_BUCKET')
report_object = 'verification-results/sql-check-' + run_id + '.json'
code = r'''
import json,os
from urllib.parse import urlparse
import google.auth
import psycopg2
from google.auth.transport.requests import AuthorizedSession
from google.cloud import storage
credentials, project = google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
session = AuthorizedSession(credentials)
report = {'ok': True, 'job_database_host':urlparse(os.environ['DATABASE_URL']).hostname}
try:
    response=session.get('https://sqladmin.googleapis.com/sql/v1beta4/projects/'+project+'/instances',timeout=60)
    report['sql_api_status']=response.status_code
    if response.ok:
        report['instances']=[{'name':i['name'],'state':i.get('state'),'ipAddresses':i.get('ipAddresses'),'activationPolicy':i.get('settings',{}).get('activationPolicy')} for i in response.json().get('items',[])]
    response=session.get('https://run.googleapis.com/v2/projects/'+project+'/locations/europe-west1/services/chatrag-lifecycle',timeout=60)
    if response.ok:
        env={e['name']:e.get('value') for e in response.json()['template']['containers'][0].get('env',[])}
        report['lifecycle_sql_instance']=env.get('LIFECYCLE_SQL_INSTANCE')
    try:
        connection=psycopg2.connect(os.environ['DATABASE_URL'],connect_timeout=15)
        with connection,connection.cursor() as cursor:
            cursor.execute('SELECT 1')
            report['database_connected']=True
            cursor.execute("SELECT column_name FROM information_schema.columns WHERE table_name='conversation_messages' AND column_name IN ('deleted','prompt_message_id')")
            report['columns']=[row[0] for row in cursor.fetchall()]
        connection.close()
    except Exception as error:
        report['database_connected']=False
        report['database_error']=str(error).replace(os.environ['DATABASE_URL'],'[database]')[:400]
except Exception as error:
    report={'ok':False,'detail':str(error)[:800]}
finally:
    storage.Client().bucket(os.environ['GCS_BUCKET']).blob(REPORT_OBJECT).upload_from_string(json.dumps(report),content_type='application/json')
'''.replace('REPORT_OBJECT', repr(report_object))
container['command'] = ['/app/python/.venv/bin/python']
container['args'] = ['-c', 'import base64;exec(base64.b64decode(' + repr(base64.b64encode(code.encode()).decode()) + '))']
container['resources'] = {'limits': {'cpu': '1', 'memory': '512Mi'}}
container['env'] = [e for e in container['env'] if e['name'] != 'INDEX_JOB_MANIFEST']
path = Path(os.environ['RUNNER_TEMP']) / 'sql-check.json'
path.write_text(json.dumps(job))
path.chmod(0o600)
try:
    gc('run', 'jobs', 'replace', str(path), '--region=' + region)
    gc('run', 'jobs', 'execute', name, '--wait', '--region=' + region)
    result = subprocess.run(['gcloud', 'storage', 'cat', 'gs://' + bucket + '/' + report_object],
                            capture_output=True, text=True, check=True)
    report = json.loads(result.stdout)
    print('SQL_RUNTIME_CHECK=' + json.dumps(report))
    if not report['ok']:
        raise RuntimeError(report['detail'])
finally:
    gc('run', 'jobs', 'delete', name, '--region=' + region)
    path.unlink(missing_ok=True)
