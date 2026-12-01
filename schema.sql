-- Staff Attendance app — Supabase schema.
-- NOTE: the app also creates these tables automatically on first start,
-- so running this file is optional. It is here for reference / manual setup.

CREATE TABLE IF NOT EXISTS users (
  id SERIAL PRIMARY KEY,
  username TEXT UNIQUE NOT NULL,
  name TEXT NOT NULL,
  pin_hash TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'staff',
  active INTEGER NOT NULL DEFAULT 1,
  push_sub TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS attendance (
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
);

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT
);
