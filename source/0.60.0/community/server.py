"""NEXUS common room. Independent service, never started by the Windows installer."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from contextlib import closing, contextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

DAY = 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(
 id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL, alias TEXT NOT NULL,
 body TEXT NOT NULL, created INTEGER NOT NULL, nonce TEXT NOT NULL,
 UNIQUE(actor,nonce));
CREATE INDEX IF NOT EXISTS actor_recent ON messages(actor,created);
CREATE TABLE IF NOT EXISTS reports(
 message INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
 reporter TEXT NOT NULL, created INTEGER NOT NULL, PRIMARY KEY(message,reporter));
CREATE TABLE IF NOT EXISTS banned(actor TEXT PRIMARY KEY, until_ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS votes(
 voter TEXT PRIMARY KEY, answer TEXT CHECK(answer IN ('yes','no')), created INTEGER NOT NULL);
"""
def clean_text(text, limit):
    text = unicodedata.normalize('NFC', text.strip())
    if not text or len(text) > limit or any(unicodedata.category(c)[0]=='C' for c in text):
        raise HTTPException(422, "invalid text")
    return text

class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

class Message(Input):
    alias: str = Field(min_length=2,max_length=22)
    text: str = Field(min_length=1,max_length=360)
    nonce: str = Field(pattern=r"^[0-9a-f]{32}$")

class Vote(Input):
    answer: Literal['yes','no']

def identity(req: Request):
    header = req.headers.get("authorization","")
    if not re.fullmatch(r"Bearer [0-9a-f]{64}", header):
        raise HTTPException(401)
    purpose = "poll" if req.url.path == "/v1/vote" else "chat"
    return hashlib.sha256((purpose+header).encode()).hexdigest()

@contextmanager
def connect(path):
    with closing(sqlite3.connect(path, timeout=4)) as db, db:
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        yield db

def purge(db, now):
    db.execute("DELETE FROM messages WHERE created<=?",(now-7*DAY,))
    db.execute("DELETE FROM banned WHERE until_ts<=?",(now,))
    db.execute("DELETE FROM votes WHERE created<=?",(now-90*DAY,))

def create_app(path, clock=time.time):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    with connect(path) as db:
        db.executescript(SCHEMA)
        purge(db,int(clock()))
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    salt=secrets.token_bytes(16)
    limits={}
    lock=threading.Lock()

    @app.middleware("http")
    async def check(req:Request, call_next):
        if req.method not in ("GET","POST","DELETE") or req.url.query:
            return JSONResponse({},status_code=400)
        if req.headers.get('origin') or req.headers.get("transfer-encoding"):
            return JSONResponse({},status_code=403)
        length=req.headers.get('content-length','' if req.method=='POST' else '0')
        if not re.fullmatch(r'[0-9]{1,4}',length) or int(length)>4096:
            return JSONResponse({},status_code=413)
        if req.method=="POST" and req.headers.get('content-type','').split(';')[0]!='application/json':
            return JSONResponse({},status_code=415)
        if req.method=="POST" and len(await req.body())>4096:
            return JSONResponse({},status_code=413)
        now=int(clock())
        bucket=now//60
        key=(hashlib.sha256(salt+req.client.host.encode()).digest(),req.method=="GET")
        with lock:
            if limits.get('minute')!=bucket:
                limits.clear()
                limits['minute']=bucket
            if len(limits)>20000 or limits.get(key,0)>=(160 if key[1] else 24):
                return JSONResponse({},status_code=429)
            limits[key]=limits.get(key,0)+1
        resp=await call_next(req)
        resp.headers['Cache-Control']='no-store'
        return resp

    @app.exception_handler(RequestValidationError)
    async def invalid(req,exc):
        return JSONResponse({},status_code=422)

    @app.get('/v1/room')
    def room(actor=Depends(identity)):
        now=int(clock())
        with connect(path) as db:
            rows=db.execute("SELECT id, actor,alias,body,created FROM messages WHERE created>? ORDER BY id DESC LIMIT 60",(now-7*DAY,)).fetchall()
        return {"messages":[{"id":r["id"],"tag":r["actor"][:12],"mine":actor==r["actor"],
                             "alias":r["alias"],"text":r["body"],"time":r['created']} for r in reversed(rows)]}

    @app.post('/v1/room')
    def send(value:Message, actor=Depends(identity)):
        alias=clean_text(value.alias,22)
        if not re.fullmatch(r'[\w\-]{2,22}',alias) or re.search('admin|moderator|moderador|nexus|support|soporte',alias,re.I):
            raise HTTPException(422)
        body=clean_text(value.text,360)
        now=int(clock())
        with connect(path) as db:
            db.execute('BEGIN IMMEDIATE')
            purge(db,now)
            if db.execute('SELECT 1 FROM banned WHERE actor=?',(actor,)).fetchone():
                raise HTTPException(403)
            existing=db.execute("SELECT id FROM messages WHERE actor=? AND nonce=?",(actor,value.nonce)).fetchone()
            if existing:
                return {"id":existing[0]}
            if db.execute('SELECT 1 FROM messages WHERE actor=? AND created>?',(actor,now-3)).fetchone():
                raise HTTPException(429)
            cur=db.execute("INSERT INTO messages(actor,alias,body,created,nonce) VALUES(?,?,?,?,?)",
                           (actor,alias,body,now,value.nonce))
            return {"id":cur.lastrowid}

    @app.post('/v1/report/{mid}')
    def report(mid:int,actor=Depends(identity)):
        with connect(path) as db:
            now=int(clock())
            cur=db.execute("INSERT OR IGNORE INTO reports SELECT id,?,? FROM messages WHERE id=? AND actor!=? AND created>?",
                           (actor,now,mid,actor,now-7*DAY))
            return {"ok":True}

    @app.delete('/v1/room/{mid}')
    def delete(mid:int,actor=Depends(identity)):
        with connect(path) as db:
            result=db.execute("DELETE FROM messages WHERE id=? AND actor=?",(mid,actor))
            if not result.rowcount:
                raise HTTPException(404)
            return {"ok":True}

    @app.post('/v1/vote')
    def vote(value:Vote,actor=Depends(identity)):
        with connect(path) as db:
            now=int(clock())
            purge(db,now)
            db.execute('INSERT OR IGNORE INTO votes VALUES(?,?,?)',(actor,value.answer,now))
            return {"ok":True, "answer":db.execute("SELECT answer FROM votes WHERE voter=?",(actor,)).fetchone()[0]}

    @app.get('/v1/results')
    def results():
        with connect(path) as db:
            counts=dict(db.execute('SELECT answer,count(*) FROM votes WHERE created>? GROUP BY answer',(int(clock())-90*DAY,)))
        return {"yes":counts.get('yes',0),"no":counts.get('no',0)}
    return app

def factory():
    return create_app(os.getenv("NEXUS_CHAT_DB",str(Path.home()/".nexus-community"/"room.sqlite3")))

