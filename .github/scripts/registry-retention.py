"""Retain the deployed release of each ChatRAG image; never delete a live reference.

Default: inventory and deletion plan only. --apply protects live manifests
and deletes only explicitly inventoried unused versions. Repository policies
are owner-managed; --configure-policies is an optional one-time setup flag.
Legacy repositories are removed only when no service, job or execution uses them.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.request

PACKAGES = {'chatrag-api', 'chatrag-indexer', 'chatrag-lifecycle'}


def canonical(image, project):
    return image.replace('gcr.io/' + project + '/', 'us-docker.pkg.dev/' + project + '/gcr.io/', 1) if image.startswith('gcr.io/' + project + '/') else image


def split_image(image):
    if '@' in image:
        return tuple(image.split('@', 1))
    return image.rsplit(':', 1)[0], None


def cleanup_policies():
    return [
        {'name': 'delete-unused', 'action': {'type': 'Delete'}, 'condition': {'tagState': 'any', 'olderThan': '86400s'}},
        {'name': 'keep-current-deployment', 'action': {'type': 'Keep'}, 'condition': {'tagState': 'tagged', 'tagPrefixes': ['deployed-current']}},
    ]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--protect-only', action='store_true')
    parser.add_argument('--remove-legacy', action='store_true')
    parser.add_argument('--configure-policies', action='store_true')
    args = parser.parse_args()
    project = os.environ['PROJECT_ID']
    root = 'europe-west1-docker.pkg.dev/' + project + '/chatrag'
    legacy = [('us', 'gcr.io'), ('europe-west1', 'cloud-run-source-deploy')]

    # A previous deploy can finish while the next build is already uploading.
    # Reconcile after the last deployment, never delete an in-flight candidate.
    github_repository = os.getenv('GITHUB_REPOSITORY')
    if github_repository and (args.apply or args.protect_only):
        active = []
        for status in ('in_progress', 'queued', 'waiting'):
            request = urllib.request.Request(
                f'https://api.github.com/repos/{github_repository}/actions/runs?status={status}&per_page=100',
                headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'], 'Accept': 'application/vnd.github+json'},
            )
            with urllib.request.urlopen(request, timeout=30) as response:
                runs = json.load(response)['workflow_runs']
            active.extend(run['id'] for run in runs if run['name'] in {
                'Build and verify lean API and isolated indexer', 'Deploy lean API and isolated indexer',
            })
        if active:
            print('CLEANUP_PENDING: build/deploy still active: ' + json.dumps(active))
            return

    def gc(*arguments):
        result = subprocess.run(['gcloud', *arguments, '--project=' + project, '--format=json', '--quiet'], capture_output=True, text=True, check=False)
        if result.returncode:
            raise RuntimeError(result.stderr[-2000:])
        return json.loads(result.stdout or 'null')

    references = []
    for service in gc('run', 'services', 'list', '--platform=managed'):
        region = service['metadata']['labels']['cloud.googleapis.com/location']
        references.extend(c['image'] for c in service['spec']['template']['spec']['containers'])
        for traffic in service.get('status', {}).get('traffic', []):
            if traffic.get('revisionName') and (traffic.get('percent', 0) > 0 or traffic.get('tag')):
                revision = gc('run', 'revisions', 'describe', traffic['revisionName'], '--region=' + region)
                references.extend(c['image'] for c in revision['spec']['containers'])
    # Omitting --region inventories all regions, not just the current default.
    for job in gc('run', 'jobs', 'list'):
        region = job['metadata']['labels']['cloud.googleapis.com/location']
        references.extend(c['image'] for c in job['spec']['template']['spec']['template']['spec']['containers'])
        for execution in gc('run', 'jobs', 'executions', 'list', '--job=' + job['metadata']['name'], '--region=' + region):
            if not execution.get('status', {}).get('completionTime'):
                references.extend(c['image'] for c in execution['spec']['template']['spec']['containers'])
    for pool in gc('beta', 'run', 'worker-pools', 'list'):
        references.extend(c['image'] for c in pool['spec']['template']['spec']['containers'])
    references = sorted({canonical(image, project) for image in references})
    print('LIVE_IMAGE_REFERENCES=' + json.dumps(references))
    images = gc('artifacts', 'docker', 'images', 'list', root, '--include-tags', '--limit=10000')
    tags = {image['package'] + ':' + tag.rsplit(':', 1)[-1]: image['version'] for image in images for tag in image.get('tags', [])}
    protected = set()
    for image in references:
        if image.startswith(root + '/'):
            package, digest = split_image(image)
            digest = digest or tags.get(image)
            if not digest:
                raise RuntimeError('Cannot resolve live image: ' + image)
            protected.add(package + '@' + digest)
    if {image.split('@')[0].removeprefix(root + '/') for image in protected} != PACKAGES:
        print('MIGRATION_PENDING: keep all old images until all three runtimes use the regional repository.')
        return
    # Refuse to prune during a concurrent deploy or when an older execution is
    # still live. The next successful deployment will reconcile it safely.
    if len(protected) != len(PACKAGES):
        print('CLEANUP_PENDING: multiple live releases; no versions were deleted.')
        return
    current = set(protected)
    subprocess.run(['gcloud', 'auth', 'configure-docker', 'europe-west1-docker.pkg.dev', '--quiet'], check=True, capture_output=True)
    for image in current:
        raw = subprocess.run(['docker', 'buildx', 'imagetools', 'inspect', '--raw', image], capture_output=True, text=True, check=True)
        manifest = json.loads(raw.stdout)
        protected.update(image.split('@')[0] + '@' + child['digest'] for child in manifest.get('manifests', []))
    deletion = [image['package'] + '@' + image['version'] for image in images
                if image['package'].removeprefix(root + '/') in PACKAGES
                and image['package'] + '@' + image['version'] not in protected]
    print('REGISTRY_CLEANUP_PLAN=' + json.dumps({'keep': sorted(protected), 'delete': deletion, 'apply': args.apply}))
    if not (args.apply or args.protect_only):
        return
    for image in sorted(current):
        package, digest = split_image(image)
        if tags.get(package + ':deployed-current') == digest:
            continue
        if package + ':deployed-current' in tags:
            gc('artifacts', 'tags', 'update', 'deployed-current', '--package=' + package.rsplit('/', 1)[-1], '--repository=chatrag', '--location=europe-west1', '--version=' + digest)
        else:
            gc('artifacts', 'docker', 'tags', 'add', image, package + ':deployed-current')
    if args.protect_only:
        return
    if args.configure_policies:
        with tempfile.TemporaryDirectory() as directory:
            policy = Path(directory) / 'policies.json'
            policy.write_text(json.dumps(cleanup_policies()))
            gc('artifacts', 'repositories', 'set-cleanup-policies', 'chatrag', '--location=europe-west1', '--policy=' + str(policy), '--no-dry-run')
    # Delete parent indexes before their child manifests, then regular versions.
    deletion.sort(key=lambda image: 0 if any(row['package'] + '@' + row['version'] == image and 'index' in row.get('metadata', {}).get('mediaType', '') for row in images) else 1)
    for image in deletion:
        gc('artifacts', 'docker', 'images', 'delete', image, '--delete-tags')
        print('DELETED_UNUSED_VERSION=' + image)
    if args.remove_legacy:
        existing = {repo['name'] for repo in gc('artifacts', 'repositories', 'list', '--location=all')}
        for location, name in legacy:
            prefix = location + '-docker.pkg.dev/' + project + '/' + name + '/'
            resource = f'projects/{project}/locations/{location}/repositories/{name}'
            if resource not in existing:
                continue
            if any(image.startswith(prefix) for image in references):
                raise RuntimeError('Legacy repository is still referenced: ' + resource)
            gc('artifacts', 'repositories', 'delete', name, '--location=' + location)
            print('DELETED_UNUSED_REPOSITORY=' + resource)
    repository = gc('artifacts', 'repositories', 'describe', 'chatrag', '--location=europe-west1')
    final = gc('artifacts', 'docker', 'images', 'list', root, '--include-tags', '--limit=10000')
    print('REGISTRY_RETENTION_VERIFIED=' + json.dumps({'repository': repository['name'], 'sizeBytes': repository.get('sizeBytes'), 'cleanupPolicies': repository.get('cleanupPolicies'), 'cleanupPolicyDryRun': repository.get('cleanupPolicyDryRun'), 'images': final}))


if __name__ == '__main__':
    main()
