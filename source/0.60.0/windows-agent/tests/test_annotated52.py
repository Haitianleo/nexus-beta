import pytest
from nexus_agent.modules.game_config import detector, formats, writers
from test_config_detector import home_of, Game, write
from test_non_unreal_settings import world

YAML = b"---\r\nGraphics:\r\n  ShadowQuality: 'High'  # dark\r\n  EffectsQuality: Low\r\n"
JSONC = b'// NEXUS\r\n{"Graphics":{/* left */"ShadowQuality":"High", //keep\r\n"note":"x//y,}/* */",},}'
GAME="steam-7"


@pytest.mark.parametrize("name,raw",[("video.yml",YAML),("options.yaml",YAML),
                                     ("settings.jsonc",JSONC),("settings.json",JSONC)])
def test_annotated_discovery_and_revert(tmp_path,name,raw):
    svc,path,lib,h=world(tmp_path,name,raw)
    svc.detector.clear_manual(lib.game)
    assert svc.analyze(GAME,rescan=True)["settings"]
    svc.auto_game(GAME)
    assert path.read_bytes()==raw.replace(b"High",b"Medium")
    svc.cancel_experiment(GAME)
    assert path.read_bytes()==raw


@pytest.mark.parametrize("text",["Graphics: &root\n  EffectsQuality: High\n", "ShadowQuality: !!str High",
    "Graphics:\n  Shadows: 2\n Effects: 1","Video:\n  EffectsQuality: 1\n  EffectsQuality: 2",
    "Video:\n  - Shadows: 2", "Video: *root", "Graphics: |\n  High"])
def test_refuse_unsupported_yaml(text):
    with pytest.raises(formats.Unreadable):
        formats.read_yaml(text)


def test_scalar_guards():
    for current,new in [("3","High"),("High","true"),("on","null"),("test","abc # xyz"),("High","!run")]:
        with pytest.raises(writers.WriteError):
            writers.set_value(("ShadowQuality: "+current).encode(),"yaml","","ShadowQuality",new)
    with pytest.raises(formats.Unreadable):
        formats.read_json('{"EffectsQuality":"High",/* broken }')


def test_shared_publisher_is_not_a_title(tmp_path):
    loc=home_of(tmp_path)
    install=tmp_path/"Microsoft.MicrosoftSolitaireCollection_1"
    install.mkdir()
    write(loc.roaming/"Microsoft"/"Windows"/"video.ini","[Video]\nTextureQuality=2\n")
    game=Game("xbox-cards","Solitaire & Casual Games",install,"xbox")
    found=detector.Detector(None,loc).detect(game)
    assert not found["files"]
    assert not detector.name_matches("Microsoft",{"microsoftsolitairecollection"})
    assert detector.name_matches("Solitaire",{"microsoftsolitairecollection"})
