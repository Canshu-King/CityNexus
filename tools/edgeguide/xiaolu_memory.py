"""Optional per-browser local memory. No coordinates, tool handles or reasoning.
Private Journey-bound turns are deliberately not written or reloaded.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

from xiaolu_agent import state, clean_history

RETENTION=30*86400

class Memory:
    def __init__(self,path=None):
        base=Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local"/"share")
        self.path=Path(path or base/"CityNexus-EdgeGuide"/"xiaolu-memory.sqlite3")
        self.lock=threading.RLock()

    def _open(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        db=sqlite3.connect(self.path,timeout=3)
        db.execute("CREATE TABLE IF NOT EXISTS memory (owner TEXT PRIMARY KEY, updated REAL NOT NULL, payload TEXT NOT NULL)")
        db.execute("DELETE FROM memory WHERE updated < ?",(time.time()-RETENTION,))
        return db

    @staticmethod
    def _key(owner):
        return hashlib.sha256(("xiaolu-r47:"+owner).encode()).hexdigest()

    def load(self,owner):
        if not self.path.is_file():return None
        with self.lock, closing(self._open()) as db, db:
            row=db.execute("SELECT payload FROM memory WHERE owner=?",(self._key(owner),)).fetchone()
        if not row:return None
        data=json.loads(row[0])
        s=state()
        s["history"]=clean_history(data)
        facts=data.get("facts",{})
        s["facts"]={k:v for k,v in facts.items() if isinstance(k,str) and isinstance(v,str)} if isinstance(facts,dict) else {}
        return s,data.get("preferred_mode")

    def save(self,owner,s,preferred=None):
        # Deliberately serialize only text history and explicitly supplied facts.
        # Transient tasks/coordinates/POI keys/model/tool logs never go into SQLite.
        data={"history":clean_history(s),"facts":dict(list(s.get("facts",{}).items())[:12]),
              "preferred_mode":preferred}
        raw=json.dumps(data,ensure_ascii=False)
        if len(raw)>50000:raise ValueError("memory too large")
        with self.lock, closing(self._open()) as db, db:
            db.execute("INSERT OR REPLACE INTO memory(owner,updated,payload) VALUES(?,?,?)",
                       (self._key(owner),time.time(),raw))

    def clear(self,owner):
        if not self.path.is_file():return
        with self.lock, closing(self._open()) as db, db:
            db.execute("DELETE FROM memory WHERE owner=?",(self._key(owner),))
