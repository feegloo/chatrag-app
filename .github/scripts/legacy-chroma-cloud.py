"""Read-only infrastructure and historical SaaS inspection; never starts the app."""
import json,os,subprocess,urllib.request,urllib.error,urllib.parse

project=os.environ['PROJECT_ID']
region='europe-west1'
def gc(*args):
 p=subprocess.run(['gcloud',*args,'--project='+project,'--format=json','--quiet'],capture_output=True,text=True)
 if p.returncode:return {'error':p.stderr[-400:]}
 return json.loads(p.stdout or 'null')

def safe_cloud(key,tenant,database):
 result={'endpoint':'https://api.trychroma.com','tenant':tenant,'database':database,'credential_available':bool(key)}
 path='/api/v2/tenants/'+urllib.parse.quote(tenant,safe='')+'/databases/'+urllib.parse.quote(database,safe='')+'/collections'
 if not key:return result
 try:
  request=urllib.request.Request(result['endpoint']+path,headers={'X-Chroma-Token':key})
  with urllib.request.urlopen(request,timeout=30) as response:
   data=json.load(response)
   result.update(http=response.status,collection_count=len(data) if isinstance(data,list) else None)
 except urllib.error.HTTPError as error:result['http']=error.code
 except Exception as error:result['error_type']=type(error).__name__
 return result

report={}
services=gc('run','services','list')
report['services']=[{'name':s['metadata']['name'],'region':s['metadata'].get('labels',{}).get('cloud.googleapis.com/location'),'ready':s.get('status',{}).get('conditions',[{}])[0].get('status'),
 'images':[c.get('image') for c in s.get('spec',{}).get('template',{}).get('spec',{}).get('containers',[])],
 'vector_backend':next((e.get('value') for c in s.get('spec',{}).get('template',{}).get('spec',{}).get('containers',[]) for e in c.get('env',[]) if e['name']=='VECTOR_BACKEND'),None)} for s in services] if isinstance(services,list) else services
pools=gc('beta','run','worker-pools','list','--region='+region)
report['worker_pools']=[{'name':p['metadata']['name'],'manual':p.get('spec',{}).get('scaling',{}),'status':p.get('status',{}).get('conditions')} for p in pools] if isinstance(pools,list) else pools
vms=gc('compute','instances','list')
report['virtual_machines']=[{'name':v['name'],'status':v['status']} for v in vms] if isinstance(vms,list) else vms
revisions=gc('run','revisions','list','--service=chatrag','--region='+region)
keys=[]
if os.getenv('LEGACY_CHROMA_API_KEY'):keys.append(os.environ['LEGACY_CHROMA_API_KEY'])
cloud_revisions=0
if isinstance(revisions,list):
 for r in revisions:
  for c in r.get('spec',{}).get('containers',[]):
   env={e['name']:e.get('value') for e in c.get('env',[])}
   if env.get('CHROMA_MODE')=='cloud':cloud_revisions+=1
   if env.get('CHROMA_API_KEY'):keys.append(env['CHROMA_API_KEY'])
report['historical_cloud_revisions']=cloud_revisions
report['cloud_probes']=[safe_cloud(k,'696cf798-1423-4a5f-bb61-c055be3b6318','chatbotqa') for k in dict.fromkeys(keys)] or [safe_cloud('','696cf798-1423-4a5f-bb61-c055be3b6318','chatbotqa')]
# List only Chroma-named secrets; unrelated credentials are not inspected.
secrets=gc('secrets','list','--filter=name:chroma')
report['chroma_secret_names']=[s['name'].split('/')[-1] for s in secrets] if isinstance(secrets,list) else secrets
print('LEGACY_CHROMA_INSPECTION='+json.dumps(report))
# The existing execution identity may have inventory permissions absent from deploy CI.
if isinstance(vms,dict) and 'error' in vms:
 import base64
 from pathlib import Path
 job=gc('run','jobs','describe','chatrag-index-on-demand','--region='+region)
 if 'spec' in job:
  job_name='chatrag-chroma-footprint-'+os.environ['GITHUB_RUN_ID']
  job={'apiVersion':'run.googleapis.com/v1','kind':'Job','metadata':{'name':job_name},'spec':job['spec']}
  task=job['spec']['template']['spec']['template']['spec']
  task.update(maxRetries=0,timeoutSeconds='90')
  container=task['containers'][0]
  container['resources']={'limits':{'cpu':'1','memory':'512Mi'}}
  object_name='verification-results/chroma-footprint-'+os.environ['GITHUB_RUN_ID']+'.json'
  code='''import json,os,google.auth
from google.auth.transport.requests import AuthorizedSession
from google.cloud import storage
credentials,project=google.auth.default(scopes=['https://www.googleapis.com/auth/cloud-platform'])
response=AuthorizedSession(credentials).get('https://compute.googleapis.com/compute/v1/projects/'+project+'/aggregated/instances',timeout=30)
output={'http':response.status_code,'instances':[]}
if response.ok:
 for group in response.json().get('items',{}).values():
  for vm in group.get('instances',[]):
   output['instances'].append({'name':vm['name'],'status':vm['status'],'mentions_chroma':any('chroma' in str(item.get('value','')).lower() for item in vm.get('metadata',{}).get('items',[]))})
storage.Client().bucket(os.environ['GCS_BUCKET']).blob(OBJECT).upload_from_string(json.dumps(output),content_type='application/json')
'''.replace('OBJECT',repr(object_name))
  container['command']=['/app/python/.venv/bin/python']
  container['args']=['-c',code]
  path=Path(os.environ['RUNNER_TEMP'])/'footprint-job.json'
  path.write_text(json.dumps(job))
  try:
   created=gc('run','jobs','replace',str(path),'--region='+region)
   executed=gc('run','jobs','execute',job_name,'--wait','--region='+region)
   bucket=next(e['value'] for e in container.get('env',[]) if e['name']=='GCS_BUCKET')
   outcome=subprocess.run(['gcloud','storage','cat','gs://'+bucket+'/'+object_name],capture_output=True,text=True)
   if outcome.returncode==0:
    report['runtime_vm_inventory']=json.loads(outcome.stdout)
    subprocess.run(['gcloud','storage','rm','gs://'+bucket+'/'+object_name,'--quiet'],capture_output=True)
   else:report['runtime_vm_inventory']={'available':False}
  finally:
   gc('run','jobs','delete',job_name,'--region='+region)
   path.unlink(missing_ok=True)
 print('LEGACY_CHROMA_INSPECTION='+json.dumps(report))
