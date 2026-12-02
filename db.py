"""Database layer for the Staff Attendance app.

Production: free Supabase Postgres via DATABASE_URL (same pattern as Rollix).
Local testing: if DATABASE_URL is not set, falls back to a local SQLite file
(attendance-local.db next to this file) so the app can be tried on a laptop.

Tables:
  users      - login accounts (admin + staff), PINs hashed via werkzeug
  attendance - one row per person per day: present (GPS-checked) or leave
  settings   - key/value: office location, radius, working days, secrets
"""
import os
import json
import secrets as _secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from werkzeug.security import generate_password_hash, check_password_hash

IST = ZoneInfo("Asia/Kolkata")
PG = bool(os.environ.get("DATABASE_URL", "").strip())

_pool = None


def now_ist():
    return datetime.now(IST)


def today_str():
    return now_ist().strftime("%Y-%m-%d")


def _get_pool():
    global _pool
    if _pool is None:
        import psycopg2
        from psycopg2 import pool as pgpool
        _pool = pgpool.ThreadedConnectionPool(1, 8, os.environ["DATABASE_URL"])
    return _pool


@contextmanager
def _conn():
    if PG:
        p = _get_pool()
        c = p.getconn()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            p.putconn(c)
    else:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "attendance-local.db")
        c = sqlite3.connect(path)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:
            c.close()


def _q(sql):
    """Translate Postgres %s placeholders for SQLite."""
    return sql if PG else sql.replace("%s", "?")


def _fetchone(cur):
    row = cur.fetchone()
    if row is None:
        return None
    if PG:
        cols = [d[0] for d in cur.description]
        return dict(zip(cols, row))
    return dict(row)


def _fetchall(cur):
    rows = cur.fetchall()
    if PG:
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in rows]
    return [dict(r) for r in rows]


def init_db():
    pg_ddl = [
        """CREATE TABLE IF NOT EXISTS users (
             id SERIAL PRIMARY KEY,
             username TEXT UNIQUE NOT NULL,
             name TEXT NOT NULL,
             pin_hash TEXT NOT NULL,
             role TEXT NOT NULL DEFAULT 'staff',
             active INTEGER NOT NULL DEFAULT 1,
             push_sub TEXT,
             created_at TEXT NOT NULL
           )""",
        """CREATE TABLE IF NOT EXISTS attendance (
             id SERIAL PRIMARY KEY,
             user_id INTEGER NOT NULL REFERENCES users(id),
             day TEXT NOT NULL,
             status TEXT NOT NULL,
             marked_at TEXT NOT NULL,
             exit_at TEXT,
             leave_reason TEXT,
             distance_m INTEGER,
             lat DOUBLE PRECISION,
             lng DOUBLE PRECISION,
             marked_by TEXT NOT NULL DEFAULT 'self',
             UNIQUE (user_id, day)
           )""",
        """CREATE TABLE IF NOT EXISTS settings (
             key TEXT PRIMARY KEY,
             value TEXT
           )""",
    ]
    lite_ddl = [
        """CREATE TABLE IF NOT EXISTS users (
             id INTEGER PRIMARY KEY AUTOINCREMENT,
             username TEXT UNIQUE NOT NULL,
             name TEXT NOT NULL,
             pin_hash TEXT NOT NULL,
             role TEXT NOT NULL DEFAULT 'staff',
             active INTEGER NOT NULL DEFAULT 1,
             push_sub TEXT,
             created_at TEXT NOT NULL
           )""",
        """CREATE TABLE IF NOT EXISTS attendance (
             id INTEGER PRIMARY KEY AUTOINCREMENT,
             user_id INTEGER NOT NULL REFERENCES users(id),
             day TEXT NOT NULL,
             status TEXT NOT NULL,
             marked_at TEXT NOT NULL,
             exit_at TEXT,
             leave_reason TEXT,
             distance_m INTEGER,
             lat REAL,
             lng REAL,
             marked_by TEXT NOT NULL DEFAULT 'self',
             UNIQUE (user_id, day)
           )""",
        """CREATE TABLE IF NOT EXISTS settings (
             key TEXT PRIMARY KEY,
             value TEXT
           )""",
    ]
    with _conn() as c:
        cur = c.cursor()
        for stmt in (pg_ddl if PG else lite_ddl):
            cur.execute(stmt)
        # v1.1 migration: exit time + leave reason on older tables
        if PG:
            cur.execute("ALTER TABLE attendance ADD COLUMN IF NOT EXISTS "
                        "exit_at TEXT")
            cur.execute("ALTER TABLE attendance ADD COLUMN IF NOT EXISTS "
                        "leave_reason TEXT")
        else:
            cur.execute("PRAGMA table_info(attendance)")
            cols = {r[1] for r in cur.fetchall()}
            if "exit_at" not in cols:
                cur.execute("ALTER TABLE attendance ADD COLUMN exit_at TEXT")
            if "leave_reason" not in cols:
                cur.execute("ALTER TABLE attendance ADD COLUMN "
                            "leave_reason TEXT")
    # defaults (only when missing)
    defaults = {
        "radius_m": "500",
        "workdays": "0,1,2,3,4,5",  # Mon-Sat
        "remind_secret": _secrets.token_urlsafe(18),
        "qr_secret": _secrets.token_urlsafe(24),
    }
    for k, v in defaults.items():
        if get_setting(k) is None:
            set_setting(k, v)


# ---------------------------------------------------------------- settings
def get_setting(key):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(_q("SELECT value FROM settings WHERE key = %s"), (key,))
        row = _fetchone(cur)
        return row["value"] if row else None


def set_setting(key, value):
    with _conn() as c:
        cur = c.cursor()
        if PG:
            cur.execute(
                "INSERT INTO settings (key, value) VALUES (%s, %s) "
                "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                (key, value))
        else:
            cur.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, value))


def office():
    lat, lng = get_setting("office_lat"), get_setting("office_lng")
    if lat is None or lng is None:
        return None
    return {"lat": float(lat), "lng": float(lng),
            "radius_m": int(get_setting("radius_m") or 500)}


def workdays():
    raw = get_setting("workdays") or "0,1,2,3,4,5"
    try:
        return set(int(x) for x in raw.split(",") if x.strip() != "")
    except ValueError:
        return {0, 1, 2, 3, 4, 5}


# ---------------------------------------------------------------- users
def user_count():
    with _conn() as c:
        cur = c.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM users")
        return _fetchone(cur)["n"]


def create_user(username, name, pin, role="staff"):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(
            _q("INSERT INTO users (username, name, pin_hash, role, created_at) "
               "VALUES (%s, %s, %s, %s, %s)"),
            (username.strip().lower(), name.strip(),
             generate_password_hash(str(pin)), role, now_ist().isoformat()))
        return cur.lastrowid if not PG else None


def get_user_by_username(username):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(_q("SELECT * FROM users WHERE username = %s"),
                    (username.strip().lower(),))
        return _fetchone(cur)


def get_user(user_id):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(_q("SELECT * FROM users WHERE id = %s"), (user_id,))
        return _fetchone(cur)


def check_pin(user, pin):
    return bool(user) and check_password_hash(user["pin_hash"], str(pin))


def list_users():
    with _conn() as c:
        cur = c.cursor()
        cur.execute("SELECT id, username, name, role, active, "
                    "(push_sub IS NOT NULL) AS has_push FROM users "
                    "ORDER BY active DESC, role DESC, name")
        return _fetchall(cur)


def set_user_active(user_id, active):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(_q("UPDATE users SET active = %s WHERE id = %s"),
                    (1 if active else 0, user_id))


def set_user_pin(user_id, pin):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(_q("UPDATE users SET pin_hash = %s WHERE id = %s"),
                    (generate_password_hash(str(pin)), user_id))


def set_push_sub(user_id, sub_json):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(_q("UPDATE users SET push_sub = %s WHERE id = %s"),
                    (sub_json, user_id))


# ---------------------------------------------------------------- attendance
def mark(user_id, day, status, distance_m=None, lat=None, lng=None,
         marked_by="self", leave_reason=None):
    # A fresh entry/leave mark for the day clears any previous exit time.
    with _conn() as c:
        cur = c.cursor()
        if PG:
            cur.execute(
                "INSERT INTO attendance (user_id, day, status, marked_at, "
                "exit_at, leave_reason, distance_m, lat, lng, marked_by) "
                "VALUES (%s,%s,%s,%s,NULL,%s,%s,%s,%s,%s) "
                "ON CONFLICT (user_id, day) DO UPDATE SET status = EXCLUDED.status, "
                "marked_at = EXCLUDED.marked_at, exit_at = NULL, "
                "leave_reason = EXCLUDED.leave_reason, "
                "distance_m = EXCLUDED.distance_m, "
                "lat = EXCLUDED.lat, lng = EXCLUDED.lng, marked_by = EXCLUDED.marked_by",
                (user_id, day, status, now_ist().isoformat(), leave_reason,
                 distance_m, lat, lng, marked_by))
        else:
            cur.execute(
                "INSERT OR REPLACE INTO attendance (user_id, day, status, "
                "marked_at, exit_at, leave_reason, distance_m, lat, lng, "
                "marked_by) VALUES (?,?,?,?,NULL,?,?,?,?,?)",
                (user_id, day, status, now_ist().isoformat(), leave_reason,
                 distance_m, lat, lng, marked_by))
    return get_mark(user_id, day)


def set_exit(user_id, day):
    """Record (or update) the exit time on today's 'present' mark."""
    with _conn() as c:
        cur = c.cursor()
        cur.execute(
            _q("UPDATE attendance SET exit_at = %s WHERE user_id = %s "
               "AND day = %s AND status = 'present'"),
            (now_ist().isoformat(), user_id, day))
    return get_mark(user_id, day)


def admin_count():
    with _conn() as c:
        cur = c.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM users WHERE role = 'admin'")
        return _fetchone(cur)["n"]


def get_mark(user_id, day):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(_q("SELECT * FROM attendance WHERE user_id = %s AND day = %s"),
                    (user_id, day))
        return _fetchone(cur)


def marks_for_day(day):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(_q("SELECT * FROM attendance WHERE day = %s"), (day,))
        return {r["user_id"]: r for r in _fetchall(cur)}


def marks_for_month(user_id, month_prefix):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(
            _q("SELECT * FROM attendance WHERE user_id = %s AND day LIKE %s "
               "ORDER BY day"),
            (user_id, month_prefix + "%"))
        return _fetchall(cur)


def all_marks_for_month(month_prefix):
    with _conn() as c:
        cur = c.cursor()
        cur.execute(
            _q("SELECT * FROM attendance WHERE day LIKE %s"),
            (month_prefix + "%",))
        return _fetchall(cur)


def public_user(u):
    hp = u.get("has_push")
    if hp is None:
        hp = bool(u.get("push_sub"))
    return {"id": u["id"], "username": u["username"], "name": u["name"],
            "role": u["role"], "active": bool(u["active"]),
            "has_push": bool(hp)}


def public_mark(m):
    if not m:
        return None
    return {"day": m["day"], "status": m["status"],
            "marked_at": m["marked_at"], "exit_at": m.get("exit_at"),
            "leave_reason": m.get("leave_reason"),
            "distance_m": m["distance_m"],
            "marked_by": m["marked_by"]}
