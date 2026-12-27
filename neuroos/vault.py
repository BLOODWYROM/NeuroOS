"""Authenticated encryption for provider credentials using an operator-held key.

The key is separate from SQLite, never delivered to a browser or model. A key
backup is required; replacing it makes existing credentials unreadable.
"""
import json
import os
import re
import sqlite3
from pathlib import Path
from contextlib import contextmanager
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag

def create_key(path):
    path=Path(path)
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(AESGCM.generate_key(bit_length=256));f.flush();os.fsync(f.fileno())

class Vault:
    def __init__(self,directory,key_path):
        path=Path(key_path)
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,"rb") as f:
            if os.fstat(f.fileno()).st_mode&0o077:raise ValueError("Vault key must be private (chmod 600)")
            key=f.read(33)
        if len(key)!=32:raise ValueError("Invalid vault key")
        self.cipher=AESGCM(key)
        self.path=Path(directory)/"vault.sqlite3";self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        fd=os.open(self.path,os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS secrets(name TEXT PRIMARY KEY,nonce BLOB NOT NULL,ciphertext BLOB NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS consent_epochs(name TEXT PRIMARY KEY, epoch INTEGER NOT NULL)")
    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=10)
        try:
            with db:yield db
        finally:db.close()
    def _aad(self,name):
        if not isinstance(name,str) or not re.fullmatch(r"[a-z0-9_-]{1,64}",name):raise ValueError("Invalid vault key name")
        return ("floki:v1:"+name).encode()
    def save(self,name,value):
        data=json.dumps(value,allow_nan=False).encode()
        if len(data)>32_000:raise ValueError("Credential record too large")
        nonce=os.urandom(12);ciphertext=self.cipher.encrypt(nonce,data,self._aad(name))
        with self.connect() as db:
            db.execute("INSERT INTO secrets VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET nonce=excluded.nonce,ciphertext=excluded.ciphertext",(name,nonce,ciphertext))
    def read(self,name):
        aad=self._aad(name)
        with self.connect() as db:
            row=db.execute("SELECT nonce,ciphertext FROM secrets WHERE name=?",(name,)).fetchone()
        if not row:return None
        try:return json.loads(self.cipher.decrypt(row[0],row[1],aad))
        except InvalidTag as exc:raise ValueError("Encrypted credential cannot be opened") from exc
    def pop(self,name):
        aad=self._aad(name)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT nonce,ciphertext FROM secrets WHERE name=?",(name,)).fetchone()
            if not row:return None
            value=json.loads(self.cipher.decrypt(row[0],row[1],aad))
            db.execute("DELETE FROM secrets WHERE name=?",(name,))
            return value
    def replace_if_current(self,name,old,value):
        aad=self._aad(name);data=json.dumps(value,allow_nan=False).encode()
        if len(data)>32_000:raise ValueError("Credential record too large")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT nonce,ciphertext FROM secrets WHERE name=?",(name,)).fetchone()
            if not row or json.loads(self.cipher.decrypt(row[0],row[1],aad))!=old:return False
            nonce=os.urandom(12);db.execute("UPDATE secrets SET nonce=?,ciphertext=? WHERE name=?",(nonce,self.cipher.encrypt(nonce,data,aad),name))
            return True
    def delete(self,name):
        self._aad(name)
        with self.connect() as db:db.execute("DELETE FROM secrets WHERE name=?",(name,))
    def names(self):
        with self.connect() as db:return [r[0] for r in db.execute("SELECT name FROM secrets ORDER BY name")]

    def consent_epoch(self, name):
        self._aad(name)
        with self.connect() as db:
            row = db.execute("SELECT epoch FROM consent_epochs WHERE name=?", (name,)).fetchone()
            return row[0] if row else 0

    def change_consent(self, name, *, expected_epoch=None, expected_id=None, value=None):
        """Serialize consent completion and removal across dashboard processes."""
        aad = self._aad(name)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT epoch FROM consent_epochs WHERE name=?", (name,)).fetchone()
            epoch = row[0] if row else 0
            if expected_epoch is not None and expected_epoch != epoch:
                raise ValueError("Authorization changed. Start a new connection.")
            old = db.execute("SELECT nonce,ciphertext FROM secrets WHERE name=?", (name,)).fetchone()
            record = json.loads(self.cipher.decrypt(old[0],old[1],aad)) if old else None
            if expected_id is not None and (not record or record.get("connection_id") != expected_id):
                raise ValueError("Connection changed. Refresh before disconnecting.")
            if value is None:
                db.execute("DELETE FROM secrets WHERE name=?", (name,))
            else:
                data = json.dumps(value, allow_nan=False).encode()
                if len(data) > 32000:
                    raise ValueError("Credential record too large")
                nonce = os.urandom(12)
                db.execute("INSERT OR REPLACE INTO secrets VALUES(?,?,?)",
                           (name,nonce,self.cipher.encrypt(nonce,data,aad)))
            db.execute("INSERT OR REPLACE INTO consent_epochs VALUES(?,?)", (name,epoch+1))
            return record
