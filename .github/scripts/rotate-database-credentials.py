import base64, copy, concurrent.futures, json, os, pathlib, shutil, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

PHASE = sys.argv[1]
ROOT = pathlib.Path(os.environ['RUNNER_TEMP']) / 'database-credential-rotation'
ROOT.mkdir(mode=0o700, exist_ok=True)
os.chmod(ROOT, 0o700)
PROJECT = os.environ['PROJECT_ID']
REGION = 'europe-west1'
JOB = 'chatrag-database-password-rotation'
RUN = os.environ['GITHUB_RUN_ID']
BASE = 'https://run.googleapis.com/v2/'
PARENT = f'projects/{PROJECT}/locations/{REGION}'
NEW = os.environ.get('NEW_DATABASE_URL', '')
DEBUG = os.environ.get('NEW_DEBUG_PASS', '')
ARGS = ['--project', PROJECT, '--region', REGION, '--quiet']
STATE_FILE = ROOT / 'state.json'
TOKEN = None

def note(message):
    print(message, flush=True)

def cli(*args):
    result = subprocess.run(['gcloud', *args], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise RuntimeError('GCP command failed: ' + ' '.join(args[:3]) + '; response omitted to protect credentials')
    return result.stdout

def access_token():
    global TOKEN
    if not TOKEN:
        TOKEN = cli('auth', 'print-access-token').strip()
    return TOKEN

def request(path, method='GET', body=None):
    raw = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=raw, headers={'Authorization': 'Bearer ' + access_token(), **({'Content-Type': 'application/json'} if raw is not None else {})}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError('Cloud Run administrative request failed with HTTP ' + str(error.code)) from None

def wait_operation(operation):
    deadline = time.time() + 600
    while not operation.get('done'):
        if time.time() > deadline:
            raise RuntimeError('Cloud Run operation timeout')
        time.sleep(3)
        operation = request(operation['name'])
    if operation.get('error'):
        raise RuntimeError('Cloud Run operation returned an error; details omitted')

def collect(kind):
    values = []
    token = ''
    while True:
        data = request(PARENT + '/' + kind + ('?pageToken=' + urllib.parse.quote(token, safe='') if token else ''))
        values.extend(data.get(kind, []))
        token = data.get('nextPageToken')
        if not token:
            return values

def template(resource):
    value = resource.get('template', {})
    return value.get('template', value)

def env(resource):
    containers = template(resource).get('containers', [])
    if len(containers) != 1:
        raise RuntimeError('Expected exactly one application container')
    return {entry['name']: entry.get('value') for entry in containers[0].get('env', [])}

def target(value):
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme not in ('postgres', 'postgresql') or parsed.fragment or not parsed.hostname or not parsed.password:
            raise ValueError()
        return {'host': parsed.hostname, 'port': parsed.port or 5432, 'database': urllib.parse.unquote(parsed.path.lstrip('/')), 'username': urllib.parse.unquote(parsed.username or '')}
    except Exception:
        raise RuntimeError('DATABASE_URL is malformed; no secret values were printed') from None

def save(state):
    STATE_FILE.write_text(json.dumps(state))

def load():
    return json.loads(STATE_FILE.read_text())

def flags(values, name='flags'):
    path = ROOT / (name + '.json')
    path.write_text(json.dumps({'--update-env-vars': values}))
    return '--flags-file=' + str(path)

def gcloud(*args):
    return cli(*args, *ARGS)

def raw_status(url, method='GET', body=None, headers=None, timeout=30):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()

def ready(url):
    try:
        status, body = raw_status(url + '/api/lifecycle/ready', timeout=20)
        return status == 200 and json.loads(body).get('ready') is True
    except Exception:
        return False

def wake():
    for _ in range(30):
        status, _ = raw_status('https://chatrag.app/api/wake', method='POST', body=b'{}', headers={'Content-Type': 'application/json'}, timeout=60)
        if status in (200, 202):
            return
        if status != 503:
            raise RuntimeError('Normal lifecycle wake was rejected')
        time.sleep(6)
    raise RuntimeError('Normal lifecycle wake was not accepted')

def task(state, action):
    path = ROOT / 'task-env.json'
    values = {'OLD_DATABASE_URL': state['oldUrl'], 'NEW_DATABASE_URL': NEW, 'GCP_PROJECT_ID': PROJECT, 'GCS_BUCKET': state['bucket'], 'ROTATION_RUN_ID': RUN, 'ROTATION_ACTION': action}
    path.write_text(json.dumps(values))
    gcloud('run', 'jobs', 'update', JOB, '--env-vars-file=' + str(path))
    execution_ok = True
    try:
        gcloud('run', 'jobs', 'execute', JOB, '--wait')
    except Exception:
        execution_ok = False
    try:
        result = json.loads(cli('storage', 'cat', f"gs://{state['bucket']}/lifecycle/diagnostics/database-rotation-{RUN}-{action}.json", '--project', PROJECT))
    except Exception:
        raise RuntimeError('Credential task result unavailable; database state must be verified') from None
    if not execution_ok or result.get('success') is not True:
        note(json.dumps({key: value for key, value in result.items() if key != 'operationId'}))
        raise RuntimeError('Credential task did not succeed')
    note(json.dumps(result))
    return result

def update_service(resource, url, suffix):
    name = resource['name'].rsplit('/', 1)[1]
    path = flags({'DATABASE_URL': url, 'DEBUG_PASS': DEBUG}, 'service-' + name + '-' + suffix)
    gcloud('run', 'services', 'update', name, '--no-traffic', '--tag', 'database-rotation', path)
    meta = json.loads(gcloud('run', 'services', 'describe', name, '--format=json'))
    candidate = next(entry for entry in meta['status']['traffic'] if entry.get('tag') == 'database-rotation')
    if name == 'chatrag':
        if not ready(candidate['url']):
            raise RuntimeError('Main candidate cannot connect to PostgreSQL')
    gcloud('run', 'services', 'update-traffic', name, '--to-revisions=' + candidate['revisionName'] + '=100')
    gcloud('run', 'services', 'update-traffic', name, '--to-latest', '--clear-tags')
    note('Updated database credential in service ' + name)

def update_other(resource, kind, url):
    if kind == 'jobs':
        name = resource['name'].rsplit('/', 1)[1]
        gcloud('run', 'jobs', 'update', name, flags({'DATABASE_URL': url}, 'job-' + name))
        note('Updated database credential in job ' + name)
        return
    containers = copy.deepcopy(template(resource)['containers'])
    for container in containers:
        for entry in container.get('env', []):
            if entry['name'] == 'DATABASE_URL':
                entry.clear()
                entry.update({'name': 'DATABASE_URL', 'value': url})
    nested = {'containers': containers}
    mask = 'template.containers'
    if kind == 'jobs':
        nested = {'template': nested}
        mask = 'template.template.containers'
    wait_operation(request(resource['name'] + '?updateMask=' + mask, 'PATCH', {'name': resource['name'], 'template': nested}))
    note('Updated database credential in ' + kind + ' ' + resource['name'].rsplit('/', 1)[1])

def same_unrelated_env(before, after, service=False):
    excluded = {'DATABASE_URL', 'DEBUG_PASS'} if service else {'DATABASE_URL'}
    def clean(resource):
        return {entry['name']: entry for entry in template(resource)['containers'][0].get('env', []) if entry['name'] not in excluded}
    return clean(before) == clean(after)

try:
    if PHASE == 'preflight':
        if not NEW or not DEBUG:
            raise RuntimeError('Required GitHub secrets are missing')
        resources = {kind: collect(kind) for kind in ('services', 'jobs', 'workerPools')}
        main = next(value for value in resources['services'] if value['name'].endswith('/services/chatrag'))
        existing_rotation = next((entry for entry in resources['jobs'] if entry['name'].endswith('/jobs/' + JOB)), None)
        old = env(main).get('DATABASE_URL')
        if existing_rotation:
            recovery = env(existing_rotation)
            if not os.environ.get('RECOVERY_RUN_ID') or recovery.get('ROTATION_RUN_ID') != os.environ['RECOVERY_RUN_ID'] or recovery.get('NEW_DATABASE_URL') != NEW:
                raise RuntimeError('Existing recovery task does not match the explicitly identified previous attempt')
            old = recovery.get('OLD_DATABASE_URL')
        if not old or target(NEW) != target(old):
            raise RuntimeError('New URL changes the host, port, username or database; no changes made')
        old_parsed, new_parsed = urllib.parse.urlsplit(old), urllib.parse.urlsplit(NEW)
        if urllib.parse.unquote(old_parsed.password) == urllib.parse.unquote(new_parsed.password):
            raise RuntimeError('The database password has not changed; no rotation performed')
        if old_parsed.query != new_parsed.query:
            raise RuntimeError('Connection options changed; no mutation performed')
        chosen = {}
        for kind, entries in resources.items():
            chosen[kind] = []
            for entry in entries:
                value = env(entry).get('DATABASE_URL')
                if value and target(value) == target(old):
                    if value not in (old, NEW):
                        raise RuntimeError('Consumer has an unknown database credential; review required')
                    chosen[kind].append(entry)
        required = {'services': {'chatrag', 'chatrag-cost-stage'}, 'jobs': {'chatrag-index-on-demand', 'chatrag-repair-pdf-citations', 'chatrag-retry-lalka', 'chatrag-vector-migrate'}, 'workerPools': {'chatrag-worker'}}
        for kind, names in required.items():
            if not names.issubset({entry['name'].rsplit('/', 1)[1] for entry in chosen[kind]}):
                raise RuntimeError('Database consumer inventory differs from the reviewed target set')
        for job in chosen['jobs']:
            data = request(job['name'] + '/executions?pageSize=100')
            if data.get('nextPageToken') or any(not item.get('completionTime') for item in data.get('executions', [])):
                raise RuntimeError('Active or unreviewed job executions prevent safe password rotation')
        state = {'oldUrl': old, 'main': main, 'resources': chosen, 'bucket': env(main).get('GCS_BUCKET') or os.environ.get('GCS_BUCKET'), 'rotationAttempted': False, 'committed': False, 'rollbackFailed': False, 'jobCreated': bool(existing_rotation), 'adoptedRecovery': bool(existing_rotation)}
        if not state['bucket']:
            raise RuntimeError('Missing proof storage bucket')
        save(state)
        note(json.dumps({'targetValidated': True, 'target': target(old), 'consumers': {key: [entry['name'].rsplit('/', 1)[1] for entry in values] for key, values in chosen.items()}}))
    elif PHASE == 'wake':
        state = load()
        wake()
        for _ in range(90):
            if ready(state['main']['uri']):
                note('PostgreSQL is reachable through the existing application lifecycle')
                break
            time.sleep(10)
        else:
            raise RuntimeError('PostgreSQL readiness timeout; password unchanged')
    elif PHASE == 'prepare':
        state = load()
        script = pathlib.Path('.github/scripts/database-credential-task.mjs').read_bytes()
        encoded = base64.b64encode(script).decode()
        values = {'OLD_DATABASE_URL': state['oldUrl'], 'NEW_DATABASE_URL': NEW, 'GCP_PROJECT_ID': PROJECT, 'GCS_BUCKET': state['bucket'], 'ROTATION_RUN_ID': RUN, 'ROTATION_ACTION': 'precheck'}
        path = ROOT / 'task-env.json'
        path.write_text(json.dumps(values))
        image = template(state['main'])['containers'][0]['image']
        account = state['main']['template'].get('serviceAccount')
        command = ['run', 'jobs', 'deploy', JOB, '--image', image, '--network', 'default', '--subnet', 'default', '--vpc-egress', 'private-ranges-only', '--memory', '512Mi', '--cpu', '1', '--max-retries', '0', '--task-timeout', '12m', '--env-vars-file=' + str(path), '--command', 'node', '--args', "^@^--input-type=module@--eval@await import('data:text/javascript;base64," + encoded + "')"]
        if account:
            command += ['--service-account', account]
        gcloud(*command)
        state['jobCreated'] = True
        save(state)
        task(state, 'precheck')
    elif PHASE == 'rotate':
        state = load()
        wake()
        for attempt in range(31):
            active = False
            for job in state['resources']['jobs']:
                data = request(job['name'] + '/executions?pageSize=100')
                if data.get('nextPageToken') or any(not item.get('completionTime') for item in data.get('executions', [])):
                    active = True
            if not active:
                break
            if attempt == 30:
                raise RuntimeError('Indexing remains active; PostgreSQL password was not changed')
            note('Waiting for active database jobs before changing credentials')
            time.sleep(20)
        state['rotationAttempted'] = True
        save(state)
        try:
            task(state, 'rotate')
            # Update live services first, then idle indexing/repair jobs and the stopped worker pool.
            for resource in sorted(state['resources']['services'], key=lambda value: not value['name'].endswith('/services/chatrag')):
                update_service(resource, NEW, 'new')
            tasks = [(entry, kind) for kind in ('jobs', 'workerPools') for entry in state['resources'][kind]]
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
                futures = [executor.submit(update_other, entry, kind, NEW) for entry, kind in tasks]
                for future in futures:
                    future.result()
            for kind, entries in state['resources'].items():
                for entry in entries:
                    current = request(entry['name'])
                    if env(current).get('DATABASE_URL') != NEW or not same_unrelated_env(entry, current, kind == 'services'):
                        raise RuntimeError('Final environment consistency check failed')
                    if kind == 'jobs':
                        def task_without_database(value):
                            result = copy.deepcopy(template(value))
                            for container in result.get('containers', []):
                                container['env'] = sorted([entry for entry in container.get('env', []) if entry['name'] != 'DATABASE_URL'], key=lambda entry: entry['name'])
                            return result
                        if task_without_database(current) != task_without_database(entry):
                            raise RuntimeError('Job task configuration changed beyond DATABASE_URL')
                        for key in ('parallelism', 'taskCount'):
                            if current['template'].get(key) != entry['template'].get(key):
                                raise RuntimeError('Job execution configuration unexpectedly changed')
                    if kind == 'services':
                        if current.get('scaling') != entry.get('scaling') or current['template'].get('scaling') != entry['template'].get('scaling'):
                            raise RuntimeError('Service scaling unexpectedly changed')
                        if env(current).get('DEBUG_PASS') != DEBUG:
                            raise RuntimeError('Debug credential is not synchronized')
                    if kind == 'workerPools' and current.get('scaling') != entry.get('scaling'):
                        raise RuntimeError('Worker pool scaling unexpectedly changed')
            if not ready(state['main']['uri']):
                raise RuntimeError('Production backend readiness check failed')
            task(state, 'verify')
            state['committed'] = True
            save(state)
            note(json.dumps({'success': True, 'databasePasswordRotated': True, 'newPasswordVerified': True, 'oldPasswordRejected': True, 'consumersUpdated': sum(len(value) for value in state['resources'].values()), 'githubSecretMatchesAllConsumers': True, 'scalingPreserved': True}))
        except BaseException:
            note('Rotation failed; attempting to restore the previous database credential and consumer configuration')
            try:
                task(state, 'rollback')
                for resource in state['resources']['services']:
                    update_service(resource, state['oldUrl'], 'rollback')
                for kind in ('jobs', 'workerPools'):
                    for entry in state['resources'][kind]:
                        update_other(entry, kind, state['oldUrl'])
                state['rollbackVerified'] = True
            except BaseException:
                state['rollbackFailed'] = True
                note('Rollback was not fully verified; retaining the recovery job and its private credential configuration')
            save(state)
            raise
    elif PHASE == 'cleanup':
        if STATE_FILE.exists():
            state = load()
            if state.get('jobCreated') and not state.get('rollbackFailed') and (not state.get('adoptedRecovery') or state.get('committed') or state.get('rollbackVerified')):
                gcloud('run', 'jobs', 'delete', JOB)
                note('Temporary credential rotation job removed')
            if state.get('rollbackVerified'):
                note('Database credential was restored, but the GitHub DATABASE_URL secret still requires reconciliation')
            if state.get('rollbackFailed'):
                raise RuntimeError('Recovery job retained because rollback is unverified')
    else:
        raise RuntimeError('Unknown phase')
except Exception as error:
    # Never emit URL/password values, raw API bodies or library exceptions.
    if isinstance(error, RuntimeError):
        note(str(error))
    else:
        note('Credential rotation phase failed; technical details omitted to protect secrets')
    sys.exit(1)
