"""Persisted, bounded source calls. No UI request can invoke this collector."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import time

class Deferred(RuntimeError):
    pass

class RequestGuard:
    def __init__(self, state, clock=time.time):
        self.state=state;self.clock=clock
        self.entries=state.setdefault('requests',{})
        self.metrics=state.setdefault('metrics',{})
        for key in ('networkRequests','cacheHits','deferred','rateLimited','failures'):
            self.metrics.setdefault(key,0)
    def call(self,key,fetch):
        item=self.entries.setdefault(key,{'attempts':0,'nextRetry':0})
        if item.get('complete'):
            self.metrics['cacheHits']+=1
            return item['value']
        if item['attempts']>=3 or self.clock()<item['nextRetry']:
            self.metrics['deferred']+=1
            raise Deferred('Source call deferred')
        item['attempts']+=1;self.metrics['networkRequests']+=1
        # Claim before I/O. The enclosing stage persists this state before calls.
        item['nextRetry']=self.clock()+(900 if item['attempts']==1 else 2700)
        try:
            value=fetch()
        except Exception as error:
            self.metrics['failures']+=1
            response=getattr(error,'response',None)
            if getattr(response,'status_code',None)==429:
                self.metrics['rateLimited']+=1
                raw=response.headers.get('Retry-After','')
                try:delay=float(raw)
                except ValueError:
                    try:delay=parsedate_to_datetime(raw).timestamp()-self.clock()
                    except (ValueError,TypeError):delay=2700
                item['nextRetry']=max(item['nextRetry'],self.clock()+max(0,delay))
                # Honor provider-wide cooldown, not merely the failed ticker.
                self.state['providerRetryAt']=max(self.state.get('providerRetryAt',0),item['nextRetry'])
            item['error']=type(error).__name__
            raise
        item.update(value=value,complete=True,nextRetry=0)
        item.pop('error',None)
        return value
    def network(self,session,url,**kwargs):
        if self.clock()<self.state.get('providerRetryAt',0):
            raise Deferred('Provider cooldown')
        response=session.get(url,timeout=25,headers={'User-Agent':'GrowthObservatory/1.0 owner portfolio research'},**kwargs)
        response.raise_for_status()
        data=response.json()
        if isinstance(data,dict) and str(data.get('status')) in ('402','429'):
            import requests
            response.status_code=429
            raise requests.HTTPError('Provider quota',response=response)
        return data
