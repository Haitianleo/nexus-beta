
import pytest

from nexus_agent.modules.game_config import priority, scales, presets, schema
from test_library48 import session, GAME
from test_non_unreal_settings import world, setting

RAW = b'{"Graphics":{"ShadowQuality":"High","EffectsQuality":"High","ReflectionQuality":"High"},"Music":2}'


def setup(tmp_path,monkeypatch):
    svc,path,lib,h = world(tmp_path, "settings.json", RAW)
    svc.set_library_auto(True,"max_fps")
    monkeypatch.setattr(svc, "_auto_fit", lambda *args:{
        "pressures":{"gpu":{"basis":priority.MEASURED,"status":"confirmed","text":"gpu"}}})
    return svc,path,lib,h


def test_group_keep(tmp_path,monkeypatch):
    svc,path,lib,h = setup(tmp_path,monkeypatch)
    session(svc,lib,h,40)
    assert path.read_bytes() == RAW.replace(b"High",b"Medium")
    assert len(svc._changes(GAME)["experiment"]["group_items"])==3
    session(svc,lib,h,55)
    assert svc._changes(GAME)["last_group"]["kept"]
    assert path.read_bytes() == RAW.replace(b"High",b"Medium")
    assert not svc.knowledge.learned(GAME).get("verified")
    svc.restore_all()
    assert path.read_bytes()==RAW


def test_failed_group_separates(tmp_path,monkeypatch):
    svc,path,lib,h = setup(tmp_path,monkeypatch)
    session(svc,lib,h,40)
    session(svc,lib,h,41)
    assert not svc._changes(GAME)["last_group"]["kept"]
    assert path.read_bytes()==RAW
    session(svc,lib,h,40)
    assert path.read_bytes().count(b"Medium")==1
    svc.cancel_experiment(GAME)
    assert path.read_bytes()==RAW


def test_group_cancel_preserves_external(tmp_path,monkeypatch):
    svc,path,lib,h = setup(tmp_path,monkeypatch)
    session(svc,lib,h,40)
    path.write_bytes(path.read_bytes().replace(b"Medium",b"Low",1))
    svc.cancel_experiment(GAME)
    assert path.read_bytes()==RAW.replace(b"High",b"Low",1)


def test_install_tables(tmp_path):
    svc,path,lib,h = world(tmp_path, "settings.json", b'{"Graphics":{"ShadowQuality":1,"EffectsQuality":2}}')
    folder=lib.game.install_dir/"Config"
    folder.mkdir()
    table=folder/"GraphicsPresets.ini"
    raw=b"[Low]\nShadowQuality=9\n[Medium]\nShadowQuality=5\n[High]\nShadowQuality=1\n"
    table.write_bytes(raw)
    assert setting(svc, "ShadowQuality")["scale"] == {"values":["9","5","1"],"source":scales.DECLARED}
    svc.start_experiment(GAME,"ShadowQuality","5")
    assert b'"ShadowQuality":5' in path.read_bytes() and table.read_bytes()==raw
    svc.cancel_experiment(GAME)
    (folder/"VideoPresets.ini").write_bytes(raw.replace(b"=9",b"=8"))
    assert setting(svc,"ShadowQuality")["scale"] is None


def test_embedded_tables(tmp_path):
    raw=b'{"Graphics":{"ShadowQuality":1},"Presets":{"Low":{"ShadowQuality":7},"Medium":{"ShadowQuality":4},"High":{"ShadowQuality":1}}}'
    svc,path,lib,h=world(tmp_path,"settings.json",raw)
    svc.auto_game(GAME)
    assert path.read_bytes()==raw.replace(b"Quality\":1",b"Quality\":4",1)
    svc.cancel_experiment(GAME)
    assert path.read_bytes()==raw


def test_split_tables(tmp_path):
    memory={}
    a=schema.identity(tmp_path/"settings.json","Graphics","Preset")
    b=schema.identity(tmp_path/"render.ini","Graphics","ShadowQuality")
    c=schema.identity(tmp_path/"other"/"render.ini","Graphics","ShadowQuality")
    for old,new,x,y in [("High","Low","1","9"),("Low","Medium","9","5"),("Medium","High","5","1")]:
        presets.update(memory,{a:[old,new],b:[x,y],c:[x,y]})
    assert presets.inferred(memory[b],"1")==["9","5","1"] and c not in memory



def test_locked_group(tmp_path,monkeypatch):
    svc,path,lib,h=setup(tmp_path,monkeypatch)
    session(svc,lib,h,40)
    assert path.read_bytes()!=RAW
    svc.set_locks(GAME,["Sombras"])
    assert path.read_bytes()==RAW
    session(svc,lib,h,40)
    assert b'"ShadowQuality":"High"' in path.read_bytes()
    assert path.read_bytes().count(b"Medium")==1  # cancelled groups are retried separately


@pytest.mark.parametrize("guard", [False, True])
def test_preflight_and_interrupted_group(tmp_path,guard):
    from nexus_agent.modules.game_config import rapid
    path=tmp_path/"video.json"
    path.write_bytes(RAW)
    group=[{"section":"Graphics","key":k,"target":"Medium","before":"High"}
           for k in ["ShadowQuality","EffectsQuality"]]
    if guard:
        group[1]["before"]="Low"
    with pytest.raises(ValueError):
        rapid.replace(path,group,tmp_path/"backup",lambda:guard)
    assert path.read_bytes()==RAW


def test_dynamic_detection(tmp_path):
    svc,_,_,_=world(tmp_path,"settings.json",b'{"ShadowQuality":2,"DynamicResolution":true}')
    assert svc.optimize_plan(GAME)["discovery"]["dynamic"]


def test_auto_group_or_solo(tmp_path, monkeypatch):
    svc,path,lib,h=setup(tmp_path,monkeypatch)
    svc.set_library_auto(True,"auto")
    session(svc,lib,h,42)
    assert path.read_bytes().count(b"Medium")==2
    assert svc.optimize_plan(GAME)["discovery"]["testing"]
    session(svc,lib,h,45,count=15)
    assert path.read_bytes()==RAW
    session(svc,lib,h,42)
    assert path.read_bytes().count(b"Medium")==1
