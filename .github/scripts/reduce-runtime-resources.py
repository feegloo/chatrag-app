"""Change resource limits only, retaining the exact currently serving image."""
import json
import os
import subprocess
import time
import urllib.request

project = os.environ['PROJECT_ID']
region = 'europe-west1'

def gc(*arguments):
    process = subprocess.run(['gcloud', *arguments, '--project='+project, '--region='+region, '--format=json', '--quiet'], capture_output=True, text=True)
    if process.returncode:
        raise RuntimeError(process.stderr[-1800:])
    return json.loads(process.stdout or 'null')

service = gc('run','services','describe','chatrag')
active = [t for t in service['status']['traffic'] if t.get('percent', 0) > 0]
assert len(active) == 1 and active[0]['percent'] == 100, 'Manual review required for split traffic'
rollback = active[0]['revisionName']
revision = gc('run','revisions','describe',rollback)
image = revision['spec']['containers'][0]['image']
assert '@sha256:' in image, 'Require an immutable image digest'
suffix = 'cost-'+os.environ['GITHUB_RUN_ID']
candidate = 'chatrag-'+suffix
print('Rollback revision:', rollback)
print('Testing same image with 1 CPU / 1 GiB:', candidate)
try:
    gc('run','services','update','chatrag','--image='+image,'--cpu=1','--memory=1Gi','--min-instances=0','--max-instances=1','--revision-suffix='+suffix,'--no-traffic','--tag=cost-check')
    for _ in range(60):
        candidate_revision = gc('run','revisions','describe',candidate)
        conditions = candidate_revision['status'].get('conditions', [])
        if any(c['type']=='Ready' and c['status']=='True' for c in conditions):
            break
        if any(c['type']=='Ready' and c['status']=='False' for c in conditions):
            raise RuntimeError(str(conditions))
        time.sleep(5)
    else:
        raise RuntimeError('Exact candidate revision never became ready')
    state = gc('run','services','describe','chatrag')
    test_traffic = next(t for t in state['status']['traffic'] if t.get('tag') == 'cost-check')
    assert test_traffic['revisionName'] == candidate
    with urllib.request.urlopen(test_traffic['url']+'/health', timeout=60) as response:
        assert response.status == 200 and json.load(response).get('ok') is True
    gc('run','services','update-traffic','chatrag','--to-revisions='+candidate+'=100')
    gc('run','services','update-traffic','chatrag','--remove-tags=cost-check')
    final = gc('run','services','describe','chatrag')
    assert any(t.get('revisionName') == candidate and t.get('percent') == 100 for t in final['status']['traffic'])
    limits = gc('run','revisions','describe',candidate)['spec']['containers'][0]['resources']['limits']
    assert limits['cpu'] == '1' and limits['memory'] == '1Gi'
    print('VERIFIED_APPLICATION', json.dumps({'revision':candidate,'limits':limits,'traffic':100,'health':200}))
except Exception:
    gc('run','services','update-traffic','chatrag','--to-revisions='+rollback+'=100','--remove-tags=cost-check')
    raise

gc('run','jobs','update','chatrag-index-on-demand','--cpu=1','--memory=2Gi','--task-timeout=30m','--update-env-vars=JOB_TIMEOUT_SEC=1740,PDF_PAGE_WORKERS=1,PDF_IMAGE_WORKERS=2')
job = gc('run','jobs','describe','chatrag-index-on-demand')
task = job['spec']['template']['spec']['template']['spec']
assert task['containers'][0]['resources']['limits'] == {'cpu':'1','memory':'2Gi'}
print('VERIFIED_INDEX_JOB', json.dumps({'limits':task['containers'][0]['resources']['limits'],'timeout':task['timeoutSeconds']}))
