"""
Manifest — the ledger of "what exists, where, made under which spec".
Design doc Step 0: マニフェスト(JSON). Implemented as SQLite for queryability;
the manifest can still be exported to JSON at any time (see /api/manifest).
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    spec_json   TEXT NOT NULL,
    created_at  REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS characters (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id      INTEGER NOT NULL,
    name            TEXT NOT NULL,
    canonical_path  TEXT,                 -- 正典 reference image (Step 2.5)
    identity_json   TEXT NOT NULL,        -- locked identity descriptor
    created_at      REAL NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id)
);

CREATE TABLE IF NOT EXISTS equipment (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id  INTEGER NOT NULL,
    slot        TEXT NOT NULL,            -- weapon|armor|helmet|hair|cape
    name        TEXT NOT NULL,
    category    TEXT,                     -- weapon category id (for slot=weapon)
    color       TEXT,                     -- hex tint
    created_at  REAL NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id)
);

CREATE TABLE IF NOT EXISTS generations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id      INTEGER NOT NULL,
    character_id    INTEGER NOT NULL,
    step            TEXT NOT NULL,        -- base|equipped|anim
    direction       TEXT NOT NULL,
    anim            TEXT NOT NULL,        -- IDLE/WALK/... or 'STATIC'
    frame           INTEGER NOT NULL,
    equip_set_json  TEXT NOT NULL,        -- list of equipment ids
    adapter         TEXT NOT NULL,        -- mock|openai|manual
    params_json     TEXT NOT NULL,        -- seed + adapter params (reproducibility)
    output_path     TEXT,
    status          TEXT NOT NULL,        -- pending|approved|rejected|awaiting_upload
    retry_of        INTEGER,              -- generation id this supersedes
    note            TEXT,
    created_at      REAL NOT NULL,
    FOREIGN KEY (project_id) REFERENCES projects(id),
    FOREIGN KEY (character_id) REFERENCES characters(id)
);
"""


class DB:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    # -- low level ----------------------------------------------------------
    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        cur = self._conn.execute(sql, args)
        self._conn.commit()
        return cur

    def _rows(self, sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
        return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

    def _row(self, sql: str, args: tuple = ()) -> Optional[Dict[str, Any]]:
        r = self._conn.execute(sql, args).fetchone()
        return dict(r) if r else None

    # -- projects -----------------------------------------------------------
    def create_project(self, name: str, spec: dict) -> int:
        cur = self._exec(
            "INSERT INTO projects(name, spec_json, created_at) VALUES (?,?,?)",
            (name, json.dumps(spec), time.time()),
        )
        return cur.lastrowid

    def get_project(self, pid: int) -> Optional[Dict[str, Any]]:
        r = self._row("SELECT * FROM projects WHERE id=?", (pid,))
        if r:
            r["spec"] = json.loads(r.pop("spec_json"))
        return r

    def list_projects(self) -> List[Dict[str, Any]]:
        out = self._rows("SELECT * FROM projects ORDER BY id")
        for r in out:
            r["spec"] = json.loads(r.pop("spec_json"))
        return out

    def update_project_spec(self, pid: int, spec: dict) -> None:
        self._exec("UPDATE projects SET spec_json=? WHERE id=?",
                   (json.dumps(spec), pid))

    # -- characters ---------------------------------------------------------
    def create_character(self, project_id: int, name: str, identity: dict,
                         canonical_path: Optional[str] = None) -> int:
        cur = self._exec(
            "INSERT INTO characters(project_id,name,canonical_path,identity_json,created_at)"
            " VALUES (?,?,?,?,?)",
            (project_id, name, canonical_path, json.dumps(identity), time.time()),
        )
        return cur.lastrowid

    def get_character(self, cid: int) -> Optional[Dict[str, Any]]:
        r = self._row("SELECT * FROM characters WHERE id=?", (cid,))
        if r:
            r["identity"] = json.loads(r.pop("identity_json"))
        return r

    def list_characters(self, project_id: int) -> List[Dict[str, Any]]:
        out = self._rows("SELECT * FROM characters WHERE project_id=? ORDER BY id",
                         (project_id,))
        for r in out:
            r["identity"] = json.loads(r.pop("identity_json"))
        return out

    def set_canonical(self, cid: int, path: str, identity: dict) -> None:
        self._exec("UPDATE characters SET canonical_path=?, identity_json=? WHERE id=?",
                   (path, json.dumps(identity), cid))

    # -- equipment ----------------------------------------------------------
    def create_equipment(self, project_id: int, slot: str, name: str,
                         category: Optional[str], color: Optional[str]) -> int:
        cur = self._exec(
            "INSERT INTO equipment(project_id,slot,name,category,color,created_at)"
            " VALUES (?,?,?,?,?,?)",
            (project_id, slot, name, category, color, time.time()),
        )
        return cur.lastrowid

    def list_equipment(self, project_id: int) -> List[Dict[str, Any]]:
        return self._rows("SELECT * FROM equipment WHERE project_id=? ORDER BY id",
                          (project_id,))

    def get_equipment(self, eid: int) -> Optional[Dict[str, Any]]:
        return self._row("SELECT * FROM equipment WHERE id=?", (eid,))

    # -- generations --------------------------------------------------------
    def create_generation(self, **kw) -> int:
        kw.setdefault("created_at", time.time())
        cols = ",".join(kw.keys())
        ph = ",".join("?" for _ in kw)
        cur = self._exec(f"INSERT INTO generations({cols}) VALUES ({ph})",
                         tuple(kw.values()))
        return cur.lastrowid

    def get_generation(self, gid: int) -> Optional[Dict[str, Any]]:
        return self._row("SELECT * FROM generations WHERE id=?", (gid,))

    def update_generation(self, gid: int, **kw) -> None:
        sets = ",".join(f"{k}=?" for k in kw)
        self._exec(f"UPDATE generations SET {sets} WHERE id=?",
                   tuple(kw.values()) + (gid,))

    def list_generations(self, project_id: int,
                         character_id: Optional[int] = None,
                         status: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM generations WHERE project_id=?"
        args: list = [project_id]
        if character_id is not None:
            sql += " AND character_id=?"
            args.append(character_id)
        if status is not None:
            sql += " AND status=?"
            args.append(status)
        sql += " ORDER BY id"
        return self._rows(sql, tuple(args))

    def close(self) -> None:
        self._conn.close()
