import copy
import json
from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from tools.check_public import ROOT,PROFILES,validate,profiles

def test_secret_like_data_and_private_files_are_blocked(tmp_path):
    folder=tmp_path/'tools'
    folder.mkdir()
    (folder/'public-files.json').write_text('{"files":["sample.py"],"assets":{}}')
    (tmp_path/'sample.py').write_text("TOKEN = '"+'Z'*38+"'")
    with pytest.raises(ValueError,match='credential'):
        validate(tmp_path)
    (tmp_path/'notes.log').write_text('local')
    with pytest.raises(ValueError,match='Unexpected'):
        validate(tmp_path)

def test_only_rankings_allowed():
    data=json.loads((ROOT/PROFILES).read_bytes())
    profiles(data)
    game=next(iter(data["games"].values()))
    s=next(iter(game["categories"].values()))
    for field,value in (("command","example"),("menu","<tag>"),("cost",4),("visual",True)):
        save=s.copy()
        s[field]=value
        with pytest.raises(ValueError):profiles(data)
        s.clear()
        s.update(save)

