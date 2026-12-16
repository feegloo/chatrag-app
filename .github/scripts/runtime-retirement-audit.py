"""Inventory runtime dependencies without printing credentials or document data."""
import json
import os
import subprocess
from collections import defaultdict
from urllib.parse import urlsplit, urlunsplit

project = os.environ['PROJECT_ID']
region = 'europe-west1'

def gc(*arguments):
    process = subprocess.run(['gcloud', *arguments, '--project=' + project, '--format=json', '--quiet'], capture_output=True, text=True)
    if process.returncode:
        return {'error': process.stderr[-500:]}
    return json.loads(process.stdout or 'null')

def container_spec(resource):
    spec = resource.get('spec', {})
    while 'containers' not in spec and 'template' in spec:
        template = spec['template']
        spec = template.get('spec', template)
    return spec

def clean_url(value):
    parsed = urlsplit(value)
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, '', ''))

services = gc('run', 'services', 'list')
jobs = gc('run', 'jobs', 'list', '--region=' + region)
pools = gc('beta', 'run', 'worker-pools', 'list', '--region=' + region)
schedulers = gc('scheduler', 'jobs', 'list', '--location=' + region)
topics = gc('pubsub', 'topics', 'list')
subscriptions = gc('pubsub', 'subscriptions', 'list')
queues = gc('tasks', 'queues', 'list', '--location=' + region)
report = {}
raw_resources = {}
for kind, resources in [('services', services), ('jobs', jobs), ('worker_pools', pools)]:
    if not isinstance(resources, list):
        report[kind] = resources
        continue
    report[kind] = []
    for resource in resources:
        name = resource['metadata']['name']
        if kind == 'worker_pools':
            resource = gc('beta', 'run', 'worker-pools', 'describe', name, '--region=' + region)
        raw_resources[kind + '/' + name] = resource
        task = container_spec(resource)
        output = {'name': name, 'images': [c.get('image') for c in task.get('containers', [])], 'commands': [c.get('command') for c in task.get('containers', [])], 'annotations': resource.get('metadata', {}).get('annotations', {}), 'template_annotations': resource.get('spec', {}).get('template', {}).get('metadata', {}).get('annotations', {}), 'scaling': resource.get('scaling'), 'spec_keys': list(resource.get('spec', {})), 'top_level_keys': list(resource), 'traffic': resource.get('status', {}).get('traffic'), 'settings': {}, 'env_names': []}
        allowed = {'WORKER_MODE', 'INDEXING_RUN_JOB', 'PUBSUB_TOPIC', 'PUBSUB_SUBSCRIPTION', 'INDEXING_TOPIC', 'CHROMA_MODE', 'VECTOR_BACKEND', 'CHATRAG_RUNTIME_ROLE', 'LIFECYCLE_SERVICE', 'CLOUD_RUN_SERVICE', 'GCP_REGION', 'OTEL_ENABLED', 'OTEL_SDK_DISABLED'}
        for container in task.get('containers', []):
            for variable in container.get('env', []):
                output['env_names'].append(variable['name'])
                if variable['name'] in allowed:
                    output['settings'][variable['name']] = variable.get('value')
        # Last-applied configuration may contain application environment values.
        output['annotations'] = {k:v for k,v in output['annotations'].items() if 'last-applied' not in k}
        report[kind].append(output)
report['schedulers'] = []
if isinstance(schedulers, list):
    for resource in schedulers:
        raw_resources['scheduler/' + resource['name'].rsplit('/', 1)[-1]] = resource
        report['schedulers'].append({'name': resource['name'], 'state': resource.get('state'), 'schedule': resource.get('schedule'), 'http_uri': clean_url(resource.get('httpTarget', {}).get('uri', '')), 'topic': resource.get('pubsubTarget', {}).get('topicName')})
else:
    report['schedulers'] = schedulers
report['topics'] = [t['name'] for t in topics] if isinstance(topics, list) else topics
report['subscriptions'] = []
if isinstance(subscriptions, list):
    for subscription in subscriptions:
        raw_resources['subscription/' + subscription['name'].rsplit('/', 1)[-1]] = subscription
        report['subscriptions'].append({'name':subscription['name'], 'topic':subscription.get('topic'), 'push_endpoint':clean_url(subscription.get('pushConfig', {}).get('pushEndpoint', ''))})
else:
    report['subscriptions'] = subscriptions
report['queues'] = [{'name':q['name'], 'state':q.get('state')} for q in queues] if isinstance(queues,list) else queues
names = {key.split('/', 1)[1] for key in raw_resources}
references = defaultdict(list)
for source, resource in raw_resources.items():
    serialized = json.dumps(resource)
    for name in names:
        if source.split('/', 1)[1] != name and name != 'chatrag' and name in serialized:
            references[name].append(source)
report['referenced_by'] = dict(references)
images = gc('artifacts', 'docker', 'images', 'list', 'us-docker.pkg.dev/' + project + '/gcr.io', '--include-tags', '--limit=10000')
if isinstance(images, list):
    packages = defaultdict(list)
    for image in images:
        packages[image['package'].rsplit('/',1)[-1]].append({'digest':image['version'], 'tags':image.get('tags'), 'size':image.get('metadata', {}).get('imageSizeBytes'), 'created':image.get('createTime')})
    report['registry'] = {name:{'versions':len(items), 'recent':sorted(items,key=lambda i:i.get('created',''),reverse=True)[:3]} for name,items in packages.items()}
else:
    report['registry'] = images
print('RUNTIME_RETIREMENT_INVENTORY=' + json.dumps(report))
