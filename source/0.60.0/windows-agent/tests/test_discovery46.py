import gzip
import zlib

import pytest

from nexus_agent.modules.game_config import detector, formats, packed, verifier, writers
from test_config_detector import Game, home_of
from test_non_unreal_settings import world


def test_publisher_title_and_cvars(tmp_path):
    locations = home_of(tmp_path)
    game = Game("steam-3065800", "Marathon", tmp_path / "Marathon")
    xml = b'<vars><group name="video"><cvar name="shadow_quality" value="High"/></group></vars>'
    for title in ("Marathon","Marathon Testing"):
        path = locations.roaming / "Bungie" / title / "prefs" / "cvars.xml"
        path.parent.mkdir(parents=True)
        path.write_bytes(xml)
    result = detector.Detector(tmp_path / "data", locations).detect(game)
    assert len(result["files"]) == 1
    assert result["best"]["path"] == str(locations.roaming / "Bungie" / "Marathon" / "prefs" / "cvars.xml")
    assert "Testing" not in result["best"]["path"]
    assert result["best"]["role"] == detector.ROLE_PLAYER
    assert not locations.is_user_path(tmp_path / "home" / "DocumentsOld" / "video.xml")


@pytest.mark.parametrize("compress", [gzip.compress,zlib.compress])
@pytest.mark.parametrize("name", ["video.json.gz", "settings.dat","graphics.bin"])
def test_auto_packed(tmp_path,compress,name):
    raw = b'{ "ShadowQuality": "High", "qualityOther": 8, "notes": "abc" }\r\n'
    data = compress(raw, 1)
    service,p,_,_ = world(tmp_path,name,data)
    service.auto_game("steam-7")
    assert packed.unpack(p.read_bytes()) == raw.replace(b"High",b"Medium")
    assert verifier.read_value(p,"","ShadowQuality") == "Medium"
    service.cancel_experiment("steam-7")
    assert p.read_bytes() == data


def test_packed_xml_header_and_damage(tmp_path):
    data = gzip.compress(b'<video><ShadowQuality>High</ShadowQuality></video>')
    named = data[:3]+b"\x08"+data[4:10]+b"orig.xml\0"+data[10:]
    changed,_=writers.set_value(named,"xml","video","ShadowQuality","Low")
    assert packed.header(changed)==packed.header(named)
    assert gzip.decompress(changed)==b'<video><ShadowQuality>Low</ShadowQuality></video>'
    for bad in [data[:-2],data+b"x",data+data,zlib.compress(b" "*(packed.LIMIT+1))]:
        assert formats.sniff(tmp_path/"video.dat", bad)=="binary"
        with pytest.raises(writers.WriteError):
            writers.set_value(bad,"xml","video","ShadowQuality","High")
    assert formats.sniff(tmp_path/"save_settings.dat",data)=="binary"


def test_keyvalues_distinct_sections_and_directives(tmp_path):
    raw = b'// video\r\n"VideoConfig"\r\n{\r\n"ShadowQuality" "High" // keep\r\n "sub" { "ShadowQuality" "Low" }\r\n}'
    p=tmp_path/"video.txt"
    p.write_bytes(raw)
    assert formats.read_file(p)["format"]=="kv"
    new,old=writers.set_value(raw,"kv","VideoConfig","ShadowQuality","Medium")
    assert old=="High" and new==raw.replace(b"High",b"Medium")
    for bad in [b'#include "other"\n'+raw,raw[:-1],b'"Video" { "q" "x" "q" "y" }']:
        with pytest.raises(writers.WriteError):
            writers.set_value(bad,"kv","Video","q","4")


def test_keyvalues_auto_round_trip(tmp_path):
    raw = b'"Video" { "ShadowQuality" "High" "TextureQuality" "High" }'
    service,p,_,_=world(tmp_path, "video.vdf",raw)
    service.auto_game("steam-7")
    assert p.read_bytes()==raw.replace(b"High",b"Medium",1)
    service.cancel_experiment("steam-7")
    assert p.read_bytes()==raw


def test_repeated_preset_cycle_in_one_session(tmp_path):
    def frame(level,idx):
        return ('{"Graphics":{"Preset":"%s","X_77":%d}}' % (level,idx)).encode()
    raw = frame("High",2)
    svc, p, library, _ = world(tmp_path,"settings.json",raw)
    library.open = True
    closed = {}
    opened = svc.follow_step(set(),closed,0)
    assert p in svc._live_files["steam-7"]
    for idx,(name,value) in enumerate([("Low",11),("Medium",7),("High",2)]):
        p.write_bytes(b'{"Graphics":')
        svc.sample_settings()
        p.write_bytes(frame(name,value))
        svc.sample_settings()
        mem = svc.knowledge.learned("steam-7")
        assert len(next(iter(mem.get("preset_events",{}).values()),[]))==idx
        svc.sample_settings()
        svc.sample_settings()
        assert p.read_bytes()==frame(name,value)
    assert not svc._changes("steam-7").get("experiment")
    library.open=False
    svc.follow_step(opened,closed,60,delay=0)
    assert not svc._live_files
    s=next(s for s in svc.analyze("steam-7")["settings"] if s["key"]=="X_77")
    assert s["scale"]=={"values":["11","7","2"],"source":"perfil"}
    svc.auto_game("steam-7")
    assert p.read_bytes()==frame("High",7)
    svc.cancel_experiment("steam-7")
    assert p.read_bytes()==raw


def test_sampling_off_is_immediate(tmp_path):
    svc,p,library,_ = world(tmp_path,"settings.json",b'{"ShadowQuality":7}')
    library.open=True
    svc.follow_step(set(),{},0)
    p.write_bytes(b'{"ShadowQuality":1}')
    svc.sample_settings()
    svc.set_learning(False)
    svc.sample_settings()
    assert not svc._live_files
    assert not svc.knowledge.learned("steam-7").get("observed")


def test_numeric_ids_and_spanish_labels_with_reversed_values(tmp_path):
    raw = b'{"Options":[{"id":140, "label":"Sombras", "value":1, "choices":{"Baja":8,"Media":5,"Alta":1}}]}'
    svc,p,_,_ = world(tmp_path,"video.json",raw)
    row = next(x for x in svc.analyze("steam-7")["settings"] if x["key"]=="140")
    assert row["name"]=="Sombras" and row["category"]=="Sombras"
    assert row["scale"]["values"]==["8","5","1"]
    svc.set_locks("steam-7",["Sombras"])
    svc.auto_game("steam-7")
    assert p.read_bytes()==raw
    svc.set_locks("steam-7",[])
    svc.auto_game("steam-7")
    assert p.read_bytes()==raw.replace(b'"value":1',b'"value":5')
    svc.cancel_experiment("steam-7")
    assert p.read_bytes()==raw


def test_distinct_backups_for_same_filename(tmp_path):
    svc,p,_,_ = world(tmp_path,"settings.json",b'{"ShadowQuality":3}')
    other=p.parent/"extra"/p.name
    other.parent.mkdir()
    other.write_bytes(b'{"ShadowQuality":4}')
    originals = {x:x.read_bytes() for x in [p, other]}
    svc.analyze("steam-7",rescan=True)
    for path in originals:
        svc.start_experiment("steam-7","ShadowQuality","2",file=str(path))
        svc.cancel_experiment("steam-7")
    paths = [svc._backup_for("steam-7",x) for x in originals]
    assert len(set(paths))==2
    assert [x.read_bytes() for x in paths]==list(originals.values())


def test_live_unity_changes_only_read_after_stable_stamp(tmp_path,monkeypatch):
    from test_unity_registry import world as unity, KEY
    svc, reg, library, _ = unity(tmp_path,monkeypatch)
    monkeypatch.setattr(reg,"stamp",lambda path:reg.keys[str(path)][2][1],raising=False)
    library.open=True
    svc.follow_step(set(),{},0)
    reg.keys[KEY][2] = ("ShadowQualityLevel_h11", 6, "dword")
    svc.sample_settings()
    assert not svc.knowledge.learned("steam-7").get("observed")
    svc.sample_settings()
    assert svc.knowledge.learned("steam-7")["observed"]["ShadowQualityLevel"]==["2","6"]
    assert reg.writes==[]
