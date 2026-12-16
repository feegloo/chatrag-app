"""Read-only inventory and usage audit. Never print credentials or application secrets."""
import datetime as dt
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request

PROJECT = os.environ['PROJECT_ID']
REGION = 'europe-west1'

def command(*args):
    p = subprocess.run(['gcloud', *args, '--project='+PROJECT, '--format=json'], text=True, capture_output=True)
    if p.returncode:
        return {'error': p.stderr[-1400:]}
    return json.loads(p.stdout or 'null')

def container(c):
    safe = {'WORKER_MODE','INDEXING_RUN_JOB','PDF_PAGE_WORKERS','PDF_IMAGE_WORKERS','PDF_OCR_PREFETCH_PAGES','PDF_OCR_WORKERS','CPU_MAIN_MAX','PDF_IMAGE_MIN_AREA','PDF_BATCH_SIZE','PDF_TEXT_BATCH_SIZE'}
    return {k:c.get(k) for k in ('name','image','resources','ports')} | {'settings': {e['name']:e.get('value') for e in c.get('env',[]) if e.get('name') in safe}}

def spec_summary(item, job=False):
    spec = item.get('spec',{})
    template = spec.get('template',{})
    task = template.get('spec',{})
    if job:
        task = task.get('template',{}).get('spec',{})
    return {'name':item.get('metadata',{}).get('name'), 'annotations':template.get('metadata',{}).get('annotations',{}),
            'serviceAnnotations':item.get('metadata',{}).get('annotations',{}),
            'containers':[container(c) for c in task.get('containers',[])],
            'timeout':task.get('timeoutSeconds'), 'concurrency':task.get('containerConcurrency'),
            'traffic':item.get('status',{}).get('traffic'), 'latestCreated':item.get('status',{}).get('latestCreatedRevisionName'), 'latestReady':item.get('status',{}).get('latestReadyRevisionName'), 'conditions':item.get('status',{}).get('conditions'), 'volumes':task.get('volumes'),
            'lastExecution':item.get('status',{}).get('latestCreatedExecution')}

report={'readAt':dt.datetime.now(dt.timezone.utc).isoformat()}
services = command('run','services','list','--region='+REGION)
report['services']=[spec_summary(s) for s in services] if isinstance(services,list) else services
jobs = command('run','jobs','list','--region='+REGION)
report['jobs']=[spec_summary(s, True) for s in jobs] if isinstance(jobs,list) else jobs
report['repositories']=command('artifacts','repositories','list','--location=all')
report['images']=command('artifacts','docker','images','list','us-docker.pkg.dev/'+PROJECT+'/gcr.io','--include-tags','--limit=1000')
report['sourceImages']=command('artifacts','docker','images','list','europe-west1-docker.pkg.dev/'+PROJECT+'/cloud-run-source-deploy','--include-tags','--limit=1000')
report['workerPool']=command('beta','run','worker-pools','describe','chatrag-worker','--region='+REGION)
if isinstance(report['workerPool'],dict) and 'error' not in report['workerPool']:
    report['workerPool']=spec_summary(report['workerPool'])
report['sql']=command('sql','instances','describe','chatrag-db-instance')
if isinstance(report['sql'],dict) and 'error' not in report['sql']:
    sql=report['sql']; report['sql']={'state':sql.get('state'),'settings':{k:sql.get('settings',{}).get(k) for k in ('activationPolicy','tier','dataDiskSizeGb')}}
report['revisions']=command('run','revisions','list','--service=chatrag','--region='+REGION)
if isinstance(report['revisions'],list):
    report['revisions']=[{'name':r.get('metadata',{}).get('name'),'createdAt':r.get('metadata',{}).get('creationTimestamp'),'containers':[container(c) for c in r.get('spec',{}).get('containers',[])], 'conditions':r.get('status',{}).get('conditions')} for r in report['revisions']]
key=subprocess.check_output(['gcloud','auth','print-access-token'],text=True).strip()
end=dt.datetime.now(dt.timezone.utc); start=end-dt.timedelta(days=7)
report['metrics']={}
for metric in ('container/cpu/utilizations','container/memory/utilizations','container/instance_count','container/billable_instance_time','request_count'):
    params={'filter':f'metric.type="run.googleapis.com/{metric}" AND resource.type="cloud_run_revision"',
            'interval.startTime':start.isoformat(),'interval.endTime':end.isoformat(),
            'aggregation.alignmentPeriod':'3600s','aggregation.perSeriesAligner':'ALIGN_PERCENTILE_99' if 'utilizations' in metric else ('ALIGN_MAX' if 'instance_count' in metric else 'ALIGN_SUM'), 'pageSize':'10000'}
    request=urllib.request.Request('https://monitoring.googleapis.com/v3/projects/'+PROJECT+'/timeSeries?'+urllib.parse.urlencode(params),headers={'Authorization':'Bearer '+key})
    try:
        with urllib.request.urlopen(request,timeout=60) as response: data=json.load(response)
        grouped={}
        for series in data.get('timeSeries',[]):
            name=series.get('resource',{}).get('labels',{}).get('service_name','?')
            points=series.get('points',[])
            group=grouped.setdefault(name, {'series':0,'max':0,'sum':0,'pointCount':0,'recent':[]})
            group['series']+=1
            for point in points:
                value=point.get('value',{}); number=float(value.get('doubleValue',value.get('int64Value',0)))
                group['max']=max(group['max'],number);group['sum']+=number;group['pointCount']+=1
            if points: group['recent'].append({'revision':series.get('resource',{}).get('labels',{}).get('revision_name'), 'points':points[:3]})
        
        for group in grouped.values():
            group['recent']=sorted(group['recent'],key=lambda item:item['points'][0]['interval']['endTime'],reverse=True)[:5]
        report['metrics'][metric]={'services':grouped,'hasMore':bool(data.get('nextPageToken'))}
    except urllib.error.HTTPError as error:
        report['metrics'][metric]={'error':error.code,'detail':error.read().decode()[:1200]}
print(json.dumps(report,indent=2))
