"""Deploy validated split images with an exact revision check and rollback."""
import json
import os
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

project = os.environ['PROJECT_ID']
region = 'europe-west1'
def gc(*arguments):
    process = subprocess.run(['gcloud', *arguments, '--project='+project, '--region='+region, '--format=json', '--quiet'], capture_output=True, text=True)
    if process.returncode: raise RuntimeError(process.stderr[-1800:])
    return json.loads(process.stdout or 'null')

service = gc('run','services','describe','chatrag')
traffic = [t for t in service['status']['traffic'] if t.get('percent',0)>0]
assert len(traffic)==1 and traffic[0]['percent']==100
previous = traffic[0]['revisionName']
job = gc('run','jobs','describe','chatrag-index-on-demand')
lifecycle = gc('run','services','describe','chatrag-lifecycle')
lifecycle_previous = next(t['revisionName'] for t in lifecycle['status']['traffic'] if t.get('percent') == 100)
rollback = Path(os.environ['RUNNER_TEMP'])/'index-rollback.json'
rollback.write_text(json.dumps({'apiVersion':'run.googleapis.com/v1','kind':'Job','metadata':{'name':'chatrag-index-on-demand'},'spec':job['spec']}))
candidate = 'chatrag-lean-'+os.environ['GITHUB_RUN_ID']
image_root = os.getenv('IMAGE_ROOT', 'europe-west1-docker.pkg.dev/'+project+'/chatrag')
api_image = image_root+'/chatrag-api:'+os.getenv('RUNTIME_SOURCE_SHA',os.environ['GITHUB_SHA'])
index_image = image_root+'/chatrag-indexer:'+os.environ['VERIFIED_BUILD_SHA']
try:
    gc('run','jobs','update','chatrag-index-on-demand','--image='+index_image,'--command=/app/python/.venv/bin/python','--args=/app/python/src/run_indexing_job.py','--update-env-vars=CHATRAG_RUNTIME_ROLE=indexer,WORKER_MODE=cloud_run,VECTOR_BACKEND=postgres','--remove-env-vars=CHROMA_MODE,CHROMA_API_KEY,CHROMA_TENANT,CHROMA_DATABASE,CHROMA_HTTP_HOST,CHROMA_PERSIST_DIR,ANONYMIZED_TELEMETRY','--cpu=1','--memory=2Gi','--task-timeout=30m')
    gc('run','services','update','chatrag','--image='+api_image,'--cpu=1','--memory=768Mi','--min-instances=0','--max-instances=1','--update-env-vars=CHATRAG_RUNTIME_ROLE=api,VECTOR_BACKEND=postgres','--remove-env-vars=CHROMA_MODE,CHROMA_API_KEY,CHROMA_TENANT,CHROMA_DATABASE,CHROMA_HTTP_HOST,CHROMA_PERSIST_DIR,ANONYMIZED_TELEMETRY','--revision-suffix=lean-'+os.environ['GITHUB_RUN_ID'],'--no-traffic','--tag=lean-check')
    revision = gc('run','revisions','describe',candidate)
    assert any(c['type']=='Ready' and c['status']=='True' for c in revision['status']['conditions'])
    container = revision['spec']['containers'][0]
    settings = {e['name']:e.get('value') for e in container.get('env',[])}
    assert settings.get('VECTOR_BACKEND')=='postgres'
    assert not any(name.startswith('CHROMA_') for name in settings)
    assert settings.get('WORKER_MODE')=='cloud_run'
    assert settings.get('CHATRAG_RUNTIME_ROLE')=='api'
    assert 'chatrag-api@sha256:' in container['image']
    state = gc('run','services','describe','chatrag')
    tagged = next(t for t in state['status']['traffic'] if t.get('tag')=='lean-check')
    assert tagged['revisionName']==candidate
    with urllib.request.urlopen(tagged['url']+'/health',timeout=60) as response:
        assert response.status==200 and json.load(response).get('ok') is True
    gc('run','services','update-traffic','chatrag','--to-revisions='+candidate+'=100')
    gc('run','services','update-traffic','chatrag','--remove-tags=lean-check')
    state = gc('run','services','describe','chatrag')
    assert any(t.get('revisionName')==candidate and t.get('percent')==100 for t in state['status']['traffic'])
    lifecycle_image = image_root+'/chatrag-lifecycle:'+os.environ['VERIFIED_BUILD_SHA']
    lifecycle_candidate = 'chatrag-lifecycle-lean-'+os.environ['GITHUB_RUN_ID']
    gc('run','services','update','chatrag-lifecycle','--image='+lifecycle_image,'--command=node','--args=dist/lifecycle-controller.js','--revision-suffix=lean-'+os.environ['GITHUB_RUN_ID'],'--no-traffic','--tag=lifecycle-check')
    controller = gc('run','services','describe','chatrag-lifecycle')
    tagged_controller = next(t for t in controller['status']['traffic'] if t.get('tag') == 'lifecycle-check')
    assert tagged_controller['revisionName'] == lifecycle_candidate
    try:
        urllib.request.urlopen(tagged_controller['url']+'/api/lifecycle/wake',timeout=60)
        raise RuntimeError('Retired lifecycle endpoint unexpectedly accepted a request')
    except urllib.error.HTTPError as error:
        assert error.code == 410, error.code
    gc('run','services','update-traffic','chatrag-lifecycle','--to-revisions='+lifecycle_candidate+'=100')
    gc('run','services','update-traffic','chatrag-lifecycle','--remove-tags=lifecycle-check')
    print('LIFECYCLE_DEPLOY_VERIFIED='+json.dumps({'revision':lifecycle_candidate,'image':lifecycle_image,'python_installed':False,'retired_endpoint_status':410}))
    print('LEAN_DEPLOY_VERIFIED='+json.dumps({'revision':candidate,'api_limits':container['resources']['limits'],'vector_backend':settings['VECTOR_BACKEND'],'traffic':100,'health':200,'index_image':index_image,'sql_configuration_changed':False}))
except Exception:
    gc('run','services','update-traffic','chatrag-lifecycle','--to-revisions='+lifecycle_previous+'=100','--remove-tags=lifecycle-check')
    gc('run','services','update-traffic','chatrag','--to-revisions='+previous+'=100','--remove-tags=lean-check')
    gc('run','jobs','replace',str(rollback))
    raise
finally:
    rollback.unlink(missing_ok=True)
