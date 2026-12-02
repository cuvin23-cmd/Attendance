"""Staff Attendance - server (Flask + Postgres on Supabase, free).

Staff mark "In office today" by scanning the office QR code (a fresh
code every day, shown on the admin's screen; a 6-digit code can be typed
instead if the camera fails) or "On leave today", from a phone web app
that installs to the home screen on Android and iPhone. The admin
(owner) sees everyone on one dashboard. A 9:30 AM reminder push is sent
to staff who have not marked yet, triggered by POST /api/remind with
the remind secret.
"""
import calendar
import csv
import hashlib
import hmac
import io
import json
import math
import os
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import (Flask, request, jsonify, session, send_file, Response)

import db

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-change-me")
app.permanent_session_lifetime = timedelta(days=30)

BASE = os.path.dirname(os.path.abspath(__file__))
db.init_db()


# ------------------------------------------------------------------ helpers
def me():
    uid = session.get("uid")
    return db.get_user(uid) if uid else None


def login_required(f):
    @wraps(f)
    def w(*a, **kw):
        if not me():
            return jsonify({"error": "login"}), 401
        return f(*a, **kw)
    return w


def admin_required(f):
    @wraps(f)
    def w(*a, **kw):
        u = me()
        if not u:
            return jsonify({"error": "login"}), 401
        if u["role"] != "admin":
            return jsonify({"error": "admin only"}), 403
        return f(*a, **kw)
    return w


def haversine_m(lat1, lng1, lat2, lng2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def body():
    return request.get_json(silent=True) or {}


# ------------------------------------------------------------------ static
@app.route("/")
def index():
    resp = send_file(os.path.join(BASE, "index.html"))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/sw.js")
def service_worker():
    js = """
self.addEventListener('push', function(e) {
  var d = {};
  try { d = e.data.json(); } catch (_) {}
  var title = d.title || 'Attendance reminder';
  var opts = {
    body: d.body || 'Please mark your attendance for today.',
    icon: '/icon-192.png',
    badge: '/icon-192.png',
    data: { url: '/' }
  };
  e.waitUntil(self.registration.showNotification(title, opts));
});
self.addEventListener('notificationclick', function(e) {
  e.notification.close();
  e.waitUntil(clients.openWindow('/'));
});
"""
    return Response(js, mimetype="application/javascript",
                    headers={"Cache-Control": "no-store"})


@app.route("/manifest.json")
def manifest():
    return jsonify({
        "name": "Office Attendance",
        "short_name": "Attendance",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#14532d",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
        ],
    })


@app.route("/icon-192.png")
def icon192():
    return send_file(os.path.join(BASE, "icon-192.png"), mimetype="image/png")


@app.route("/icon-512.png")
def icon512():
    return send_file(os.path.join(BASE, "icon-512.png"), mimetype="image/png")


@app.route("/api/health")
def health():
    return jsonify({"ok": True, "users": db.user_count()})


# ------------------------------------------------------------------ auth
@app.route("/api/setup-state")
def setup_state():
    return jsonify({"needsSetup": db.user_count() == 0,
                    "officeSet": db.office() is not None})


@app.route("/api/setup-admin", methods=["POST"])
def setup_admin():
    if db.user_count() > 0:
        return jsonify({"error": "setup already done"}), 400
    b = body()
    username = (b.get("username") or "admin").strip()
    name = (b.get("name") or "Admin").strip()
    pin = str(b.get("pin") or "")
    if len(pin) < 4:
        return jsonify({"error": "PIN must be at least 4 digits"}), 400
    db.create_user(username, name, pin, role="admin")
    return jsonify({"ok": True})


@app.route("/api/login", methods=["POST"])
def login():
    b = body()
    u = db.get_user_by_username(b.get("username") or "")
    if not u or not db.check_pin(u, b.get("pin") or ""):
        return jsonify({"error": "Wrong username or PIN"}), 401
    if not u["active"]:
        return jsonify({"error": "This account is disabled. Ask the admin."}), 403
    session.permanent = True
    session["uid"] = u["id"]
    return jsonify({"user": db.public_user(u)})


@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"ok": True})


@app.route("/api/me")
@login_required
def api_me():
    u = me()
    today = db.today_str()
    return jsonify({
        "user": db.public_user(u),
        "today": today,
        "mark": db.public_mark(db.get_mark(u["id"], today)),
        "officeSet": db.office() is not None,
        "isWorkday": db.now_ist().weekday() in db.workdays(),
    })


# ------------------------------------------------------------------ marking
def _daily_qr(day):
    """Today's office QR payload + 6-digit fallback code, derived from a
    server-only secret and the date — changes every day, cannot be
    guessed or reused tomorrow."""
    secret = db.get_setting("qr_secret") or ""
    digest = hmac.new(secret.encode(), ("qr:" + day).encode(),
                      hashlib.sha256).hexdigest()
    token = digest[:20]
    code = "%06d" % (int(digest[20:32], 16) % 1000000)
    return "ATTQR:" + token, code


def _qr_ok(b):
    payload, code = _daily_qr(db.today_str())
    given_qr = (b.get("qr") or "").strip()
    given_code = (b.get("code") or "").strip()
    if given_qr:
        return secrets.compare_digest(given_qr, payload)
    if given_code:
        return secrets.compare_digest(given_code, code)
    return False


@app.route("/api/admin/qr")
def admin_qr():
    """Today's QR for the admin's Today tab and for 'display' accounts
    (a phone/TV at the office that only shows the QR, nothing else)."""
    u = me()
    if not u:
        return jsonify({"error": "login"}), 401
    if u["role"] not in ("admin", "display"):
        return jsonify({"error": "admin or display only"}), 403
    today = db.today_str()
    payload, code = _daily_qr(today)
    return jsonify({"date": today, "payload": payload, "code": code})


@app.route("/api/mark", methods=["POST"])
@login_required
def api_mark():
    u = me()
    if u["role"] == "display":
        return jsonify({"error": "This is a QR display account — it "
                                 "cannot mark attendance."}), 403
    b = body()
    status = b.get("status")
    today = db.today_str()
    if status == "leave":
        reason = (b.get("reason") or "").strip()
        if not reason:
            return jsonify({"error": "Please give a reason for the leave."}), 400
        m = db.mark(u["id"], today, "leave", leave_reason=reason[:300])
        return jsonify({"ok": True, "mark": db.public_mark(m)})
    if status == "exit":
        cur = db.get_mark(u["id"], today)
        if not cur or cur["status"] != "present":
            return jsonify({"error": "You can mark exit only after marking "
                                     "in office for today."}), 400
        if not _qr_ok(b):
            return jsonify({"error": "That is not today's office QR code. "
                                     "Scan the code shown at the office "
                                     "today, or type today's 6-digit code."}), 400
        m = db.set_exit(u["id"], today)
        return jsonify({"ok": True, "mark": db.public_mark(m)})
    if status == "present":
        if not _qr_ok(b):
            return jsonify({"error": "That is not today's office QR code. "
                                     "Scan the code shown at the office "
                                     "today, or type today's 6-digit code."}), 400
        m = db.mark(u["id"], today, "present")
        return jsonify({"ok": True, "mark": db.public_mark(m)})
    return jsonify({"error": "status must be 'present', 'leave' or 'exit'"}), 400


def _fmt_dist(m):
    return "%d m" % m if m < 1000 else "%.1f km" % (m / 1000.0)


@app.route("/api/my-history")
@login_required
def my_history():
    u = me()
    month = request.args.get("month") or db.today_str()[:7]
    rows = db.marks_for_month(u["id"], month)
    return jsonify({"month": month,
                    "marks": [db.public_mark(r) for r in rows]})


# ------------------------------------------------------------------ push
def _vapid():
    """Return (public_key_b64, private_pem) generating + storing on first use."""
    pub, priv = db.get_setting("vapid_public"), db.get_setting("vapid_private")
    if pub and priv:
        return pub, priv
    from py_vapid import Vapid
    from cryptography.hazmat.primitives.serialization import (
        Encoding, PublicFormat)
    import base64
    v = Vapid()
    v.generate_keys()
    priv = v.private_pem().decode()
    raw = v.public_key.public_bytes(Encoding.X962,
                                    PublicFormat.UncompressedPoint)
    pub = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    db.set_setting("vapid_public", pub)
    db.set_setting("vapid_private", priv)
    return pub, priv


@app.route("/api/push/key")
@login_required
def push_key():
    try:
        pub, _ = _vapid()
        return jsonify({"key": pub})
    except Exception:
        return jsonify({"error": "push not available on server"}), 503


@app.route("/api/push/subscribe", methods=["POST"])
@login_required
def push_subscribe():
    u = me()
    sub = body().get("subscription")
    if not sub:
        return jsonify({"error": "no subscription"}), 400
    db.set_push_sub(u["id"], json.dumps(sub))
    return jsonify({"ok": True})


@app.route("/api/remind", methods=["POST"])
def remind():
    """9:30 AM trigger: push staff who have not marked yet today."""
    secret = (body().get("secret") or request.headers.get("X-Remind-Secret")
              or "")
    expected = db.get_setting("remind_secret") or ""
    if not expected or not secrets.compare_digest(secret, expected):
        return jsonify({"error": "bad secret"}), 403
    today = db.today_str()
    if db.now_ist().weekday() not in db.workdays():
        return jsonify({"ok": True, "sent": 0, "note": "not a working day"})
    marks = db.marks_for_day(today)
    try:
        _, priv = _vapid()
        from pywebpush import webpush, WebPushException
    except Exception:
        return jsonify({"error": "push not available on server"}), 503
    sent = skipped = 0
    for u in db.list_users():
        if u["role"] != "staff" or not u["active"] or u["id"] in marks:
            continue
        full = db.get_user(u["id"])
        if not full or not full.get("push_sub"):
            skipped += 1
            continue
        try:
            webpush(
                subscription_info=json.loads(full["push_sub"]),
                data=json.dumps({
                    "title": "Attendance reminder",
                    "body": "Good morning %s — please mark your attendance "
                            "for today." % full["name"].split(" ")[0]}),
                vapid_private_key=priv,
                vapid_claims={"sub": "mailto:admin@example.com"})
            sent += 1
        except WebPushException as e:
            if e.response is not None and e.response.status_code in (404, 410):
                db.set_push_sub(u["id"], None)
            skipped += 1
        except Exception:
            skipped += 1
    return jsonify({"ok": True, "sent": sent, "skipped": skipped})


# ------------------------------------------------------------------ admin
@app.route("/api/admin/today")
@admin_required
def admin_today():
    day = request.args.get("date") or db.today_str()
    marks = db.marks_for_day(day)
    rows = []
    for u in db.list_users():
        m = marks.get(u["id"])
        rows.append({"user": u, "mark": db.public_mark(m)})
    return jsonify({"date": day, "rows": rows,
                    "office": db.office(),
                    "isWorkday": datetime.strptime(day, "%Y-%m-%d").weekday()
                    in db.workdays()})


@app.route("/api/admin/summary")
@admin_required
def admin_summary():
    month = request.args.get("month") or db.today_str()[:7]
    year, mon = int(month[:4]), int(month[5:7])
    ndays = calendar.monthrange(year, mon)[1]
    today = db.today_str()
    wd = db.workdays()
    elapsed_workdays = 0
    for d in range(1, ndays + 1):
        ds = "%04d-%02d-%02d" % (year, mon, d)
        if ds > today:
            break
        if datetime(year, mon, d).weekday() in wd:
            elapsed_workdays += 1
    marks = db.all_marks_for_month(month)
    by_user = {}
    for m in marks:
        by_user.setdefault(m["user_id"], []).append(m)
    rows = []
    for u in db.list_users():
        if u["role"] != "staff":
            continue
        ms = by_user.get(u["id"], [])
        present = sum(1 for m in ms if m["status"] == "present")
        leave = sum(1 for m in ms if m["status"] == "leave")
        absent = max(0, elapsed_workdays - present - leave)
        pct = round(100.0 * present / elapsed_workdays) if elapsed_workdays else 0
        rows.append({"user": u, "present": present, "leave": leave,
                     "absent": absent, "pct": pct})
    return jsonify({"month": month, "workdaysElapsed": elapsed_workdays,
                    "rows": rows})


MAX_ADMINS = 4


def _fmt_time(iso):
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).strftime("%I:%M %p")
    except ValueError:
        return ""


def _report_rows(month, user_id=None):
    """One row per staff member per day (up to today): date, status,
    entry time, exit time, leave reason — absent on unmarked workdays."""
    year, mon = int(month[:4]), int(month[5:7])
    ndays = calendar.monthrange(year, mon)[1]
    today = db.today_str()
    wd = db.workdays()
    marks = db.all_marks_for_month(month)
    by_key = {(m["user_id"], m["day"]): m for m in marks}
    staff = [u for u in db.list_users()
             if u["role"] == "staff"
             and (user_id is None or u["id"] == int(user_id))]
    rows = []
    for u in staff:
        for d in range(1, ndays + 1):
            ds = "%04d-%02d-%02d" % (year, mon, d)
            if ds > today:
                break
            m = by_key.get((u["id"], ds))
            if m:
                rows.append({
                    "date": ds, "name": u["name"], "username": u["username"],
                    "status": m["status"],
                    "entry": _fmt_time(m["marked_at"]),
                    "exit": _fmt_time(m.get("exit_at")),
                    "reason": m.get("leave_reason") or "",
                    "distance_m": m["distance_m"],
                    "marked_by": m["marked_by"]})
            elif datetime(year, mon, d).weekday() in wd:
                rows.append({
                    "date": ds, "name": u["name"], "username": u["username"],
                    "status": "absent", "entry": "", "exit": "",
                    "reason": "", "distance_m": None, "marked_by": ""})
    rows.sort(key=lambda r: (r["date"], r["name"].lower()))
    return rows


@app.route("/api/admin/report")
@admin_required
def admin_report():
    month = request.args.get("month") or db.today_str()[:7]
    rows = _report_rows(month, request.args.get("user_id") or None)
    counts = {"present": 0, "leave": 0, "absent": 0}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    staff = [u for u in db.list_users() if u["role"] == "staff"]
    return jsonify({"month": month, "rows": rows, "counts": counts,
                    "staff": staff})


@app.route("/api/admin/report.csv")
@admin_required
def admin_report_csv():
    month = request.args.get("month") or db.today_str()[:7]
    rows = _report_rows(month, request.args.get("user_id") or None)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Name", "Username", "Status", "Entry time",
                "Exit time", "Leave reason", "Distance from office (m)",
                "Marked by"])
    for r in rows:
        w.writerow([r["date"], r["name"], r["username"],
                    {"present": "Present", "leave": "Leave",
                     "absent": "Absent"}[r["status"]],
                    r["entry"], r["exit"], r["reason"],
                    "" if r["distance_m"] is None else r["distance_m"],
                    r["marked_by"]])
    return Response(buf.getvalue(), mimetype="text/csv", headers={
        "Content-Disposition": "attachment; filename=attendance-%s.csv"
                               % month})


@app.route("/api/admin/users", methods=["POST"])
@admin_required
def admin_add_user():
    b = body()
    username = (b.get("username") or "").strip()
    name = (b.get("name") or "").strip()
    pin = str(b.get("pin") or "")
    role = b.get("role") if b.get("role") in ("admin", "staff", "display") \
        else "staff"
    if not username or not name or len(pin) < 4:
        return jsonify({"error": "Name, username and a 4+ digit PIN are "
                                 "required"}), 400
    if db.get_user_by_username(username):
        return jsonify({"error": "That username is already taken"}), 400
    if role == "admin" and db.admin_count() >= MAX_ADMINS:
        return jsonify({"error": "Maximum %d admin accounts allowed"
                                 % MAX_ADMINS}), 400
    db.create_user(username, name, pin, role=role)
    return jsonify({"ok": True, "users": db.list_users()})


@app.route("/api/admin/users/<int:uid>/toggle", methods=["POST"])
@admin_required
def admin_toggle_user(uid):
    target = db.get_user(uid)
    if not target:
        return jsonify({"error": "no such user"}), 404
    if uid == me()["id"] and target["active"]:
        return jsonify({"error": "You cannot disable your own account"}), 400
    db.set_user_active(uid, not target["active"])
    return jsonify({"ok": True, "users": db.list_users()})


@app.route("/api/admin/users/<int:uid>/pin", methods=["POST"])
@admin_required
def admin_reset_pin(uid):
    pin = str(body().get("pin") or "")
    if len(pin) < 4:
        return jsonify({"error": "PIN must be at least 4 digits"}), 400
    db.set_user_pin(uid, pin)
    return jsonify({"ok": True})


@app.route("/api/admin/mark-for", methods=["POST"])
@admin_required
def admin_mark_for():
    b = body()
    uid = b.get("user_id")
    day = b.get("date") or db.today_str()
    status = b.get("status")
    if status not in ("present", "leave") or not uid:
        return jsonify({"error": "user_id and status required"}), 400
    reason = (b.get("reason") or "").strip()[:300] or None
    m = db.mark(int(uid), day, status, marked_by="admin",
                leave_reason=reason if status == "leave" else None)
    return jsonify({"ok": True, "mark": db.public_mark(m)})


@app.route("/api/admin/settings")
@admin_required
def admin_get_settings():
    return jsonify({
        "office": db.office(),
        "radius_m": int(db.get_setting("radius_m") or 500),
        "workdays": sorted(db.workdays()),
        "remind_secret": db.get_setting("remind_secret"),
    })


@app.route("/api/admin/settings", methods=["POST"])
@admin_required
def admin_save_settings():
    b = body()
    if b.get("lat") is not None and b.get("lng") is not None:
        db.set_setting("office_lat", str(float(b["lat"])))
        db.set_setting("office_lng", str(float(b["lng"])))
    if b.get("radius_m") is not None:
        r = int(b["radius_m"])
        if r < 50 or r > 5000:
            return jsonify({"error": "Radius must be 50–5000 m"}), 400
        db.set_setting("radius_m", str(r))
    if b.get("workdays") is not None:
        days = sorted({int(x) for x in b["workdays"] if 0 <= int(x) <= 6})
        db.set_setting("workdays", ",".join(str(x) for x in days))
    return jsonify({"ok": True, "office": db.office()})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
