# Copyright (c) 2026 TileXR Project.
# Explicit existing proxy and direct routes; never retain urllib's stale global proxy opener.
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from range_download import RangeError, connection_details

class DownloadRoutes:
    def __init__(self, *, factories=None):
        self.lock=threading.Lock()
        self.selected='configured_proxy'
        self.switches=0
        self.failures={}
        self.successes={}
        self.proxy_metadata={}
        if factories is None:
            proxies={key:value for key,value in urllib.request.getproxies().items() if key in ('http','https')}
            for key,value in proxies.items():
                parsed=urllib.parse.urlparse(value)
                self.proxy_metadata[key]={'scheme':parsed.scheme,'host':parsed.hostname,
                                          'port':parsed.port,'userinfo_present':parsed.username is not None}
            def factory(mapping):
                return lambda:urllib.request.build_opener(urllib.request.ProxyHandler(mapping),
                    urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
            factories={'configured_proxy':factory(proxies),'direct':factory({})}
        self.factories=factories
        assert set(factories)=={'configured_proxy','direct'}

    def snapshot(self):
        with self.lock:
            return {'selected':self.selected,'switches':self.switches,
                    'failures':dict(self.failures),'successes':dict(self.successes),
                    'proxy_metadata':self.proxy_metadata,'tls_verification':False,
                    'proxy_scope':'download requests only'}

    def open(self,request,*,timeout):
        with self.lock:first=self.selected
        order=[first]+[name for name in self.factories if name!=first]
        errors=[]
        for name in order:
            try:
                # A fresh opener per request observes this process's configured route explicitly.
                response=self.factories[name]().open(request,timeout=timeout)
                with self.lock:
                    self.successes[name]=self.successes.get(name,0)+1
                    if self.selected!=name:self.switches+=1
                    self.selected=name
                return response
            except Exception as error:
                if isinstance(error,urllib.error.HTTPError) and error.code not in (407,408,429,500,502,503,504):
                    raise
                if not isinstance(error,(urllib.error.URLError,TimeoutError,ConnectionError,OSError)):
                    raise
                detail={'route':name,'error_class':type(error).__name__,
                        'http_status':getattr(error,'code',None),**connection_details(error)}
                errors.append(detail)
                with self.lock:self.failures[name]=self.failures.get(name,0)+1
        raise RangeError('all_download_routes_unavailable',details={'routes':errors})
