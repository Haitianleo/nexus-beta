from nexus_desktop import bridge
from nexus_agent.core.config import Settings
from nexus_desktop.bridge import AgentBridge, PAYPAL_URL, SUPPORT_URL

def test_offline_preview_prefs(tmp_path,monkeypatch):
    monkeypatch.setattr(bridge.time,'time',lambda:1_900_000_000)
    client=AgentBridge(Settings(data_dir=tmp_path))
    client._community.published=False
    client._community.request=lambda *a: (_ for _ in ()).throw(AssertionError("unexpected request"))
    assert client.announcement_status()==dict(news=True,donation=False,variant='A',preview=True,paypal=True)
    assert client.announcement_seen("news")
    assert client.announcement_reply('news','yes')==dict(ok=True)
    assert not client.announcement_reply('news','bad')['ok']
    assert not client.announcement_status()['news']
    assert not client._community.file.exists()
    monkeypatch.setattr(bridge.time,'time',lambda:1_900_000_000+29*86400)
    assert not client.announcement_status()['donation']
    monkeypatch.setattr(bridge.time,'time',lambda:1_900_000_000+30*86400)
    assert client.announcement_status()['donation']
    client.announcement_seen('donation')
    assert not client.announcement_status()['donation']
    assert client.announcement_reply('donation','never')['ok']
    monkeypatch.setattr(bridge.time,'time',lambda:1_900_000_000+365*86400)
    assert not AgentBridge(Settings(data_dir=tmp_path)).announcement_status()['donation']

def test_support_destinations(tmp_path,monkeypatch):
    import webbrowser
    urls=[]
    monkeypatch.setattr(webbrowser,'open',lambda url:urls.append(url) or True)
    client=AgentBridge(Settings(data_dir=tmp_path))
    assert not client.donate('https://example.org/')
    assert not client.open_link(PAYPAL_URL+'&extra=1')
    assert not client.open_link('https://www.paypal.com/donate/?hosted_button_id=0000')
    assert client.donate('paypal') and client.donate('kofi')
    assert urls==[PAYPAL_URL,SUPPORT_URL]
    assert len(client.community_profiles())==185


def test_public_release_poll(tmp_path,monkeypatch):
    client=AgentBridge(Settings(data_dir=tmp_path))
    calls=[]
    def exchange(method,path,key,payload):
        calls.append((method,path,payload))
        return {"answer":payload["answer"],"ok":True}
    client._community.request=exchange
    assert client.announcement_status()["preview"] is False
    assert client.announcement_reply("news","skip")["ok"] and not calls
    assert not client.announcement_status()["news"]
    assert client.announcement_reply("news","yes")["ok"]
    assert client.announcement_reply("news","yes")["ok"]
    assert calls==[("POST","vote",{"answer":"yes"})]
    assert not client.open_link(bridge.REVIEW_URL+"?x=1")
