"""Canal voluntario de NexusDisplay. El proyecto de Unreal publica su propia sesión."""
from __future__ import annotations
import ctypes
import json
import re
import secrets
import time
from multiprocessing.shared_memory import SharedMemory

SLOTS = 8
LEASE = 5000
GROUPS = ("ShadowGroup", "ReflectionGroup", "EffectsGroup", "PostProcessGroup", "ViewDistanceGroup", "FoliageGroup")
def _clock():
    return time.monotonic_ns() // 1000000 if not hasattr(ctypes, "WinDLL") else _tick()

if hasattr(ctypes, "WinDLL"):
    _tick = ctypes.WinDLL("kernel32").GetTickCount64
    _tick.restype = ctypes.c_uint64

def _decode(buf):
    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("Claves duplicadas")
        return result
    result = json.loads(buf.decode("utf-8-sig"), object_pairs_hook=pairs)
    if not isinstance(result, dict):
        raise ValueError("Formato desconocido")
    return result


def _open(slot):
    if type(slot) is not int or slot not in range(SLOTS):
        raise ValueError("Canal desconocido")
    version=3
    shm=SharedMemory(name=f"Local\\NexusDisplay.v{version}.{slot%SLOTS}",create=False)
    if shm.size<4096:
        shm.close()
        raise ValueError("Canal incompleto")
    return shm


def _field(shm,start,end):
    data=bytes(shm.buf[start:end])
    return data.split(b"\0",1)[0] if data[0] and data==bytes(shm.buf[start:end]) else b""


def _hello(shm):
    p=_field(shm,0,256).decode("utf8").split("|")
    if len(p)!=6 or p[0] != "NXR3" or not re.fullmatch("[A-F0-9a-f]{32}",p[1]):
        raise ValueError("Canal desconocido")
    if not p[2] or not p[2].isprintable() or len(p[2])>48 or not re.fullmatch(r"\d+\.\d+",p[3]):
        raise ValueError("Nombre incorrecto")
    if not 0<=_clock()-int(p[4])<=LEASE or not p[5].isdigit() or int(p[5])>63:
        raise ValueError("Sesión caducada")
    mask=int(p[5]) if p[0]=="NXR3" else 0
    return {"id":p[1],"name":p[2],"version":p[3],"mask":mask,"preview":bool(mask)}


def sources():
    if not hasattr(ctypes, "WinDLL"):
        return []
    result=[]
    for slot in range(SLOTS):
        try:
            shm=_open(slot)
            try:
                h=_hello(shm)
                if h["mask"] & 1:
                    result.append(dict(h,slot=slot))
            finally:
                shm.close()
        except (OSError,ValueError):
            pass
    return result


def _occupied(record,ticket):
    if not record:
        return False
    fields=record.split(b"|")
    if len(fields)!=4 or not fields[2].isdigit():
        return True
    return fields[1]!=ticket.encode() and 0<=_clock()-int(fields[2])<=LEASE


class Live:
    def __init__(self,selection,consent):
        if consent is not True:
            raise PermissionError("Falta permiso")
        self.shm=_open(selection["slot"])
        self.ticket=secrets.token_hex(16)
        self.request="-"
        self.renewed=self.started=_clock()
        self.last=0
        self.levels={}
        self.locked=False
        self.restoring=False
        try:
            self.source=_hello(self.shm)
            if self.source!={k:v for k,v in selection.items() if k!="slot"}:
                raise ValueError("Sesión distinta")
            self._send()
        except Exception:
            self.shm.close()
            self.shm=None
            raise

    def _send(self):
        now=_clock()
        if not self.shm or not 0<=now-self.renewed<LEASE or _hello(self.shm)!=self.source:
            raise ValueError("La conexión caducó")
        if _occupied(_field(self.shm,256,512),self.ticket):
            raise PermissionError("Otro lector utiliza este canal")
        self.renewed=now
        record=f"{self.source['id']}|{self.ticket}|{now}|{self.request}".encode()
        self.shm.buf[256:512]=record.ljust(256,b"\0")

    def close(self):
        if self.shm:
            try:
                if _field(self.shm,256,512).split(b"|")[1:2]==[self.ticket.encode()]:
                    self.shm.buf[256:512]=bytes(256)
            finally:
                self.shm.close()
                self.shm=None

    def change(self,consent,key,old,new,mode):
        if (consent is not True or self.locked or self.request!="-" or self.restoring or
            type(key) is not str or key != "ShadowGroup" or not self.source["mask"] & (1<<GROUPS.index(key)) or
            type(old) is not int or type(new) is not int or not (0<=old<=4 and 0<=new<=4) or
            abs(old-new)!=1 or self.levels.get(key)!=old or type(mode) is not str or
            mode != "S" or new >= old or not self.last):
            raise PermissionError("Falta autorización o el dato ha cambiado")
        self.request=f"{GROUPS.index(key)}{old}{new}{mode}:{secrets.token_hex(16)}"
        self._send()

    def read_only(self):
        if self.request!="-" or self.restoring:
            return False
        self.locked=True
        if self.source["mask"]:
            self.request="R"
            self._send()
        return True

    def restore(self):
        if self.request in ("-","R"):
            return False
        self.request="-"
        self.restoring=True
        self._send()
        return True

    def poll(self):
        self._send()
        data=_field(self.shm,512,4096)
        if not data:
            if _clock()-(self.last or self.started)>LEASE:
                raise ValueError("Sin respuesta del proyecto")
            return {"mode":"pending"}
        obj=_decode(data)
        if (obj.get("id"),obj.get("ticket"))!=(self.source["id"],self.ticket):
            if self.last or _clock()-self.started>1500:
                raise ValueError("Sesión distinta")
            return {"mode":"pending"}
        if type(obj.get("tick")) is not int or not 0<=_clock()-obj["tick"]<LEASE or obj["tick"]<self.last:
            raise ValueError("Datos caducados")
        self.last=obj["tick"]
        runtime = obj.get("runtime")
        groups = runtime.get("values") if isinstance(runtime,dict) else None
        if not isinstance(groups, dict):
            raise ValueError("Grupos ausentes")
        if obj.get("locked")==1:
            self.locked=True
        active=self.request not in ("-","R")
        state=obj.get("preview","idle")
        if active and self.request!=obj.get("ack"):
            state="sending"
        elif active and state in ("denied","failed","restored","stale","overridden","cancelled","unavailable"):
            self.request="-"
            active=False
            self._send()
        if self.restoring:
            if state in ("armed","active"):
                state="restoring"
            else:
                self.restoring=False
        self.levels={k:v for k,v in groups.items() if k in GROUPS and type(v) is int and 0<=v<=4
                     and self.source["mask"] & (1<<GROUPS.index(k))}
        if self.locked:
            self.levels={}
        return dict(mode="live", tick=self.last, state=state, level=groups.get("ShadowGroup"),
                    metrics=obj.get("metrics"), locked=self.locked)
