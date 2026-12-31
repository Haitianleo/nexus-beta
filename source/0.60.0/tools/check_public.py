"""Fail closed. Only reviewed paths can be exported. Never print secret values."""
from __future__ import annotations
import argparse
import gzip
import hashlib
import json
import re
import stat
import zipfile
from pathlib import Path, PurePosixPath

ROOT=Path(__file__).resolve().parents[1]
INVENTORY='tools/public-files.json'
PROFILES='windows-agent/nexus_agent/modules/game_config/settings_sheets.json'
CATEGORIES={'Reflejos','Sombras','Ray tracing','Texturas','Antialiasing','Distancia de dibujado','Efectos','Iluminación','Geometría y detalle'}
BINARY={'.ico','.png','.gz'}
PRIVATE_SUFFIXES={'.exe','.dll','.pdb','.sqlite','.db','.log','.env','.pem','.key','.pfx','.dump','.dmp','.pyc','.zip','.7z','.bak','.tmp','.csv'}
def require(cond, reason):
    if not cond: raise ValueError(reason)

def profiles(data):
    require(set(data)=={'note','games'} and isinstance(data['games'],dict),'profile catalog')
    def label(s):
        return isinstance(s,str) and 0<len(s)<=100 and not re.search(r'[<>\x00-\x1f]|https?://|[\\/@]',s.replace(' / ',' '))
    for key,game in data['games'].items():
        require(re.fullmatch(r'steam:[1-9]\d{0,9}',key) and set(game)=={'name','categories'} and label(game['name']),'game entry '+key)
        require(0<len(game['categories'])<=len(CATEGORIES),'empty profile')
        for k,v in game['categories'].items():
            require(k in CATEGORIES and set(v)=={'menu','cost','visual'} and label(v['menu']),'category '+key)
            for dim in ('cost','visual'):
                if dim=='visual' and v[dim] is None: continue
                require(type(v[dim])==int and 1<=v[dim]<=3,'rating '+key)

def validate(root=ROOT):
    inventory=json.loads((root/INVENTORY).read_text(encoding='utf-8'))
    expected=set(inventory['files'])|{INVENTORY}
    actual=set()
    for p in root.rglob('*'):
        name=p.relative_to(root).as_posix()
        parts=PurePosixPath(name).parts
        if parts[0]=='.git': continue
        require(not (p.is_symlink() or getattr(p,'is_junction',lambda:False)()),'links are not allowed')
        if p.is_file():actual.add(name)
    require(actual==expected, 'Check export inventory. Unexpected files: '+str(len(actual-expected))+'. Missing: '+str(len(expected-actual)))
    require(len(expected)==len(inventory['files'])+1,'duplicate manifest paths')
    for name in sorted(expected):
        p=root/name
        require(p.suffix.lower() not in PRIVATE_SUFFIXES and p.resolve().is_relative_to(root.resolve()),'forbidden type or path')
        raw=p.read_bytes()
        if p.suffix in BINARY:
            require(hashlib.sha256(raw).hexdigest()==inventory['assets'].get(name),'asset hash '+name)
            if p.suffix!='.gz':continue
            raw=gzip.decompress(raw)
            json.loads(raw)
        text=raw.decode('utf-8-sig')
        for pat in (r'(?i)\\Users\\(?!Ana\\)[^\\\r\n"<>:*?]+\\(?:Documents|AppData|Desktop)\\',
                    r'(?i)gh[pousr]_[a-zA-Z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16}',
                    r'-----BEGIN [^-]*PRIVATE KEY-----',r'(?i)Bearer [a-z0-9._-]{25,}',
                    r'(?i)(?:password|api_key|secret|token)\s*[:=]\s*["\x27][A-Za-z0-9_/+=.-]{20,}'):
            require(not re.search(pat,text), 'potential credential or local path in '+name)
        if name.endswith(('.js','.py','.html','.ps1','.iss')):
            require(not any(x in text for x in ['dev'+'_stats(', 'stats'+'_token(', 'NEXUS_'+'STATS_TOKEN', '.nexus-'+'build', 'stats-'+'token.txt']), 'private admin feature in '+name)
    profiles(json.loads((root/PROFILES).read_bytes()))
    require((root/'LICENSE').read_text(encoding='utf-8').strip().startswith('# NEXUS 0.60.0 · Licencia de consulta y auditoría'),'license missing')
    return sorted(expected)

def export(path,root=ROOT):
    dest=Path(path).resolve()
    require(not dest.is_relative_to(root.resolve()),'export outside source')
    files=validate(root)
    with zipfile.ZipFile(dest,'x') as archive:
        for name in files:
            info=zipfile.ZipInfo('NEXUS-0.60.0/'+name)
            info.compress_type=zipfile.ZIP_DEFLATED
            info.external_attr=(stat.S_IFREG | 0o644)<<16
            archive.writestr(info,(root/name).read_bytes())
    with zipfile.ZipFile(dest) as archive:
        require(archive.testzip() is None and len(archive.namelist())==len(files),'archive check failed')
    print('ZIP verified',len(files),'files',hashlib.sha256(dest.read_bytes()).hexdigest())

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--zip')
    args=parser.parse_args()
    if args.zip:export(args.zip)
    else:print('Public inventory OK',len(validate()))

