"""Community client. No access to the agent, the stats ID or the game library."""
from __future__ import annotations
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import threading
import urllib.parse

# The shared room and the publication of the source are independent.
SERVER = "https://nexus-community-v1.nexus-ai-stats.workers.dev"
PUBLISHED = True
SOURCE = 'https://github.com/Haitianleo/nexus-beta/tree/v0.60.0-beta/source/0.60.0'
LOCAL = 'http://127.0.0.1:8765'

class Community:
    def __init__(self,data_dir, *,server=SERVER,published=PUBLISHED,transport=None):
        if server!=LOCAL and not re.fullmatch(r'https://[a-zA-Z0-9.-]+',server):
            raise ValueError('Community server must use HTTPS')
        self.url=server
        self.published=published and server!=LOCAL
        self.file=Path(data_dir)/'community-v1.json'
        self.lock=threading.RLock()
        self.request=transport or self._request
        self.joined=False

    def _load(self):
        if not self.file.exists():
            return {}
        obj=json.loads(self.file.read_text(encoding='utf-8'))
        if not isinstance(obj,dict):
            raise ValueError
        return obj.get(self.url,{})

    def _save(self,data):
        self.file.parent.mkdir(exist_ok=True,parents=True)
        full=json.loads(self.file.read_text(encoding='utf-8')) if self.file.exists() else {}
        full[self.url]=data
        tmp=self.file.with_suffix('.tmp')
        with tmp.open('w',encoding='utf-8') as file:
            json.dump(full,file)
        os.replace(tmp,self.file)

    def _request(self,method,path,token,payload=None):
        url=urllib.parse.urlsplit(self.url)
        conn=(http.client.HTTPSConnection if url.scheme=='https' else http.client.HTTPConnection)(
            url.hostname, url.port, timeout=5)
        try:
            headers={'Content-Type':'application/json'}
            if token:
                headers['Authorization']='Bearer '+token
            conn.request(method,'/v1/'+path,body=json.dumps(payload).encode() if payload is not None else None,headers=headers)
            res=conn.getresponse()
            if res.status!=200:
                return {'error':str(res.status)}
            data=res.read(300001)
            if len(data)>300000:
                raise ValueError
            value=json.loads(data)
            if not isinstance(value,dict):
                raise ValueError
            return value
        finally:
            conn.close()

    def call(self,action,args=None):
        try:
            with self.lock:
                if not isinstance(args or {},dict):
                    raise ValueError
                return self._do(action,args or {})
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
            return {'error':'invalid'}
        except (OSError,http.client.HTTPException):
            if action=='join':
                self.joined=False
            return {'error':'offline'}

    def _do(self,action,p):
        user=self._load()
        if action=='status':
            return {'alias':user.get('alias',''),'poll':user.get('poll',''), 'joined':self.joined,
                    'published':self.published,'local':self.url==LOCAL,'server':self.url,
                    'blocked':len(user.get('blocked',[]))}
        if action=='leave':
            self.joined=False
            return {'ok':True}
        if action=='skip':
            user.setdefault('poll','skip')
            self._save(user)
            return {'ok':True}
        if action=='vote':
            if user.get('poll') in ('yes','no'):
                return {'ok':True,'answer':user['poll']}
            answer=p['answer']
            if answer not in ('yes','no'):
                raise ValueError
            key=user.setdefault('poll_key',secrets.token_hex(32))
            self._save(user)
            result=self.request('POST','vote',key,{'answer':answer})
            if result.get('ok') and result.get('answer') in ('yes','no'):
                user['poll']=result['answer']
                self._save(user)
                return {'ok':True,'answer':user['poll']}
            return {'error':result.get('error','invalid')}
        if action=='results':
            data=self.request('GET','results',None)
            if 'error' in data:
                return data
            return {k:max(0,int(data[k])) for k in ['yes','no']}
        if action=='join':
            alias=p['alias'].strip()
            if not re.fullmatch(r'[\w\-]{2,22}',alias) or re.search('admin|moderator|moderador|nexus|support|soporte',alias,re.I):
                raise ValueError
            user['alias']=alias
            user.setdefault('chat_key',secrets.token_hex(32))
            self._save(user)
            self.joined=True
            result=self._do("room",{})
            if "error" in result:
                self.joined=False
            return result
        if not self.joined:
            return {'error':'join'}
        key=user['chat_key']
        if action=='room':
            result=self.request('GET','room',key)
            if 'error' in result:
                return result
            blocked=user.get('blocked',[])
            items=[]
            for m in result['messages'][-60:]:
                if m['tag'] not in blocked and re.fullmatch(r'[a-f0-9]{12}',m['tag']):
                    items.append({'id':int(m['id']),'tag':m['tag'],'mine':m['mine'] is True,
                                  'alias':str(m['alias'])[:22],'text':str(m['text'])[:360],'time':int(m['time'])})
            return {'messages':items}
        if action=='send':
            text=p['text'].strip()
            if not 0<len(text)<=360 or not re.fullmatch('[0-9a-f]{32}',p['nonce']):
                raise ValueError
            return self.request('POST','room',key,{'alias':user['alias'],'text':text,'nonce':p['nonce']})
        if action in ('delete','report'):
            mid=int(p['id'])
            if not 0<mid<2**63:
                raise ValueError
            if action=='report':
                return self.request('POST','report/'+str(mid),key,{})
            return self.request('DELETE','room/'+str(mid),key)
        if action in ('block','unblock'):
            if action=='block':
                if not re.fullmatch('[0-9a-f]{12}',p['tag']):
                    raise ValueError
                user['blocked']=sorted(set(user.get('blocked',[]))|{p['tag']})
            else:
                user['blocked']=[]
            self._save(user)
            return {'ok':True}
        raise ValueError

