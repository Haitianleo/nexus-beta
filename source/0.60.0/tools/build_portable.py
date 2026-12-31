"""Build a self-contained read-only viewer. The page never uploads a file."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def build(dest):
    games=json.loads((ROOT/'windows-agent/nexus_agent/modules/game_config/settings_sheets.json').read_text(encoding='utf8'))['games']
    data=json.dumps(games,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')
    template=(ROOT/'tools/portable.html').read_text(encoding='utf8')
    Path(dest).write_text(template.replace('/*GAMES*/{}', data), encoding='utf8')
if __name__=='__main__':
    build(sys.argv[1])

