"""Run a private inventory in SQL's existing network and return an encrypted report."""
import base64
import gzip
import json
import os
import subprocess
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

project=os.environ['PROJECT_ID']
def gc(*args):
    p=subprocess.run(['gcloud',*args,'--project='+project,'--region=europe-west1','--format=json','--quiet'],capture_output=True,text=True)
    if p.returncode: raise RuntimeError(p.stderr[-1000:])
    return json.loads(p.stdout or 'null')
job=gc('run','jobs','describe','chatrag-index-on-demand')
name='chatrag-vector-report-'+os.environ['GITHUB_RUN_ID']
job={'apiVersion':'run.googleapis.com/v1','kind':'Job','metadata':{'name':name},'spec':job['spec']}
task=job['spec']['template']['spec']['template']['spec']
task.update(maxRetries=0,timeoutSeconds='180')
container=task['containers'][0]
container['resources']={'limits':{'cpu':'1','memory':'768Mi'}}
code=base64.b64encode(Path('.github/scripts/vector-retirement-report.py').read_bytes()).decode()
container['command']=['/app/python/.venv/bin/python']
container['args']=['-c','import base64;exec(base64.b64decode('+repr(code)+'))']
object_name='verification-results/vector-report-'+os.environ['GITHUB_RUN_ID']+'.json'
container['env']=[e for e in container.get('env',[]) if e['name'] not in {'INDEX_JOB_MANIFEST','VECTOR_REPORT_PHASE','VECTOR_REPORT_OBJECT'}]+[
 {'name':'VECTOR_REPORT_PHASE','value':os.environ.get('VECTOR_REPORT_PHASE','before')},
 {'name':'VECTOR_REPORT_OBJECT','value':object_name}]
path=Path(os.environ['RUNNER_TEMP'])/'vector-report-job.json'
path.write_text(json.dumps(job))
try:
    gc('run','jobs','replace',str(path))
    gc('run','jobs','execute',name,'--wait')
    bucket=next(e['value'] for e in container['env'] if e['name']=='GCS_BUCKET')
    p=subprocess.run(['gcloud','storage','cat','gs://'+bucket+'/'+object_name],capture_output=True,check=True)
    data=json.loads(p.stdout)
    key=AESGCM.generate_key(bit_length=256)
    nonce=os.urandom(12)
    ciphertext=AESGCM(key).encrypt(nonce,gzip.compress(p.stdout),b'chatrag-vector-report-v1')
    public=serialization.load_pem_public_key(Path('.github/scripts/vector-report-public.pem').read_bytes())
    wrapped=public.encrypt(key,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
    envelope={'key':base64.b64encode(wrapped).decode(),'nonce':base64.b64encode(nonce).decode(),'data':base64.b64encode(ciphertext).decode()}
    print('VECTOR_REPORT_SUMMARY='+json.dumps({k:data[k] for k in ('read_at_utc','phase','vectors','collection_count','migrated_from_chroma','baseline_comparison')}))
    print('ENCRYPTED_VECTOR_REPORT='+json.dumps(envelope))
    subprocess.run(['gcloud','storage','rm','gs://'+bucket+'/'+object_name,'--quiet'],capture_output=True,check=True)
finally:
    gc('run','jobs','delete',name)
    path.unlink(missing_ok=True)
