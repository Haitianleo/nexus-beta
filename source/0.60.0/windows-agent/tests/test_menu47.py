import json
import pytest

from nexus_agent.modules.game_config import ConfigError, menu_learning, scales
from nexus_desktop import menu_ocr
from test_non_unreal_settings import world

GAME="steam-7"


def frame(value,other=2):
    return json.dumps({"Graphics":{"TextureQuality":2,"X_731":value,"X_009":other},
                       "Audio":{"Volume":1},"account":{"secret":"do-not-store"}}).encode()


def readings(level):
    return [("Calidad de sombras",level),("Reflejos","Bajo")]


def train(svc,p):
    for level, n in [("Alta",1),("Baja",8),("Media",5),("Alta",1)]:
        p.write_bytes(frame(n))
        result=svc.record_menu(GAME,readings(level))
        assert p.read_bytes()==frame(n)
    return result["items"]


def test_train_opaque_key_and_revert(tmp_path):
    svc,p,library,_=world(tmp_path,"settings.json",frame(1))
    library.open=True
    rows=train(svc,p)
    assert rows[0]["key"]=="X_731" and rows[0]["levels"]==["8","5","1"]
    assert not rows[1].get("key")
    assert "do-not-store" not in str(svc.knowledge.learned(GAME))
    report=svc.analyze(GAME)
    x=next(r for r in report["settings"] if r["key"]=="X_731")
    assert x["scale"]=={"source":scales.MENU,"values":["8","5","1"]}
    assert x["category"]=="Sombras"
    assert x["name"]=="Calidad de sombras"
    svc._explore_files(library.game)
    assert p.read_bytes()==frame(1)
    library.open=False
    svc.auto_game(GAME)
    assert p.read_bytes()==frame(5)
    svc.cancel_experiment(GAME)
    assert p.read_bytes()==frame(1)
    svc.record_menu(GAME,[],clear=True)
    assert not svc.knowledge.learned(GAME).get("visual_menu")


def test_ambiguous_changes_are_never_linked(tmp_path):
    svc,p,_,_=world(tmp_path,"settings.json",frame(1))
    for level,n in [("Alta",1),("Baja",8),("Media",5),("Alta",1)]:
        p.write_bytes(frame(n,n))
        data=svc.record_menu(GAME,readings(level))
    assert not any(r.get("key") for r in data["items"])
    assert not svc.knowledge.learned(GAME)["visual_menu"]["candidates"]


@pytest.mark.parametrize("reason",["locked","protected","erased","disabled","contradiction"])
def test_menu_guards(tmp_path,reason):
    svc,p,lib,_=world(tmp_path,"settings.json",frame(1),"Easy Anti-Cheat" if reason=="protected" else None)
    train(svc,p)
    if reason=="locked":
        svc.set_locks(GAME,["Sombras"])
    if reason=="erased":
        svc.erase_learning(GAME)
    if reason=="disabled":
        svc.set_learning(False)
        with pytest.raises(ConfigError):
            svc.record_menu(GAME,readings("Baja"))
    if reason=="contradiction":
        p.write_bytes(frame(3))
        assert not svc.record_menu(GAME,readings("Media"))["items"][0].get("key")
    raw=p.read_bytes()
    svc._explore_files(lib.game)
    assert p.read_bytes()==raw


def test_binary_switch_requires_repetition():
    events=[["blur",0,"off",1,"yes"],["blur",1,"yes",0,"off"]]
    assert not menu_learning.ordered(events,"off")
    assert menu_learning.ordered(events*2,"yes")==["off","yes"]


def test_input_validation(tmp_path):
    svc,_,_,_=world(tmp_path,"settings.json",frame(1))
    for data in [[],[("Sombras","Alta"),("SOMBRAS","Baja")],[("Contraste","\n")],[("token","a")]]:
        with pytest.raises(ConfigError):
            svc.record_menu(GAME,data)


def test_group_columns_and_ignore_header():
    words=[dict(text=t,x=x,y=y,w=80,h=20) for t,x,y in [
        ("Gráficos",0,0),("Sombras",0,60),("Reflejos",0,100),("Alto",600,61),("Bajo",600,103)]]
    assert menu_ocr.rows(words)==[{"name":"Sombras","value":"Alto"},{"name":"Reflejos","value":"Bajo"}]


def test_api_requires_confirmation(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from nexus_agent.modules.game_config import GameConfigModule
    svc,p,_,_=world(tmp_path,"settings.json",frame(1))
    app=FastAPI()
    app.include_router(GameConfigModule(svc).router())
    with TestClient(app) as client:
        url="/games/steam-7/menu-reading"
        payload={"rows":readings("Alta")}
        assert client.post(url,json=payload).status_code==400
        assert not svc.knowledge.learned(GAME).get("visual_menu")
        assert client.post(url,json={**payload,"confirm":True}).status_code==200
        assert len(svc.optimize_plan(GAME)["discovery"]["menu"])==2
        assert client.post(url,json={"rows":[],"clear":True,"confirm":True}).status_code==200
        assert not svc.optimize_plan(GAME)["discovery"]["menu"]
        assert p.read_bytes()==frame(1)


def test_windows_local_menu_pipeline(tmp_path):
    import os
    if os.environ.get("NEXUS_TEST_WINDOWS_OCR")!="1":
        pytest.skip("Windows OCR integration test")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from nexus_agent.modules.game_config import GameConfigModule
    from PIL import Image, ImageDraw, ImageFont
    svc,p,_,_=world(tmp_path,"settings.json",frame(1))
    app=FastAPI()
    app.include_router(GameConfigModule(svc).router())
    with TestClient(app) as client:
        for level,n in [("Alta",1),("Baja",8),("Media",5),("Alta",1)]:
            p.write_bytes(frame(n))
            image=Image.new("RGB",(1220,400),"#151c29")
            draw=ImageDraw.Draw(image)
            font=ImageFont.truetype("segoeui.ttf",36)
            for i,(name,value) in enumerate(readings(level)):
                draw.text((75,55+i*95),name,font=font,fill="white")
                draw.text((880,55+i*95),value,font=font,fill="white")
            image.save(tmp_path/"menu.png")
            parsed=menu_ocr.rows(menu_ocr.words(tmp_path/"menu.png"))
            pairs=[(r["name"],r["value"]) for r in parsed]
            assert pairs==readings(level)
            response=client.post("/games/steam-7/menu-reading",json={"rows":pairs,"confirm":True})
            assert response.status_code==200
            assert p.read_bytes()==frame(n)
        assert response.json()["items"][0]["levels"]==["8","5","1"]
        svc.auto_game(GAME)
        assert p.read_bytes()==frame(5)
        svc.cancel_experiment(GAME)
        assert p.read_bytes()==frame(1)


def test_unreal_trained_menu_option_before_engine_variables(tmp_path):
    from test_game_config_phase2 import world as unreal, samples
    from datetime import datetime, timedelta, timezone
    svc,p,lib,history,_,_=unreal(tmp_path)
    history.extend(samples(35,26,datetime.now(timezone.utc)-timedelta(hours=1)))
    key="steam-9"
    for label,n in [("Alta",1),("Baja",8),("Media",5),("Alta",1)]:
        p.write_bytes(("[Graphics]\r\nTextureQuality=3\r\nX_731="+str(n)+"\r\n").encode())
        svc.record_menu(key,readings(label))
    svc.analyze(key)
    result=svc._explore(lib.game)
    assert b"X_731=5" in p.read_bytes(), result
    svc.cancel_experiment(key)
    assert b"X_731=1" in p.read_bytes()
