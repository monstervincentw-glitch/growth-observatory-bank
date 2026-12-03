"""Deployment-local public input cache shared with Node; no credentials or ledger."""
import hashlib,json,os,tempfile,time
from pathlib import Path
from urllib.parse import urlparse

def path(key):
    root=Path(tempfile.gettempdir())/'growth-source-cache';root.mkdir(mode=0o700,exist_ok=True)
    return root/(hashlib.sha256(key.encode()).hexdigest()+'.json')
def key(url):return os.environ.get('PUBLIC_INPUT_CACHE_SCOPE','disabled')+'\n'+url

def read(url):
    if not os.environ.get('PUBLIC_INPUT_CACHE_SCOPE'):return None
    try:
        item=json.loads(path(key(url)).read_text())
        if item['expires']>time.time():return json.loads(item['body'])
    except (OSError,ValueError,KeyError):pass
    return None

def save(url,data):
    if not os.environ.get('PUBLIC_INPUT_CACHE_SCOPE'):return
    body=json.dumps(data,separators=(',',':'))
    if len(body)>20_000_000:return
    write(path(key(url)),{'expires':time.time()+3600,'status':200,'body':body,'headers':{'content-type':'application/json'}})

def write(target,item):
    try:_write(target,item)
    except OSError:pass

def _write(target,item):
    temp=target.with_suffix('.'+str(os.getpid())+'.tmp');temp.write_text(json.dumps(item));temp.chmod(0o600);temp.replace(target)
def cooldown(url):
    try:return float(json.loads(path('cooldown\n'+urlparse(url).hostname).read_text())['until'])
    except (OSError,ValueError,KeyError):return 0

def block(url,until):write(path('cooldown\n'+urlparse(url).hostname),{'until':max(until,cooldown(url))})

def cleanup():
    root=Path(tempfile.gettempdir())/'growth-source-cache'
    if not root.exists():return
    for item in root.glob('*.json'):
        try:
            value=json.loads(item.read_text())
            if max(value.get('expires',0),value.get('until',0))<time.time():item.unlink(missing_ok=True)
        except (OSError,ValueError,TypeError):pass
