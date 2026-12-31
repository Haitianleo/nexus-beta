"""Use an explicit list so the build cannot collect a developer's local files."""
import json
import shutil
from pathlib import Path
import sys
FILES = ('app.js','index.html','studio.js','studio.css','panels.js','panels.css',
         'style.css','i18n.js','community.css','community.js','announcements.css','announcements.js')
def stage(target):
    ui=Path(__file__).resolve().parents[1]/'nexus_desktop/ui'
    dest=Path(target)
    (dest/'ui').mkdir(parents=True,exist_ok=False)
    for name in FILES:
        source=ui/name
        text=source.read_text(encoding='utf-8')
        if source.is_symlink() or any(term in text for term in ('//DEV{','<!--DEV{','/*DEV{')):
            raise ValueError(name)
        shutil.copyfile(source,dest/'ui'/name)
    (dest/'edition.json').write_text(json.dumps({'edition':'beta'}),encoding='utf-8')

if __name__=='__main__':
    stage(sys.argv[1])

