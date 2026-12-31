from fastapi import FastAPI
from fastapi.testclient import TestClient
from nexus_agent.modules.game_config import catalog, GameConfigModule, trial_history
from test_library48 import GAME, session
from test_non_unreal_settings import world


PAIR = b'{"Backup":{"ShadowQuality":"Low"},"Graphics":{"ShadowQuality":"High"}}'


def test_duplicate_section_and_manual_api(tmp_path):
    svc,path,lib,h=world(tmp_path,"settings.json",PAIR)
    app=FastAPI()
    app.include_router(GameConfigModule(svc).router())
    request={"key":"ShadowQuality","file":str(path),"value":"Medium","confirm":True}
    with TestClient(app) as client:
        assert client.post("/games/steam-7/experiment",json=request).status_code==409
        assert client.post("/games/steam-7/experiment",json=dict(request,section="Graphics")).status_code==200
    assert path.read_bytes()==PAIR.replace(b"High",b"Medium")
    svc.cancel_experiment(GAME)
    assert path.read_bytes()==PAIR


def test_duplicate_section_auto_keeps_evidence_separate(tmp_path):
    svc,path,lib,h=world(tmp_path,"settings.json",PAIR)
    svc.set_library_auto(True,"balanced")
    session(svc,lib,h,34)
    assert path.read_bytes()==PAIR.replace(b"High",b"Medium")
    session(svc,lib,h,65)
    options = {s["section"]:s for s in svc.analyze(GAME)["settings"]}
    assert options["Graphics"]["state"]==catalog.VERIFIED
    assert options["Backup"]["state"]!=catalog.VERIFIED
    assert len(svc.knowledge.learned(GAME)["option_evidence"])==1
    svc.restore_all()
    assert path.read_bytes()==PAIR


def test_two_files_with_the_same_key(tmp_path):
    raw=b'{"Graphics":{"ShadowQuality":"High","EffectsQuality":"Low"}}'
    svc,path,lib,h=world(tmp_path,"settings.json",raw)
    second=path.with_name("video.json")
    second.write_bytes(raw)
    report=svc.analyze(GAME,rescan=True)
    assert {s["file"] for s in report["settings"] if s["key"]=="ShadowQuality"}=={str(path),str(second)}
    svc.set_library_auto(True,"balanced")
    session(svc,lib,h,30)
    assert path.read_bytes()!=raw and second.read_bytes()==raw
    path.write_bytes(raw)
    session(svc,lib,h,31)
    rows={s["file"]:s for s in svc.analyze(GAME)["settings"] if s["key"]=="ShadowQuality"}
    assert rows[str(path)]["state"]==catalog.MENU_ONLY
    assert rows[str(second)]["state"]!=catalog.MENU_ONLY
    assert second.read_bytes()==raw.replace(b"High",b"Medium")
    session(svc,lib,h,62)
    tests=svc._changes(GAME)["file_tests"]
    assert trial_history.outcome(tests,rows[str(path)])=="solo_menu"
    assert trial_history.outcome(tests,rows[str(second)])=="kept"
    svc.restore_all()
    assert path.read_bytes()==second.read_bytes()==raw


def test_per_file_rejection(tmp_path):
    raw=b'{"Graphics":{"ShadowQuality":"High","EffectsQuality":"High"}}'
    svc,path,lib,h=world(tmp_path,"settings.json",raw)
    svc.set_library_auto(True,"balanced")
    session(svc,lib,h,31,count=24)
    path.write_bytes(raw)
    session(svc,lib,h,32,count=24)
    path.write_bytes(raw)
    session(svc,lib,h,33)
    assert str(path).casefold() in svc.knowledge.learned(GAME)["ignored_files"]
    second=path.with_name("video.json")
    second.write_bytes(raw)
    svc.analyze(GAME,rescan=True)
    session(svc,lib,h,32)
    assert path.read_bytes()==raw and second.read_bytes()!=raw
    svc.cancel_experiment(GAME)
    assert second.read_bytes()==raw


def test_distinct_labels_and_scoped_memory(tmp_path):
    rows=[{"file":str(tmp_path/f/"config"/"video.ini"),"key":"EffectsQuality","section":"Graphics"} for f in ("A","B")]
    labels=trial_history.file_labels(rows)
    assert set(labels.values())=={"A/config/video.ini","B/config/video.ini"}
    svc,_,_,_=world(tmp_path, "settings.json",PAIR)
    changes={}
    for row in rows:
        svc._note_written(changes,row["file"],row["section"],row["key"],"High")
    assert len(changes["written"])==2
    assert trial_history.owned(changes,rows[0]["file"],"Graphics","EffectsQuality")
    assert not trial_history.owned(changes,rows[0]["file"],"Backup","EffectsQuality")


def test_decision_labels(tmp_path):
    svc,path,lib,h=world(tmp_path,"settings.json",PAIR)
    svc.set_library_auto(True,"balanced")
    session(svc,lib,h,31)
    def decisions():
        return {s["section"]:s["decision"] for s in svc.optimize_plan(GAME)["discovery"]["items"]}
    assert decisions()=={"Graphics":"testing","Backup":None}
    session(svc,lib,h,64)
    assert decisions()=={"Graphics":"kept","Backup":None}
