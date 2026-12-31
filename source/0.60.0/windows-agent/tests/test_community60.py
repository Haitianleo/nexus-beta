"""No internet, installed games or personal data required."""
from pathlib import Path
import json
import sys
import secrets
from concurrent.futures import ThreadPoolExecutor
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from community.server import DAY, connect, create_app
from community.manage import moderate
from nexus_desktop.community import Community

def test_room(tmp_path):
    db=tmp_path/'room.db'
    with TestClient(create_app(db)) as api:
        calls=[]
        def request(method,path,key,payload=None):
            calls.append((method,path,key))
            headers={'Authorization':'Bearer '+key} if key else {}
            r=api.request(method,'/v1/'+path,json=payload,headers=headers)
            return r.json() if r.status_code==200 else {'error':str(r.status_code)}
        a,b=[Community(tmp_path/u,transport=request) for u in ('a','b')]
        assert 'error' in a.call('room')
        assert a.call('status')['published']
        assert a.call('skip')['ok'] and a.call('status')['poll']=='skip'
        assert not calls
        assert a.call('join',{'alias':'NEXUS_admin'})=={'error':'invalid'}
        assert a.call('join',{'alias':'Luna'})=={'messages':[]}
        assert not b.call('join',{'alias':'Atlas'})['messages']
        data={'nonce':secrets.token_hex(16),'text':'¿Probaste <b>Sombras</b>? 🎮'}
        mid=a.call('send',data)['id']
        assert a.call('send',data)['id']==mid
        assert a.call('send',dict(data,nonce=secrets.token_hex(16)))['error']=='429'
        assert a.call('room')['messages'][0]['mine']
        m=b.call('room')['messages'][0]
        assert not m['mine'] and m['text']==data['text'] and m['alias']=='Luna'
        assert b.call('delete',{'id':mid})['error']=='404'
        assert b.call('block',{'tag':m['tag']})['ok'] and not b.call('room')['messages']
        assert b.call('unblock')['ok'] and b.call('room')['messages']
        assert b.call('report',{'id':mid})['ok']
        assert b.call('report',{'id':mid})['ok']
        assert moderate(db,'reports')[0]['flags']==1
        assert a.call('delete',{'id':mid})['ok']
        assert not b.call('room')['messages'] and not moderate(db,'reports')
        assert a.call('leave')['ok'] and a.call('room')['error']=='join'
        assert a.call('vote',{'answer':'yes'})['answer']=='yes'
        assert a.call('vote',{'answer':'no'})['answer']=='yes'
        assert b.call('vote',{'answer':'no'})['answer']=='no'
        assert b.call('results')=={'yes':1,'no':1}
        assert len({c[2] for c in calls if c[2]})==4
        assert Community(tmp_path/'a').call('status')['poll']=='yes'
        assert not Community(tmp_path/'a').call('status')['joined']
        assert all(k.encode() not in db.read_bytes() for _,_,k in calls if k)
        assert not (tmp_path/'a/desktop-prefs.json').exists()

def test_retention_and_ban(tmp_path):
    import time
    now=[int(time.time())]
    db=tmp_path/'db'
    with TestClient(create_app(db,clock=lambda:now[0])) as api:
        h={'Authorization':'Bearer '+secrets.token_hex(32)}
        def send():
            return api.post('/v1/room',headers=h,json={'alias':'Demo','text':'test','nonce':secrets.token_hex(16)})
        mid=send().json()['id']
        moderate(db,'ban',mid)
        assert send().status_code==403
        now[0]+=8*DAY
        assert send().status_code==200
        assert api.post('/v1/vote',json={'answer':'yes'},headers=h).status_code==200
        now[0]+=8*DAY
        assert not api.get('/v1/room',headers=h).json()['messages']
        now[0]+=91*DAY
        assert api.get('/v1/results').json()=={'yes':0,'no':0}

def test_rejects_extra_data_and_limits(tmp_path):
    with TestClient(create_app(tmp_path/'db')) as api:
        assert api.get('/v1/room').status_code==401
        assert api.get('/v1/results',headers={'Origin':'null'}).status_code==403
        h={'Authorization':'Bearer '+secrets.token_hex(32)}
        assert api.post('/v1/vote',json={'answer':'yes','extra':'example'},headers=h).status_code==422
        assert api.post('/v1/vote',json={'answer':'skip'},headers=h).status_code==422
        assert api.post('/v1/room',json={'text':'a'*5000},headers=h).status_code==413
        for data in [{'alias':'administrator'}, {'text':'\u202etext'}, {'text':'x'*361}]:
            body={'alias':'Sky','text':'ok','nonce':secrets.token_hex(16),**data}
            assert api.post('/v1/room',json=body,headers=h).status_code==422
        for _ in range(26):
            reply=api.post('/v1/vote',json={'answer':'yes'},headers=h)
        assert reply.status_code==429
        assert api.get('/v1/results').json()=={'yes':1,'no':0}

def test_access_and_release_flags(tmp_path):
    with pytest.raises(ValueError):
        Community(tmp_path,server='http://example.org')
    def unavailable(*a):
        raise OSError()
    c=Community(tmp_path,server='http://127.0.0.1:8765',published=True,transport=unavailable)
    assert c.call('vote',{'answer':'no'})['error']=='offline'
    assert not c.call('status')['published'] and not c.call('status')['poll']
    assert c.call('join',{'alias':'Test'})['error']=='offline'
    assert not c.call('status')['joined']
    assert Community(tmp_path,server='https://example.org',published=True).call('status')['published']
    assert c.call('results')['error']=='offline'
    assert not c.call('status').get('chat_key')

