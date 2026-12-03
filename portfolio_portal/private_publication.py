"""One owner-only persisted input/publication, read by both private views."""
import base64,gzip,hashlib,json,os,tempfile,threading
from contextlib import contextmanager
from pathlib import Path

TAB='private_update_state'
HEADER=['version','part','parts','sha256','payload']
LIMIT=8_000_000

def encode(value):
    raw=json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    if len(raw)>LIMIT:raise ValueError('Private publication too large')
    digest=hashlib.sha256(raw).hexdigest();data=base64.b64encode(gzip.compress(raw,mtime=0)).decode()
    chunks=[data[i:i+18000] for i in range(0,len(data),18000)]
    return [HEADER]+[[digest[:16],i,len(chunks),digest,chunk] for i,chunk in enumerate(chunks,1)]

def decode(rows):
    rows=[r for r in rows if r and r[0]]
    if not rows or rows[0]!=HEADER or len(rows)<2:raise ValueError('Private publication unavailable')
    records=rows[1:];version,_,count,digest,_=records[0]
    if len(records)!=int(count):raise ValueError('Incomplete private publication')
    for n,r in enumerate(records,1):
        if len(r)!=5 or r[0]!=version or int(r[1])!=n or int(r[2])!=len(records) or r[3]!=digest:raise ValueError('Mixed private publication')
    raw=gzip.decompress(base64.b64decode(''.join(r[4]for r in records),validate=True))
    if len(raw)>LIMIT or hashlib.sha256(raw).hexdigest()!=digest:raise ValueError('Private publication checksum mismatch')
    value=json.loads(raw)
    if value.get('schema')!=1:raise ValueError('Private publication schema mismatch')
    return value

def read(book):
    return decode(book.values_get(f"'{TAB}'!A1:E500").get('values',[]))

def write(book,value,ensure=False):
    rows=encode(value)
    if ensure:
        from gspread.exceptions import WorksheetNotFound
        try:book.worksheet(TAB)
        except WorksheetNotFound:book.add_worksheet(TAB,rows=500,cols=5)
    if len(rows)>500:raise ValueError('Private publication row limit')
    # A bounded rectangular replacement also clears old excess parts atomically.
    book.values_update(f"'{TAB}'!A1:E500",params={'valueInputOption':'RAW'},body={'values':rows+[['']*5]*(500-len(rows))})

@contextmanager
def collector_lock(path=None):
    import fcntl
    path=path or os.path.join(tempfile.gettempdir(),'portfolio-collector.lock')
    with open(path,'a+') as handle:
        try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            yield False;return
        try:yield True
        finally:fcntl.flock(handle,fcntl.LOCK_UN)

# Shared by the Streamlit and showcase threads. Failed reads retain the last good
# publication but never bypass a provider cooldown or invoke market collection.
_LOCK=threading.RLock();_CACHE={}
def cached_read(book,force=False,clock=None):
    import time
    clock=clock or time.monotonic;key=book.id
    with _LOCK:
        old=_CACHE.get(key)
        if old and clock()-old[0]<60:return old[1]
        try:value=read(book)
        except Exception:
            if old:
                fallback={**old[1],'readWarning':'來源讀取失敗，顯示上次已保存結果'}
                _CACHE[key]=(clock(),fallback)
                return fallback
            raise
        _CACHE[key]=(clock(),value)
        return value
