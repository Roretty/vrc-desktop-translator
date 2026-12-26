"""Small per-process LRU backed by a bounded, shared SQLite/WAL cache.

Only a SHA-256 key and the resulting translation are persisted, not the source.
The epoch makes GUI clears visible to the inference process and HTTP threads.
"""
from collections import OrderedDict
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time


def cache_key(*parts):
    return hashlib.sha256(json.dumps(parts,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


class TranslationCache:
    def __init__(self,path,max_mb=64,ttl=2592000,memory_entries=1024):
        self.path=Path(path); self.max_bytes=int(max_mb)*1024*1024; self.ttl=ttl
        self.memory_entries=memory_entries; self.memory=OrderedDict(); self.lock=threading.RLock(); self.epoch=-1
        self.memory_bytes=0; self.memory_budget=min(self.max_bytes,8*1024*1024)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connection() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS entries (key TEXT PRIMARY KEY,value TEXT NOT NULL,expires REAL NOT NULL,used REAL NOT NULL,bytes INTEGER NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS metadata (id INTEGER PRIMARY KEY,epoch INTEGER NOT NULL)')
            db.execute('INSERT OR IGNORE INTO metadata VALUES (1,0)')
            db.execute('DELETE FROM entries WHERE expires<=?',(time.time(),))
            total=db.execute('SELECT COALESCE(SUM(bytes),0) FROM entries').fetchone()[0]
            trimmed=False
            while total>self.max_bytes:
                rows=db.execute('SELECT key,bytes FROM entries ORDER BY used LIMIT 64').fetchall()
                for key,size in rows:
                    db.execute('DELETE FROM entries WHERE key=?',(key,)); total-=size; trimmed=True
                    if total<=self.max_bytes: break
            if trimmed: db.execute('UPDATE metadata SET epoch=epoch+1 WHERE id=1')
        if self.path.stat().st_size>self.max_bytes+2*1024*1024:
            db=sqlite3.connect(self.path,timeout=2)
            try: db.execute('VACUUM')
            finally: db.close()

    @contextmanager
    def connection(self):
        db=sqlite3.connect(self.path,timeout=2)
        try:
            db.execute('PRAGMA busy_timeout=2000'); db.execute('PRAGMA journal_size_limit=1048576')
            db.execute('PRAGMA wal_autocheckpoint=128')
            with db: yield db
        finally: db.close()

    def _sync(self,db):
        epoch=db.execute('SELECT epoch FROM metadata WHERE id=1').fetchone()[0]
        if epoch!=self.epoch: self.memory.clear(); self.memory_bytes=0; self.epoch=epoch

    def get(self,key):
        now=time.time()
        with self.lock,self.connection() as db:
            self._sync(db)
            item=self.memory.get(key)
            if item and item[1]>now:
                self.memory.move_to_end(key); return item[0]
            row=db.execute('SELECT value,expires FROM entries WHERE key=? AND expires>?',(key,now)).fetchone()
            if not row: self._forget(key); return None
            db.execute('UPDATE entries SET used=? WHERE key=?',(now,key)); self._remember(key,*row)
            return row[0]

    def _remember(self,key,value,expires):
        self._forget(key)
        size=len(value.encode('utf-8'))+len(key)+128
        if size>self.memory_budget: return
        self.memory[key]=(value,expires); self.memory.move_to_end(key)
        self.memory_bytes+=size
        while len(self.memory)>self.memory_entries or self.memory_bytes>self.memory_budget:
            self._forget(next(iter(self.memory)))

    def _forget(self,key):
        item=self.memory.pop(key,None)
        if item: self.memory_bytes-=len(item[0].encode('utf-8'))+len(key)+128

    def put(self,key,value,ttl=None):
        size=len(value.encode('utf-8'))+len(key)+128
        if size>self.max_bytes: return
        now=time.time(); expires=now+(self.ttl if ttl is None else min(ttl,self.ttl))
        with self.lock,self.connection() as db:
            self._sync(db)
            db.execute('DELETE FROM entries WHERE expires<=?',(now,))
            db.execute('INSERT OR REPLACE INTO entries VALUES (?,?,?,?,?)',(key,value,expires,now,size))
            total=db.execute('SELECT COALESCE(SUM(bytes),0) FROM entries').fetchone()[0]
            while total>self.max_bytes:
                rows=db.execute('SELECT key,bytes FROM entries ORDER BY used LIMIT 64').fetchall()
                for old,amount in rows:
                    db.execute('DELETE FROM entries WHERE key=?',(old,)); self._forget(old); total-=amount
                    if total<=self.max_bytes: break
            self._remember(key,value,expires)

    def clear(self):
        with self.lock,self.connection() as db:
            db.execute('DELETE FROM entries'); db.execute('UPDATE metadata SET epoch=epoch+1 WHERE id=1')
            self.memory.clear(); self.memory_bytes=0; self.epoch=-1
        with self.connection() as db:
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        # Reclaim the former high-water mark, rather than just emptying rows.
        db=sqlite3.connect(self.path,timeout=2)
        try: db.execute('VACUUM')
        finally: db.close()

    def stats(self):
        with self.connection() as db:
            count,size=db.execute('SELECT COUNT(*),COALESCE(SUM(bytes),0) FROM entries WHERE expires>?',(time.time(),)).fetchone()
        return {'entries':count,'bytes':size}
