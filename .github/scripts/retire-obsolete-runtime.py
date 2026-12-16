"""Remove retired ChatRAG resources while preserving live images and GCS data."""
import base64
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

project = os.environ['PROJECT_ID']
region = 'europe-west1'
expected_sha = os.environ['VERIFIED_RUNTIME_SHA']
removed = {'worker_pools': [], 'jobs': [], 'services': [], 'revisions': []}
failures = []

def gc(*arguments):
    process = subprocess.run(['gcloud', *arguments, '--project=' + project, '--format=json', '--quiet'], capture_output=True, text=True)
    if process.returncode:
        raise RuntimeError(process.stderr[-1200:])
    return json.loads(process.stdout or 'null')

def remove(kind, name, *arguments):
    try:
        gc(*arguments)
        removed[kind].append(name)
    except RuntimeError as error:
        failures.append({'kind':kind, 'name':name, 'error':str(error)[-500:]})

service = gc('run', 'services', 'describe', 'chatrag', '--region=' + region)
api_container = service['spec']['template']['spec']['containers'][0]
settings = {e['name']:e.get('value') for e in api_container.get('env', [])}
assert expected_sha in api_container['image'], 'Wait for the verified API deployment'
assert settings.get('WORKER_MODE') == 'cloud_run'
assert settings.get('VECTOR_BACKEND') == 'postgres'
assert settings.get('INDEXING_RUN_JOB', '').endswith('/chatrag-index-on-demand')
assert not any(name.startswith('CHROMA') for name in settings)
controller = gc('run', 'services', 'describe', 'chatrag-lifecycle', '--region=' + region)
assert '/chatrag-lifecycle:' + expected_sha in controller['spec']['template']['spec']['containers'][0]['image']
index = gc('run', 'jobs', 'describe', 'chatrag-index-on-demand', '--region=' + region)
assert expected_sha in index['spec']['template']['spec']['template']['spec']['containers'][0]['image']

pools = gc('beta', 'run', 'worker-pools', 'list', '--region=' + region)
for pool in pools:
    if pool['metadata']['name'] == 'chatrag-worker':
        details = gc('beta', 'run', 'worker-pools', 'describe', 'chatrag-worker', '--region=' + region)
        assert details.get('metadata', {}).get('annotations', {}).get('run.googleapis.com/manualInstanceCount') == '0'
        remove('worker_pools', 'chatrag-worker', 'beta', 'run', 'worker-pools', 'delete', 'chatrag-worker', '--region=' + region)

obsolete_jobs = {'chatrag-lifecycle-configure', 'chatrag-lifecycle-probe', 'chatrag-repair-pdf-citations', 'chatrag-retry-lalka', 'chatrag-sleep-check', 'chatrag-vector-migrate'}
for job in gc('run', 'jobs', 'list', '--region=' + region):
    name = job['metadata']['name']
    if name not in obsolete_jobs:
        continue
    executions = gc('run', 'jobs', 'executions', 'list', '--job=' + name, '--region=' + region, '--limit=100')
    running = [e for e in executions if not e.get('status', {}).get('completionTime') and not e.get('status', {}).get('completionTimestamp') and not any(c.get('type') == 'Completed' and c.get('status') in ('True', 'False') for c in e.get('status', {}).get('conditions', []))]
    if running:
        failures.append({'kind':'jobs','name':name,'error':'Execution is still running'})
        continue
    remove('jobs', name, 'run', 'jobs', 'delete', name, '--region=' + region)
for item in gc('run', 'services', 'list'):
    if item['metadata']['name'] == 'chatrag-cost-stage':
        remove('services', 'chatrag-cost-stage', 'run', 'services', 'delete', 'chatrag-cost-stage', '--region=' + region)

# Keep the verified API rollback revision. Old monolithic controller revisions
# are replaced by the tested Node-only controller.
rollback_api = 'chatrag-lean-49790245376'
access_token = subprocess.check_output(['gcloud', 'auth', 'print-access-token'], text=True).strip()
def delete_revision(item):
    service_name, name = item
    url = 'https://run.googleapis.com/v2/projects/' + project + '/locations/' + region + '/services/' + service_name + '/revisions/' + name
    for attempt in range(5):
        try:
            request = urllib.request.Request(url, method='DELETE', headers={'Authorization':'Bearer ' + access_token})
            with urllib.request.urlopen(request, timeout=60) as response:
                json.load(response)
            time.sleep(0.6)
            removed['revisions'].append(name)
            return
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return
            if error.code in (429, 500, 503) and attempt < 4:
                time.sleep(2 ** attempt)
                continue
            failures.append({'kind':'revisions','name':name,'http':error.code})
            return

candidates = []
for service_name in ('chatrag', 'chatrag-lifecycle'):
    current = gc('run', 'services', 'describe', service_name, '--region=' + region)
    protected = {t['revisionName'] for t in current['status'].get('traffic', []) if t.get('revisionName') and (t.get('percent', 0) > 0 or t.get('tag'))}
    protected.add(current['status']['latestReadyRevisionName'])
    protected.add(current['status']['latestCreatedRevisionName'])
    if service_name == 'chatrag':
        protected.add(rollback_api)
    for revision in gc('run', 'revisions', 'list', '--service=' + service_name, '--region=' + region):
        if revision['metadata']['name'] not in protected:
            candidates.append((service_name, revision['metadata']['name']))
with ThreadPoolExecutor(max_workers=2) as executor:
    list(executor.map(delete_revision, candidates))

# Resolve every remaining live reference before removing obsolete image packages.
protected_images = set()
def add_image(image):
    if image.startswith('gcr.io/' + project + '/'):
        image = image.replace('gcr.io/' + project + '/', 'us-docker.pkg.dev/' + project + '/gcr.io/', 1)
    protected_images.add(image)
for resource in gc('run', 'services', 'list'):
    name = resource['metadata']['name']
    for container in resource['spec']['template']['spec']['containers']:
        add_image(container['image'])
    for traffic in resource['status'].get('traffic', []):
        if traffic.get('revisionName') and (traffic.get('percent', 0) > 0 or traffic.get('tag')):
            revision = gc('run', 'revisions', 'describe', traffic['revisionName'], '--region=' + region)
            for container in revision['spec']['containers']:
                add_image(container['image'])
for resource in gc('run', 'jobs', 'list', '--region=' + region):
    for container in resource['spec']['template']['spec']['template']['spec']['containers']:
        add_image(container['image'])
for pool in gc('beta', 'run', 'worker-pools', 'list', '--region=' + region):
    for container in pool['spec']['template']['spec']['containers']:
        add_image(container['image'])
rollback = gc('run', 'revisions', 'describe', rollback_api, '--region=' + region)
add_image(rollback['spec']['containers'][0]['image'])
add_image('us-docker.pkg.dev/' + project + '/gcr.io/chatrag-indexer@sha256:119969c681d42cbf3217bfce036acf741e78045d199a27d6c3d82747e4c90d93')

registry_plan = []
for location, repository in [('us', 'gcr.io'), ('europe-west1', 'cloud-run-source-deploy'), ('europe-west1', 'gcf-artifacts')]:
    root = location + '-docker.pkg.dev/' + project + '/' + repository
    try:
        inventory = gc('artifacts', 'docker', 'images', 'list', root, '--include-tags', '--limit=10000')
    except RuntimeError as error:
        failures.append({'kind':'registry_inventory','name':root,'error':str(error)[-400:]})
        continue
    by_package = {}
    for image in inventory:
        by_package.setdefault(image['package'], []).append(image)
    for package, images in by_package.items():
        package_name = package.removeprefix(root + '/')
        if not (package_name == 'chatrag' or package_name.startswith('chatrag-') or 'chatrag--upload' in package_name):
            continue
        keep = {reference.split('@')[1] for reference in protected_images if reference.startswith(package + '@')}
        for image in images:
            for tag in image.get('tags', []):
                short_tag = tag.rsplit(':', 1)[-1]
                if package + ':' + short_tag in protected_images:
                    keep.add(image['version'])
        # A failed resource deletion keeps its image package available.
        if any(image.startswith(package + ':') or image.startswith(package + '@') for image in protected_images) and not keep:
            raise RuntimeError('Could not resolve a live image reference for ' + package_name)
        if any(image.startswith(package + ':') or image.startswith(package + '@') for image in protected_images) and package_name not in {'chatrag-api','chatrag-indexer','chatrag-lifecycle'} and 'chatrag--upload' not in package_name:
            continue
        resource = 'projects/' + project + '/locations/' + location + '/repositories/' + repository + '/packages/' + urllib.parse.quote(package_name, safe='')
        if 'chatrag--upload' in package_name:
            registry_plan.append({'kind':'function_package','name':resource})
        elif not keep:
            registry_plan.append({'kind':'package','name':resource})
        else:
            for image in images:
                if image['version'] not in keep:
                    registry_plan.append({'kind':'version','name':resource + '/versions/' + urllib.parse.quote(image['version'], safe='')})

runtime = Path('.github/scripts/retire-obsolete-control-plane.py').read_text()
plan = {'registry':registry_plan, 'project':project}
runtime = runtime.replace('RETIREMENT_PLAN', repr(plan))
name = 'chatrag-retirement-' + os.environ['GITHUB_RUN_ID']
object_name = 'verification-results/runtime-retirement-' + os.environ['GITHUB_RUN_ID'] + '.json'
runtime = runtime.replace('REPORT_OBJECT', repr(object_name))
probe = gc('run', 'jobs', 'describe', 'chatrag-index-on-demand', '--region=' + region)
probe = {'apiVersion':'run.googleapis.com/v1','kind':'Job','metadata':{'name':name},'spec':probe['spec']}
task = probe['spec']['template']['spec']['template']['spec']
task.update(maxRetries=0,timeoutSeconds='1200')
container = task['containers'][0]
container['command'] = ['/app/python/.venv/bin/python']
container['args'] = ['-c', 'import base64;exec(base64.b64decode(' + repr(base64.b64encode(runtime.encode()).decode()) + '))']
container['resources'] = {'limits': {'cpu':'1', 'memory':'512Mi'}}
path = Path(os.environ['RUNNER_TEMP']) / 'retirement-control-plane.json'
path.write_text(json.dumps(probe))
path.chmod(0o600)
bucket = next(e['value'] for e in container['env'] if e['name'] == 'GCS_BUCKET')
try:
    gc('run','jobs','replace',str(path),'--region=' + region)
    gc('run','jobs','execute',name,'--wait','--region=' + region)
    process = subprocess.run(['gcloud','storage','cat','gs://' + bucket + '/' + object_name],capture_output=True,text=True,check=True)
    runtime_report = json.loads(process.stdout)
finally:
    gc('run','jobs','delete',name,'--region=' + region)
    path.unlink(missing_ok=True)

remaining_services = [r['metadata']['name'] for r in gc('run','services','list')]
remaining_jobs = [r['metadata']['name'] for r in gc('run','jobs','list','--region=' + region)]
remaining_pools = [r['metadata']['name'] for r in gc('beta','run','worker-pools','list','--region=' + region)]
remaining_revisions = {}
for service_name in ('chatrag', 'chatrag-lifecycle'):
    revisions = gc('run','revisions','list','--service=' + service_name,'--region=' + region)
    remaining_revisions[service_name] = [{'name':r['metadata']['name'],'chroma_env_names':[e['name'] for c in r.get('spec',{}).get('containers',[]) for e in c.get('env',[]) if e['name'].startswith('CHROMA')]} for r in revisions]
report = {'remaining_revisions':remaining_revisions, 'removed':removed,'failures':failures,'control_plane':runtime_report,'remaining_services':remaining_services,'remaining_jobs':remaining_jobs,'remaining_worker_pools':remaining_pools,'gcs_data_preserved':True,'rollback_api_revision':rollback_api}
print('RUNTIME_RETIREMENT_COMPLETE=' + json.dumps(report))
assert not failures, failures
assert not runtime_report.get('failures'), runtime_report.get('failures')
assert 'chatrag-worker' not in remaining_pools
assert 'chatrag-cost-stage' not in remaining_services
assert not obsolete_jobs.intersection(remaining_jobs)
