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
        for key in ('networkRequests','fetchAttempts','cacheHits','deferred','rateLimited','failures'):
            self.metrics.setdefault(key,0)
    def call(self,key,fetch):
        item=self.entries.setdefault(key,{'attempts':0,'nextRetry':0})
        if item.get('complete'):
            self.metrics['cacheHits']+=1
            return item['value']
        if item['attempts']>=3 or self.clock()<item['nextRetry']:
            self.metrics['deferred']+=1
            raise Deferred('Source call deferred')
        item['attempts']+=1;self.metrics['fetchAttempts']+=1
        # The enclosing stage lease is already persisted; result keys flush at phase checkpoints.
        item['nextRetry']=self.clock()+(900 if item['attempts']==1 else 2700)
        try:
            value=fetch()
        except Exception as error:
            self.metrics['failures']+=1
            response=getattr(error,'response',None)
            if getattr(response,'status_code',None) in (402,429):
                self.metrics['rateLimited']+=1
                raw=response.headers.get('Retry-After','')
                try:delay=float(raw)
                except ValueError:
                    try:delay=parsedate_to_datetime(raw).timestamp()-self.clock()
                    except (ValueError,TypeError):delay=2700
                item['nextRetry']=max(item['nextRetry'],self.clock()+max(0,delay),getattr(error,'retry_at',0))
                # Honor provider-wide cooldown, not merely the failed ticker.
                self.state['providerRetryAt']=max(self.state.get('providerRetryAt',0),item['nextRetry'])
            item['error']=type(error).__name__
            raise
        item.update(value=value,complete=True,nextRetry=0)
        item.pop('error',None)
        return value
    def network(self,session,url,**kwargs):
        from urllib.parse import urlparse
        import source_cache
        cached=source_cache.read(url)
        if cached is not None:
            self.metrics['cacheHits']+=1
            return cached
        host=urlparse(url).hostname
        until=max(source_cache.cooldown(url),self.state.get('providerCooldowns',{}).get(host,0))
        if self.clock()<until:
            raise Deferred('Provider cooldown')
        self.metrics['networkRequests']+=1
        response=session.get(url,timeout=25,headers={'User-Agent':'GrowthObservatory/1.0 owner portfolio research'},**kwargs)
        if response.status_code in (402,403,429):
            raw=response.headers.get('Retry-After','')
            try:delay=float(raw)
            except (ValueError,TypeError):
                try:delay=parsedate_to_datetime(raw).timestamp()-self.clock()
                except (ValueError,TypeError):delay=2700
            until=self.clock()+max(21600 if response.status_code==403 else 3600 if response.status_code==402 else 900,delay)
            self.state.setdefault('providerCooldowns',{})[host]=until
            source_cache.block(url,until)
        try:response.raise_for_status()
        except Exception as error:
            if response.status_code in (402,403,429):error.retry_at=until
            raise
        data=response.json()
        if isinstance(data,dict) and str(data.get('status')) in ('402','429'):
            import requests
            response.status_code=429
            raw=response.headers.get('Retry-After','')
            try:delay=float(raw)
            except (ValueError,TypeError):
                try:delay=parsedate_to_datetime(raw).timestamp()-self.clock()
                except (ValueError,TypeError):delay=0
            until=self.clock()+max(3600,delay)
            self.state.setdefault('providerCooldowns',{})[host]=until
            source_cache.block(url,until)
            error=requests.HTTPError('Provider quota',response=response)
            error.retry_at=until
            raise error
        source_cache.save(url,data)
        return data
