"""Keep two recent versions per image package, plus referenced deployment images.

No SQL or application calls. Tags protect rollback/runtime images before enabling
repository cleanup. Dry-run is the default; --apply enables the managed policies.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('--apply', action='store_true')
parser.add_argument('--protect-only', action='store_true')
args = parser.parse_args()
project = os.environ['PROJECT_ID']
region = 'europe-west1'

def gc(*arguments):
    process = subprocess.run(['gcloud', *arguments, '--project='+project, '--format=json', '--quiet'], capture_output=True, text=True)
    if process.returncode:
        raise RuntimeError(process.stderr[-1500:])
    return json.loads(process.stdout or 'null')

references = {}
repositories = [('us', 'gcr.io'), ('europe-west1', 'cloud-run-source-deploy')]
subprocess.run(['gcloud','auth','configure-docker','us-docker.pkg.dev,europe-west1-docker.pkg.dev','--quiet'], check=True, capture_output=True)
recent_releases = []
resolved_tags = {}
for location, repository in repositories:
    inventory = gc('artifacts','docker','images','list',location+'-docker.pkg.dev/'+project+'/'+repository,'--include-tags','--limit=10000')
    packages = {}
    for image in inventory:
        packages.setdefault(image['package'], []).append(image)
        for tag in image.get('tags', []):
            resolved_tags[image['package']+':'+tag.rsplit(':', 1)[-1]] = image['version']
    for package, images in packages.items():
        children = set()
        count = 0
        for image in sorted(images, key=lambda image:image['createTime'], reverse=True):
            digest = image['version']
            metadata = image.get('metadata', {})
            media_type = metadata.get('mediaType', '')
            if digest in children:
                continue
            is_index = 'index' in media_type or 'manifest.list' in media_type
            size = metadata.get('imageSizeBytes')
            # BuildKit attestations are separate tiny manifests, not releases.
            if not is_index and (not str(size).isdigit() or int(size) < 100_000):
                continue
            if is_index:
                process = subprocess.run(['docker','buildx','imagetools','inspect','--raw',package+'@'+digest], capture_output=True, text=True, check=True)
                children.update(child['digest'] for child in json.loads(process.stdout).get('manifests', []))
            recent_releases.append((f'deployed-release-{count}', package+'@'+digest))
            count += 1
            if count == 2:
                break
services = gc('run', 'services', 'list', '--platform=managed')
for service in services:
    name = service['metadata']['name']
    service_region = service['metadata'].get('labels', {}).get('cloud.googleapis.com/location', region)
    for i, container in enumerate(service['spec']['template']['spec']['containers']):
        references[f'deployed-service-{name}-template-{i}'] = container['image']
    for traffic in service.get('status', {}).get('traffic', []):
        revision_name = traffic.get('revisionName')
        if revision_name and (traffic.get('percent', 0) > 0 or traffic.get('tag')):
            revision = gc('run', 'revisions', 'describe', revision_name, '--region='+service_region)
            for i, container in enumerate(revision['spec']['containers']):
                references[f'deployed-service-{name}-{traffic.get("tag", "active")}-{i}'] = container['image']
for job in gc('run', 'jobs', 'list', '--region='+region):
    for i, container in enumerate(job['spec']['template']['spec']['template']['spec']['containers']):
        references[f'deployed-job-{job["metadata"]["name"]}-{i}'] = container['image']
for pool in gc('beta', 'run', 'worker-pools', 'list', '--region='+region):
    for i, container in enumerate(pool['spec']['template']['spec']['containers']):
        references[f'deployed-worker-pool-{pool["metadata"]["name"]}-{i}'] = container['image']

for tag, image in sorted(references.items()) + recent_releases:
    if image.startswith('gcr.io/'+project+'/'):
        image = image.replace('gcr.io/'+project+'/', 'us-docker.pkg.dev/'+project+'/gcr.io/', 1)
    affected = ('us-docker.pkg.dev/'+project+'/gcr.io/', 'europe-west1-docker.pkg.dev/'+project+'/cloud-run-source-deploy/')
    if not image.startswith(affected):
        print('Outside cleanup repositories:', tag)
        continue
    # Resolve mutable tags before adding deployment protection tags.
    # Inventory lookup avoids an unrelated Container Analysis permission needed
    # by `docker images describe` on this project.
    digest = image.split('@', 1)[1] if '@' in image else resolved_tags[image]
    package = image.split('@')[0].rsplit(':', 1)[0] if '@' not in image else image.split('@')[0]
    target = package+':'+tag
    previous_digest = resolved_tags.get(target)
    if previous_digest == digest:
        print('Already protected', tag, digest)
        continue
    if previous_digest:
        host, _, repository, package_name = package.split('/', 3)
        location = host.removesuffix('-docker.pkg.dev')
        # Docker tags add deletes/recreates existing tags and needs tags.delete.
        # The generic update command uses tags.update, already held by Writer.
        gc('artifacts','tags','update',tag,'--package='+package_name,
           '--repository='+repository,'--location='+location,'--version='+digest)
    else:
        gc('artifacts', 'docker', 'tags', 'add', package+'@'+digest, target)
    resolved_tags[target] = digest
    print('Protected', tag, digest)

if args.protect_only:
    print('Deployment images protected; cleanup mode was not changed.')
    raise SystemExit(0)

policies = [
    {'name':'delete-old-images', 'action':{'type':'Delete'}, 'condition':{'tagState':'any','olderThan':'86400s'}},
    {'name':'keep-two-recent', 'action':{'type':'Keep'}, 'mostRecentVersions':{'keepCount':2}},
    {'name':'keep-deployed-images', 'action':{'type':'Keep'}, 'condition':{'tagState':'tagged','tagPrefixes':['deployed-']}},
]
with tempfile.TemporaryDirectory() as directory:
    path = Path(directory) / 'policies.json'
    path.write_text(json.dumps(policies))
    for location, repository in repositories:
        gc('artifacts', 'repositories', 'set-cleanup-policies', repository, '--location='+location, '--policy='+str(path), '--no-dry-run' if args.apply else '--dry-run')
        current = gc('artifacts', 'repositories', 'describe', repository, '--location='+location)
        print(json.dumps({key:current.get(key) for key in ('name','sizeBytes','cleanupPolicies','cleanupPolicyDryRun')}))
