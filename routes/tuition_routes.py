"""DrDemic Tuition API: own accounts (teacher/student), courses, scheduled sessions with a recorded video,
per-student Q&A, assignments and Snippe payments."""
import json, os, re, secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps
import requests
from flask import Blueprint, request, jsonify, send_file, g, make_response, current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature

from config import (SECRET_KEY, SESSION_MAX_AGE, TUITION_MAX_STUDENTS, TUITION_MAX_VIDEO_MB,
                    TUITION_VIDEO_DIR, TUITION_FILE_DIR, TUITION_USE_XACCEL, GOOGLE_CLIENT_ID)
from core.db import get_db
from core.ratelimit import rate_limit
from core.security import hash_password, verify_password
from services.access import normalize_phone, SnippeError
from services import tuition as T
from services import tuition_program as TP
import shutil
from psycopg2.extras import Json

MIN_FREE_BYTES = 1 *1024**3

tuition_bp = Blueprint("tuition", __name__)
_ser = URLSafeTimedSerializer(SECRET_KEY, salt="drdemic-tuition-session")

VIDEO_EXT = {"mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm", "mov": "video/quicktime"}
IMG_EXT = {"png", "jpg", "jpeg", "webp", "gif"}
DOC_EXT = IMG_EXT | {"pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "txt"}
MAX_VIDEO_SECONDS = 40 * 60 + 5


# ── helpers ─────────────────────────────────────────────────
@contextmanager
def db():
    con = get_db(); cur = con.cursor()
    try:
        yield con, cur
    finally:
        cur.close(); con.close()


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(d):
    return d.isoformat() + "Z" if d else None


def _int(v, default=None):
    try: return int(v)
    except (TypeError, ValueError): return default


def _err(msg, code=400):
    return jsonify({"ok": False, "error": msg}), code


def _parse_dt(s):
    try: d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError: return None
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _save_upload(f, exts, max_mb):
    """-> (stored_name, original_name, error). (None, None, None) when no file was sent."""
    if not f or not f.filename:
        return None, None, None
    ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
    if ext not in exts:
        return None, None, "That file type is not allowed"
    name = secrets.token_hex(16) + "." + ext
    path = os.path.join(TUITION_FILE_DIR, name)
    f.save(path)
    if os.path.getsize(path) > max_mb * 1024 * 1024:
        os.remove(path)
        return None, None, f"File must be smaller than {max_mb}MB"
    return name, re.sub(r"[^\w. -]", "_", f.filename)[:120], None


def _send_stored(name, orig=None):
    path = os.path.join(TUITION_FILE_DIR, os.path.basename(name or ""))
    if not name or not os.path.exists(path):
        return _err("File not found", 404)
    resp = send_file(path, download_name=orig or os.path.basename(path))
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _activate_due():
    """A session becomes active the moment the teacher is available AND the start time has arrived."""
    with db() as (con, cur):
        cur.execute("""UPDATE tuition_sessions SET status='active', started_at=NOW() AT TIME ZONE 'utc'
                       WHERE status='scheduled'
                         AND teacher_last_seen > (NOW() AT TIME ZONE 'utc') - INTERVAL '25 seconds'
                         AND scheduled_at <= NOW() AT TIME ZONE 'utc'""")
        con.commit()


# ── auth ────────────────────────────────────────────────────
def _current_user():
    auth = request.headers.get("Authorization", "")
    tok = auth[7:].strip() if auth.startswith("Bearer ") else request.args.get("token")
    if not tok:
        return None
    try:
        d = _ser.loads(tok, max_age=SESSION_MAX_AGE)
    except BadSignature:
        return None
    with db() as (con, cur):
        cur.execute("SELECT id,username,role,full_name,token_version,must_change_password FROM tuition_users WHERE id=%s",
                    (d.get("uid"),))
        r = cur.fetchone()
    if not r or r[4] != d.get("tv"):
        return None
    return {"id": r[0], "username": r[1], "role": r[2], "full_name": r[3], "must_change": bool(r[5])}


def need_user(*roles):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            u = _current_user()
            if not u:
                return _err("Please sign in", 401)
            if roles and u["role"] not in roles:
                return _err("Forbidden", 403)
            g.tu = u
            return f(*a, **k)
        return w
    return deco


def _token_reply(uid, username, role, full_name, must_change, tv):
    return jsonify({"ok": True, "token": _ser.dumps({"uid": uid, "tv": tv}), "username": username, "role": role,
                    "full_name": full_name, "must_change_password": bool(must_change)})

def _teacher_ok(d):
    code = os.environ.get("TUITION_TEACHER_CODE", "")
    return (not code) or secrets.compare_digest(str(d.get("teacher_code") or ""), code)

@tuition_bp.route("/api/tuition/auth/signup", methods=["POST"])
@rate_limit("tuition_signup_attempts", max_attempts=60, window_minutes=60, by="ip")
@rate_limit("tuition_signup", max_attempts=10, window_minutes=60, by="ip", count_on="success")
def signup():
    d = request.get_json(silent=True) or {}
    role = "student" if d.get("role") == "student" else "teacher"
    if role == "teacher" and not _teacher_ok(d):
        return _err("Teacher sign-up needs the invite code from DrDemic", 403)
    u, p = (d.get("username") or "").strip(), d.get("password") or ""
    name = " ".join((d.get("full_name") or "").split())
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,40}", u) or u.isdigit():
        return _err("Username: 3-40 letters/numbers/_ . - with at least one letter")
    if not (3 <= len(name) <= 80):
        return _err("Enter your full name")
    if len(p) < 6:
        return _err("Password must be at least 6 characters")
    if p != (d.get("confirm_password") or ""):
        return _err("Passwords do not match")
    if not d.get("agree_terms"):
        return _err("You must agree to the Privacy Policy and Terms")
    phone = normalize_phone(d.get("phone")) if d.get("phone") else ""
    if role == "teacher" and not phone:
        return _err("Enter a valid phone number, e.g. 0712345678")
    if d.get("phone") and not phone:
        return _err("Enter a valid phone number, e.g. 0712345678")
    with db() as (con, cur):
        cur.execute("INSERT INTO tuition_users(username,password,role,full_name,phone) VALUES(%s,%s,%s,%s,%s) "
                    "ON CONFLICT DO NOTHING RETURNING id", (u, hash_password(p), role, name, phone or ""))
        row = cur.fetchone(); con.commit()
    if not row:
        return _err("That username is taken", 409)
    return _token_reply(row[0], u, role, name, False, 0)


@tuition_bp.route("/api/tuition/auth/login", methods=["POST"])
@rate_limit("tuition_login", max_attempts=60, window_minutes=15, by="ip")
def login():
    d = request.get_json(silent=True) or {}
    u, p = (d.get("username") or "").strip(), d.get("password") or ""
    if not u or not p:
        return _err("Enter username and password")
    with db() as (con, cur):
        cur.execute("SELECT id,username,password,role,full_name,must_change_password,token_version "
                    "FROM tuition_users WHERE LOWER(username)=%s", (u.lower(),))
        r = cur.fetchone()
    if not r or not verify_password(p, r[2]):
        return _err("Wrong username or password", 401)
    return _token_reply(r[0], r[1], r[3], r[4], r[5], r[6])


@tuition_bp.route("/api/tuition/auth/change_password", methods=["POST"])
@need_user()
@rate_limit("tuition_pw", max_attempts=10, window_minutes=15, by="ip")
def change_password():
    d = request.get_json(silent=True) or {}
    new = d.get("new_password") or ""
    if len(new) < 6:
        return _err("Password must be at least 6 characters")
    with db() as (con, cur):
        cur.execute("SELECT password FROM tuition_users WHERE id=%s", (g.tu["id"],))
        if not verify_password(d.get("old_password") or "", cur.fetchone()[0]):
            return _err("Current password is incorrect", 401)
        cur.execute("UPDATE tuition_users SET password=%s,must_change_password=0,token_version=token_version+1 "
                    "WHERE id=%s RETURNING token_version", (hash_password(new), g.tu["id"]))
        tv = cur.fetchone()[0]; con.commit()
    u = g.tu
    return _token_reply(u["id"], u["username"], u["role"], u["full_name"], False, tv)

# ── Google login ────────────────────────────────────────────
@tuition_bp.route("/api/tuition/auth/config", methods=["GET"])
def auth_config():
    return jsonify({"ok": True, "google_client_id": GOOGLE_CLIENT_ID})


def _verify_google(cred):
    if not GOOGLE_CLIENT_ID:
        raise ValueError("Google login is not configured on the server yet")
    try:
        r = requests.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": cred or ""}, timeout=8)
    except requests.RequestException:
        raise ValueError("Could not reach Google. Try again.")
    if r.status_code != 200:
        raise ValueError("Google sign-in failed")
    j = r.json()
    if (j.get("aud") != GOOGLE_CLIENT_ID
            or j.get("iss") not in ("accounts.google.com", "https://accounts.google.com")
            or str(j.get("email_verified")).lower() != "true" or not j.get("sub")):
        raise ValueError("Google sign-in failed")
    return j


def _free_username(cur, base):
    base = re.sub(r"[^A-Za-z0-9_.-]", "", base or "")[:30] or "user"
    if len(base) < 3 or base.isdigit():
        base = "user" + base
    cand, n = base, 0
    while True:
        cur.execute("SELECT 1 FROM tuition_users WHERE LOWER(username)=%s", (cand.lower(),))
        if not cur.fetchone():
            return cand
        n += 1
        cand = f"{base}{n}"[:40]


@tuition_bp.route("/api/tuition/auth/google", methods=["POST"])
@rate_limit("tuition_google", max_attempts=60, window_minutes=15, by="ip")
def google_login():
    d = request.get_json(silent=True) or {}
    try:
        j = _verify_google(d.get("credential"))
    except ValueError as e:
        return _err(str(e), 401)
    sub, email = j["sub"], (j.get("email") or "")
    name = " ".join((j.get("name") or email.split("@")[0] or "User").split())[:80]
    with db() as (con, cur):
        cur.execute("SELECT id,username,role,full_name,must_change_password,token_version "
                    "FROM tuition_users WHERE google_sub=%s", (sub,))
        r = cur.fetchone()
        if not r:
            uname = _free_username(cur, email.split("@")[0])
            cur.execute("""INSERT INTO tuition_users(username,password,role,full_name,google_sub,email)
                           VALUES(%s,%s,NULL,%s,%s,%s) RETURNING id,username,role,full_name,must_change_password,token_version""",
                        (uname, hash_password(secrets.token_hex(32)), name, sub, email))
            r = cur.fetchone(); con.commit()
    return _token_reply(r[0], r[1], r[2], r[3], r[4], r[5])


@tuition_bp.route("/api/tuition/auth/role", methods=["POST"])
@need_user()
def set_role():
    if g.tu["role"]:
        return _err("Role already chosen", 409)
    d = request.get_json(silent=True) or {}
    role = d.get("role")
    if role not in ("teacher", "student"):
        return _err("Choose teacher or student")
    if role == "teacher" and not _teacher_ok(d):
        return _err("Teacher sign-up needs the invite code from DrDemic", 403)
    phone = normalize_phone(d.get("phone")) if d.get("phone") else ""
    if (role == "teacher" and not phone) or (d.get("phone") and not phone):
        return _err("Enter a valid phone number, e.g. 0712345678")
    with db() as (con, cur):
        cur.execute("UPDATE tuition_users SET role=%s, phone=%s WHERE id=%s AND role IS NULL "
                    "RETURNING token_version", (role, phone or "", g.tu["id"]))
        r = cur.fetchone(); con.commit()
    if not r:
        return _err("Role already chosen", 409)
    u = g.tu
    return _token_reply(u["id"], u["username"], role, u["full_name"], False, r[0])


@tuition_bp.route("/api/tuition/auth/profile", methods=["POST"])
@need_user()
def set_profile():
    d = request.get_json(silent=True) or {}
    u = (d.get("username") or "").strip()
    name = " ".join((d.get("full_name") or "").split())
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,40}", u) or u.isdigit():
        return _err("Username: 3-40 letters/numbers/_ . - with at least one letter")
    if not (3 <= len(name) <= 80):
        return _err("Name must be 3-80 characters")
    with db() as (con, cur):
        cur.execute("SELECT 1 FROM tuition_users WHERE LOWER(username)=%s AND id<>%s", (u.lower(), g.tu["id"]))
        if cur.fetchone():
            return _err("That username is taken", 409)
        cur.execute("UPDATE tuition_users SET username=%s, full_name=%s WHERE id=%s", (u, name, g.tu["id"]))
        con.commit()
    return jsonify({"ok": True, "username": u, "full_name": name})


def _my_subjects(cur, pid, uid):
    cur.execute("SELECT subjects FROM tuition_applications WHERE program_id=%s AND student_id=%s", (pid, uid))
    r = cur.fetchone()
    return {x.strip().lower() for x in ((r[0] if r else "") or "").split(",") if x.strip()}
# ── courses & students ──────────────────────────────────────
_CC = "c.id,c.teacher_id,c.subject,c.title,c.price_tzs,c.access_days,c.max_students,c.charge_mode,c.join_token"
_CK = ("id", "teacher_id", "subject", "title", "price", "access_days", "max_students", "charge_mode", "join_token")

def _course(cur, cid, u):
    if u["role"] == "teacher":
        cur.execute(f"SELECT {_CC} FROM tuition_courses c WHERE c.id=%s AND c.teacher_id=%s", (cid, u["id"]))
    else:
        cur.execute(f"SELECT {_CC} FROM tuition_courses c JOIN tuition_enrollments e ON e.course_id=c.id "
                    "WHERE c.id=%s AND e.student_id=%s", (cid, u["id"]))
    r = cur.fetchone()
    return dict(zip(_CK, r)) if r else None


@tuition_bp.route("/api/tuition/courses", methods=["GET"])
@need_user("teacher", "student")
def courses_list():
    u = g.tu
    if u["role"] == "student":
        T.refresh_pending(u["id"])
    with db() as (con, cur):
        if u["role"] == "teacher":
            cur.execute("""SELECT c.id,c.subject,c.title,c.price_tzs,c.access_days,c.max_students,
                                  (SELECT COUNT(*) FROM tuition_enrollments e WHERE e.course_id=c.id),
                                  (SELECT COUNT(*) FROM tuition_sessions s WHERE s.course_id=c.id),
                                  c.charge_mode,c.join_token
                           FROM tuition_courses c WHERE c.teacher_id=%s AND c.program_id IS NULL ORDER BY c.id DESC""", (u["id"],))
            out = [{"id": r[0], "subject": r[1], "title": r[2], "price": r[3], "access_days": r[4],
                    "max_students": r[5], "students": r[6], "sessions": r[7],
                    "charge_mode": r[8], "join_token": r[9]} for r in cur.fetchall()]
        else:
            cur.execute("""SELECT c.id,c.subject,c.title,c.price_tzs,c.access_days,t.full_name,a.expires_at,c.charge_mode
                           FROM tuition_enrollments e JOIN tuition_courses c ON c.id=e.course_id
                           JOIN tuition_users t ON t.id=c.teacher_id
                           LEFT JOIN tuition_access a ON a.course_id=c.id AND a.student_id=e.student_id
                           WHERE e.student_id=%s AND c.program_id IS NULL ORDER BY c.id DESC""", (u["id"],))
            now = _now()
            out = [{"id": r[0], "subject": r[1], "title": r[2], "price": r[3], "access_days": r[4], "teacher": r[5],
                    "active": r[3] <= 0 or bool(r[6] and r[6] > now), "expires_at": _iso(r[6]),
                    "charge_mode": r[7]} for r in cur.fetchall()]
    return jsonify({"ok": True, "courses": out})


@tuition_bp.route("/api/tuition/courses", methods=["POST"])
@need_user("teacher")
def course_create():
    d = request.get_json(silent=True) or {}
    name = " ".join((d.get("name") or "").split())[:120]
    mode, pid = d.get("charge_mode"), _int(d.get("program_id"))
    if not name:
        return _err("Enter the topic name")
    token = secrets.token_urlsafe(8)
    tag = ""
    with db() as (con, cur):
        if pid:
            cur.execute("SELECT subjects FROM tuition_programs WHERE id=%s AND teacher_id=%s", (pid, g.tu["id"]))
            pr = cur.fetchone()
            if not pr:
                return _err("Course not found", 404)
            allowed = pr[0] or []
            if allowed:
                want = " ".join(str(d.get("subject") or "").split()).lower()
                tag = next((a for a in allowed if a.lower() == want), "")
                if not tag:
                    return _err("Choose which subject this topic belongs to")
            mode = "course"
        elif mode not in ("session", "course"):
            return _err("Choose how you charge")
        cur.execute("INSERT INTO tuition_courses(teacher_id,subject,title,price_tzs,access_days,max_students,charge_mode,join_token,program_id,prog_subject) "
                    "VALUES(%s,%s,'',0,30,%s,%s,%s,%s,%s) RETURNING id",
                    (g.tu["id"], name, TUITION_MAX_STUDENTS, mode, token, pid, tag))
        cid = cur.fetchone()[0]
        if pid:
            cur.execute("INSERT INTO tuition_enrollments(course_id,student_id) SELECT %s,student_id FROM tuition_applications "
                        "WHERE program_id=%s AND status='registered' ON CONFLICT DO NOTHING", (cid, pid))
        con.commit()
    return jsonify({"ok": True, "id": cid})

@tuition_bp.route("/api/tuition/courses/<int:cid>/pricing", methods=["POST"])
@need_user("teacher")
def course_pricing(cid):
    d = request.get_json(silent=True) or {}
    price, days = _int(d.get("price"), 0), _int(d.get("access_days"), 30)
    if price < 0 or (0 < price < 500):
        return _err("Price must be 0 (free) or at least 500 TZS")
    if not (1 <= days <= 365):
        return _err("Access days must be between 1 and 365")
    with db() as (con, cur):
        c = _course(cur, cid, g.tu)
        if not c:
            return _err("Course not found", 404)
        if c["charge_mode"] != "course":
            return _err("Per-session pricing is not available yet")
        cur.execute("UPDATE tuition_courses SET price_tzs=%s, access_days=%s WHERE id=%s", (price, days, cid))
        con.commit()
    return jsonify({"ok": True})


@tuition_bp.route("/api/tuition/join/<token>", methods=["GET"])
def join_info(token):
    with db() as (con, cur):
        cur.execute("""SELECT c.subject,t.full_name,c.charge_mode,c.price_tzs,c.access_days
                       FROM tuition_courses c JOIN tuition_users t ON t.id=c.teacher_id WHERE c.join_token=%s""", (token,))
        r = cur.fetchone()
    if not r:
        return _err("Course not found", 404)
    return jsonify({"ok": True, "subject": r[0], "teacher": r[1], "charge_mode": r[2], "price": r[3], "access_days": r[4]})


@tuition_bp.route("/api/tuition/join/<token>", methods=["POST"])
@need_user("student")
def join_post(token):
    with db() as (con, cur):
        cur.execute("SELECT id,max_students FROM tuition_courses WHERE join_token=%s AND program_id IS NULL", (token,))
        c = cur.fetchone()
        if not c:
            return _err("Course not found", 404)
        cur.execute("SELECT 1 FROM tuition_enrollments WHERE course_id=%s AND student_id=%s", (c[0], g.tu["id"]))
        if not cur.fetchone():
            cur.execute("SELECT COUNT(*) FROM tuition_enrollments WHERE course_id=%s", (c[0],))
            if cur.fetchone()[0] >= c[1]:
                return _err("This course is full", 409)
            cur.execute("INSERT INTO tuition_enrollments(course_id,student_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",
                        (c[0], g.tu["id"]))
            con.commit()
    return jsonify({"ok": True, "course_id": c[0]})

@tuition_bp.route("/api/tuition/join_session/<token>", methods=["GET"])
def session_join_info(token):
    with db() as (con, cur):
        cur.execute("""SELECT s.title,s.scheduled_at,s.price_tzs,c.subject,c.charge_mode,t.full_name
                       FROM tuition_sessions s JOIN tuition_courses c ON c.id=s.course_id
                       JOIN tuition_users t ON t.id=c.teacher_id WHERE s.share_token=%s""", (token,))
        r = cur.fetchone()
    if not r:
        return _err("Session not found", 404)
    return jsonify({"ok": True, "title": r[0], "scheduled_at": _iso(r[1]), "price": r[2],
                    "subject": r[3], "charge_mode": r[4], "teacher": r[5]})


@tuition_bp.route("/api/tuition/join_session/<token>", methods=["POST"])
@need_user("student")
def session_join_post(token):
    with db() as (con, cur):
        cur.execute("""SELECT s.id,c.id,c.max_students FROM tuition_sessions s
                       JOIN tuition_courses c ON c.id=s.course_id WHERE s.share_token=%s AND c.program_id IS NULL""", (token,))
        r = cur.fetchone()
        if not r:
            return _err("Session not found", 404)
        sid, cid, mx = r
        cur.execute("SELECT 1 FROM tuition_enrollments WHERE course_id=%s AND student_id=%s", (cid, g.tu["id"]))
        if not cur.fetchone():
            cur.execute("SELECT COUNT(*) FROM tuition_enrollments WHERE course_id=%s", (cid,))
            if cur.fetchone()[0] >= mx:
                return _err("This course is full", 409)
            cur.execute("INSERT INTO tuition_enrollments(course_id,student_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",
                        (cid, g.tu["id"]))
            con.commit()
    return jsonify({"ok": True, "course_id": cid, "session_id": sid})


@tuition_bp.route("/api/tuition/courses/<int:cid>/students", methods=["GET"])
@need_user("teacher")
def students_list(cid):
    with db() as (con, cur):
        if not _course(cur, cid, g.tu):
            return _err("Course not found", 404)
        cur.execute("""SELECT u.id,u.full_name,u.phone,a.expires_at FROM tuition_enrollments e
                       JOIN tuition_users u ON u.id=e.student_id
                       LEFT JOIN tuition_access a ON a.student_id=u.id AND a.course_id=e.course_id
                       WHERE e.course_id=%s ORDER BY u.full_name""", (cid,))
        now = _now()
        rows = [{"id": r[0], "name": r[1], "phone": r[2], "paid": bool(r[3] and r[3] > now),
                 "expires_at": _iso(r[3])} for r in cur.fetchall()]
    return jsonify({"ok": True, "students": rows})



@tuition_bp.route("/api/tuition/courses/<int:cid>/students/<int:sid>", methods=["DELETE"])
@need_user("teacher")
def student_remove(cid, sid):
    with db() as (con, cur):
        if not _course(cur, cid, g.tu):
            return _err("Course not found", 404)
        cur.execute("DELETE FROM tuition_enrollments WHERE course_id=%s AND student_id=%s", (cid, sid))
        con.commit()
    return jsonify({"ok": True})


# ── sessions ────────────────────────────────────────────────
_SC = ("s.id,s.course_id,s.title,s.scheduled_at,s.video_file,s.video_size,s.video_seconds,s.status,"
       "(s.teacher_last_seen IS NOT NULL AND s.teacher_last_seen > (NOW() AT TIME ZONE 'utc') - INTERVAL '25 seconds')::int,"
       "s.price_tzs,s.share_token")


def _sj(r):
    return {"id": r[0], "course_id": r[1], "title": r[2], "scheduled_at": _iso(r[3]), "has_video": bool(r[4]),
            "video_size": r[5], "video_seconds": r[6], "status": r[7], "teacher_available": bool(r[8]),
            "session_price": r[9], "share_token": r[10]}

def _started(s):
    """Video sessions start when the teacher goes live. Solving sessions open at their start time."""
    if s["status"] != "scheduled":
        return True
    return s["kind"] == "solving" and s["raw_scheduled"] <= _now()

def _session(cur, sid, u):
    q = (f"SELECT {_SC}, c.teacher_id, c.price_tzs, c.subject, c.charge_mode, s.kind FROM tuition_sessions s "
         "JOIN tuition_courses c ON c.id=s.course_id ")
    if u["role"] == "teacher":
        cur.execute(q + "WHERE s.id=%s AND c.teacher_id=%s", (sid, u["id"]))
    else:
        cur.execute(q + "JOIN tuition_enrollments e ON e.course_id=c.id AND e.student_id=%s WHERE s.id=%s", (u["id"], sid))
    r = cur.fetchone()
    if not r:
        return None
    d = _sj(r)
    d.update(video_file=r[4], raw_scheduled=r[3], teacher_id=r[11], price=r[12], subject=r[13], charge_mode=r[14], kind=r[15])
    return d


@tuition_bp.route("/api/tuition/courses/<int:cid>/sessions", methods=["GET"])
@need_user("teacher", "student")
def sessions_list(cid):
    _activate_due()
    u = g.tu
    with db() as (con, cur):
        c = _course(cur, cid, u)
        if not c:
            return _err("Course not found", 404)
        student = u["role"] == "student"
        paid = T.has_access(cur, u["id"], cid, c["price"]) if student else True
        sender = "teacher" if student else "student"
        extra, params = ("AND m.student_id=%s", [sender, u["id"]]) if student else ("", [sender])
        cur.execute(f"""SELECT {_SC}, (SELECT COUNT(*) FROM tuition_messages m WHERE m.session_id=s.id
                                       AND m.sender_role=%s AND m.is_read=0 {extra})
                        FROM tuition_sessions s WHERE s.course_id=%s ORDER BY s.scheduled_at DESC""", params + [cid])
        out = [dict(_sj(r), unread=r[11]) for r in cur.fetchall()]
        cur.execute("SELECT id,kind FROM tuition_sessions WHERE course_id=%s", (cid,))
        kinds = dict(cur.fetchall())
        for s in out:
            s["kind"] = kinds.get(s["id"], "video")
        for s in out:
            if student and c["charge_mode"] == "session":
                s["paid"] = T.has_session_access(cur, u["id"], {"id": s["id"], "course_id": cid, "charge_mode": "session",
                                                                "session_price": s["session_price"], "price": c["price"]})
            else:
                s["paid"] = paid
            if student:
                s.pop("share_token", None)
    return jsonify({"ok": True, "sessions": out, "paid": paid})

@tuition_bp.route("/api/tuition/courses/<int:cid>/sessions", methods=["POST"])
@need_user("teacher")
def session_create(cid):
    d = request.get_json(silent=True) or {}
    title = " ".join((d.get("title") or "").split())[:120]
    when = _parse_dt(d.get("scheduled_at"))
    price = _int(d.get("price"), 0)
    kind = "solving" if d.get("kind") == "solving" else "video"
    if not title or not when:
        return _err("Enter a title and the start time")
    with db() as (con, cur):
        c = _course(cur, cid, g.tu)
        if not c:
            return _err("Course not found", 404)
        if c["charge_mode"] == "session":
            if price < 500:
                return _err("Set a price of at least 500 TZS for this session")
        else:
            price = 0
        cur.execute("INSERT INTO tuition_sessions(course_id,title,scheduled_at,price_tzs,share_token,kind) "
                    "VALUES(%s,%s,%s,%s,%s,%s) RETURNING id", (cid, title, when, price, secrets.token_urlsafe(8), kind))
        sid = cur.fetchone()[0]; con.commit()
    return jsonify({"ok": True, "id": sid})


@tuition_bp.route("/api/tuition/sessions/<int:sid>", methods=["GET"])
@need_user("teacher", "student")
def session_get(sid):
    _activate_due()
    u = g.tu
    with db() as (con, cur):
        s = _session(cur, sid, u)
        if not s:
            return _err("Session not found", 404)
        paid = T.has_session_access(cur, u["id"], s) if u["role"] == "student" else True
    out = {k: s[k] for k in ("id", "course_id", "title", "scheduled_at", "has_video", "video_size", "video_seconds",
                              "status", "teacher_available", "subject", "kind")}
    return jsonify({"ok": True, "session": out, "paid": paid})


@tuition_bp.route("/api/tuition/sessions/<int:sid>/video", methods=["POST"])
@need_user("teacher")
def video_upload(sid):
    f = request.files.get("video")
    secs = _int(request.form.get("seconds"), 0)
    ext = f.filename.rsplit(".", 1)[-1].lower() if f and f.filename and "." in f.filename else ""
    if ext not in VIDEO_EXT:
        return _err("Upload an MP4 (or WebM/MOV) video")
    if not (1 <= secs <= MAX_VIDEO_SECONDS):
        return _err("Lesson videos can be at most 40 minutes long")
    with db() as (con, cur):
        s = _session(cur, sid, g.tu)
        if not s:
            return _err("Session not found", 404)
        if s["status"] == "ended":
            return _err("This session has ended", 409)
    name = secrets.token_hex(16) + "." + ext
    path = os.path.join(TUITION_VIDEO_DIR, name)
    f.save(path)
    size = os.path.getsize(path)
    if size > TUITION_MAX_VIDEO_MB * 1024 * 1024:
        os.remove(path)
        return _err(f"Video must be smaller than {TUITION_MAX_VIDEO_MB}MB. Compress it (720p is plenty).")
    with db() as (con, cur):
        cur.execute("UPDATE tuition_sessions SET video_file=%s,video_size=%s,video_seconds=%s WHERE id=%s",
                    (name, size, secs, sid))
        con.commit()
    if s["video_file"]:
        try: os.remove(os.path.join(TUITION_VIDEO_DIR, os.path.basename(s["video_file"])))
        except OSError: pass
    return jsonify({"ok": True})


# ── chunked video upload (works on weak connections) ────────
CHUNK_MAX = 6 * 1024 * 1024


def _part_path(sid, uid):
    return os.path.join(TUITION_VIDEO_DIR, f".part_{int(sid)}_{int(uid)}")


@tuition_bp.route("/api/tuition/sessions/<int:sid>/video/chunk", methods=["POST"])
@need_user("teacher")
def video_chunk(sid):
    f = request.files.get("chunk")
    offset = _int(request.form.get("offset"), -1)
    if not f or offset < 0:
        return _err("Bad upload piece")
    with db() as (con, cur):
        s = _session(cur, sid, g.tu)
        if not s:
            return _err("Session not found", 404)
        if s["status"] == "ended":
            return _err("This session has ended", 409)
    path = _part_path(sid, g.tu["id"])
    if offset == 0:
        if shutil.disk_usage(TUITION_VIDEO_DIR).free < MIN_FREE_BYTES:
            try: T.purge_old(force=True)              # emergency cleanup of expired sessions
            except Exception: current_app.logger.exception("purge failed")
        if shutil.disk_usage(TUITION_VIDEO_DIR).free < MIN_FREE_BYTES:
            return _err("Server storage is full right now. Please try again later.", 507)
        open(path, "wb").close()                      # start fresh
    elif not os.path.exists(path) or offset > os.path.getsize(path):
        return _err("Upload was interrupted. Choose the video again.", 409)
    data = f.read(CHUNK_MAX + 1)
    if len(data) > CHUNK_MAX:
        return _err("Upload piece too large")
    if offset + len(data) > TUITION_MAX_VIDEO_MB * 1024 * 1024:
        try: os.remove(path)
        except OSError: pass
        return _err(f"Video must be smaller than {TUITION_MAX_VIDEO_MB}MB. Compress it (720p is plenty).", 413)
    with open(path, "r+b") as fh:
        fh.seek(offset)
        fh.write(data)
    return jsonify({"ok": True, "received": offset + len(data)})


@tuition_bp.route("/api/tuition/sessions/<int:sid>/video/finish", methods=["POST"])
@need_user("teacher")
def video_finish(sid):
    d = request.get_json(silent=True) or {}
    secs, size = _int(d.get("seconds"), 0), _int(d.get("size"), 0)
    ext = str(d.get("ext") or "").lower()
    if ext not in VIDEO_EXT:
        return _err("Upload an MP4 (or WebM/MOV) video")
    if not (1 <= secs <= MAX_VIDEO_SECONDS):
        return _err("Lesson videos can be at most 40 minutes long")
    path = _part_path(sid, g.tu["id"])
    if not os.path.exists(path) or os.path.getsize(path) != size or size <= 0:
        return _err("The upload is incomplete. Please choose the video again.", 409)
    with db() as (con, cur):
        s = _session(cur, sid, g.tu)
        if not s:
            return _err("Session not found", 404)
        if s["status"] == "ended":
            return _err("This session has ended", 409)
        name = secrets.token_hex(16) + "." + ext
        os.replace(path, os.path.join(TUITION_VIDEO_DIR, name))
        cur.execute("UPDATE tuition_sessions SET video_file=%s,video_size=%s,video_seconds=%s WHERE id=%s",
                    (name, size, secs, sid))
        con.commit()
    if s["video_file"]:
        try: os.remove(os.path.join(TUITION_VIDEO_DIR, os.path.basename(s["video_file"])))
        except OSError: pass
    return jsonify({"ok": True})

@tuition_bp.route("/api/tuition/sessions/<int:sid>/video", methods=["GET"])
@need_user("teacher", "student")
def video_get(sid):
    """Streaming needs an open session. Downloading for offline is allowed from 24h before the start time."""
    u = g.tu
    dl = request.args.get("dl") == "1"
    if dl:
        return _err("Downloads are disabled", 403)
    with db() as (con, cur):
        s = _session(cur, sid, u)
        if not s or not s["video_file"]:
            return _err("Video not found", 404)
        if u["role"] == "student":
            if not T.has_session_access(cur, u["id"], s):
                return _err("Payment required", 402)
            if dl and _now() < s["raw_scheduled"] - timedelta(hours=24):
                return _err("Downloads open 24 hours before the session", 403)
            if not dl and s["status"] == "scheduled":
                return _err("The session has not started yet", 403)
    fname = os.path.basename(s["video_file"])
    mime = VIDEO_EXT.get(fname.rsplit(".", 1)[-1], "video/mp4")
    if TUITION_USE_XACCEL:                         # nginx serves the bytes; workers stay free
        resp = make_response("")
        resp.headers["X-Accel-Redirect"] = "/protected-tuition/" + fname
        resp.headers["Content-Type"] = mime
        resp.headers["Cache-Control"] = "private"
        return resp
    return send_file(os.path.join(TUITION_VIDEO_DIR, fname), mimetype=mime, conditional=True, max_age=0)


@tuition_bp.route("/api/tuition/sessions/<int:sid>/heartbeat", methods=["POST"])
@need_user("teacher")
def heartbeat(sid):
    with db() as (con, cur):
        s = _session(cur, sid, g.tu)
        if not s:
            return _err("Session not found", 404)
        if s["status"] == "ended":
            return jsonify({"ok": True, "ended": True})
        cur.execute("UPDATE tuition_sessions SET teacher_last_seen=NOW() AT TIME ZONE 'utc' WHERE id=%s", (sid,))
        con.commit()
    _activate_due()
    return jsonify({"ok": True})


@tuition_bp.route("/api/tuition/sessions/<int:sid>/leave", methods=["POST"])
@need_user("teacher")
def leave(sid):
    with db() as (con, cur):
        if _session(cur, sid, g.tu):
            cur.execute("UPDATE tuition_sessions SET teacher_last_seen=NULL WHERE id=%s", (sid,))
            con.commit()
    return jsonify({"ok": True})   # sendBeacon passes ?token= which need_user already accepts


@tuition_bp.route("/api/tuition/sessions/<int:sid>/end", methods=["POST"])
@need_user("teacher")
def session_end(sid):
    with db() as (con, cur):
        if not _session(cur, sid, g.tu):
            return _err("Session not found", 404)
        cur.execute("UPDATE tuition_sessions SET status='ended', teacher_available=0, "
                    "ended_at=NOW() AT TIME ZONE 'utc' WHERE id=%s", (sid,))
        con.commit()
    return jsonify({"ok": True})


@tuition_bp.route("/api/tuition/due", methods=["GET"])
@need_user("teacher")
def due():
    """Sessions about to begin (or already late) where the teacher has not gone available yet."""
    _activate_due()
    with db() as (con, cur):
        cur.execute("""SELECT s.id,s.title,s.scheduled_at,c.id,c.subject FROM tuition_sessions s
                       JOIN tuition_courses c ON c.id=s.course_id
                       WHERE c.teacher_id=%s AND s.status='scheduled'
                         AND (s.teacher_last_seen IS NULL OR s.teacher_last_seen < (NOW() AT TIME ZONE 'utc') - INTERVAL '25 seconds')
                         AND s.scheduled_at <= (NOW() AT TIME ZONE 'utc') + INTERVAL '15 minutes'
                         AND s.scheduled_at > (NOW() AT TIME ZONE 'utc') - INTERVAL '12 hours'
                       ORDER BY s.scheduled_at""", (g.tu["id"],))
        rows = [{"id": r[0], "title": r[1], "scheduled_at": _iso(r[2]), "course_id": r[3], "subject": r[4]}
                for r in cur.fetchall()]
    return jsonify({"ok": True, "due": rows})


# ── questions / messages ────────────────────────────────────
@tuition_bp.route("/api/tuition/sessions/<int:sid>/messages", methods=["POST"])
@need_user("teacher", "student")
def msg_post(sid):
    u = g.tu
    body = (request.form.get("body") or "").strip()[:2000]
    img = request.files.get("image")
    if not body and not (img and img.filename):
        return _err("Write a message or attach an image")
    with db() as (con, cur):
        s = _session(cur, sid, u)
        if not s:
            return _err("Session not found", 404)
        if s["status"] == "ended":
            return _err("This session has ended", 409)
        if u["role"] == "student":
            student_id = u["id"]
            if not T.has_session_access(cur, u["id"], s):
                return _err("Payment required", 402)
            if not _started(s):
                return _err("The session has not started yet", 409)
            ts = _int(request.form.get("video_ts"))
        else:
            student_id, ts = _int(request.form.get("student_id")), None
            cur.execute("SELECT 1 FROM tuition_enrollments WHERE course_id=%s AND student_id=%s", (s["course_id"], student_id))
            if not cur.fetchone():
                return _err("Student not found", 404)
        qid = _int(request.form.get("question_id"))
        if qid:
            cur.execute("SELECT 1 FROM tuition_questions WHERE id=%s AND session_id=%s", (qid, sid))
            if not cur.fetchone():
                qid = None
        fname, _, err = _save_upload(img, IMG_EXT, 5)
        if err:
            return _err(err)
        cur.execute("INSERT INTO tuition_messages(session_id,student_id,sender_role,body,video_ts,image_file,question_id) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s) RETURNING id", (sid, student_id, u["role"], body, ts, fname, qid))
        mid = cur.fetchone()[0]; con.commit()
    return jsonify({"ok": True, "id": mid})


@tuition_bp.route("/api/tuition/sessions/<int:sid>/messages", methods=["GET"])
@need_user("teacher", "student")
def msg_get(sid):
    _activate_due()
    u = g.tu
    after = _int(request.args.get("after"), 0)
    with db() as (con, cur):
        s = _session(cur, sid, u)
        if not s:
            return _err("Session not found", 404)
        student_id = u["id"] if u["role"] == "student" else _int(request.args.get("student_id"))
        cur.execute("""SELECT m.id,m.sender_role,m.body,m.video_ts,m.image_file IS NOT NULL,m.created_at,
                              (SELECT q.position FROM tuition_questions q WHERE q.id=m.question_id)
                       FROM tuition_messages m
                       WHERE m.session_id=%s AND m.student_id=%s AND m.id>%s ORDER BY m.id""", (sid, student_id, after))
        msgs = [{"id": r[0], "sender_role": r[1], "body": r[2], "video_ts": r[3], "has_image": r[4],
                 "at": _iso(r[5]), "qn": r[6]} for r in cur.fetchall()]
        other = "teacher" if u["role"] == "student" else "student"
        cur.execute("UPDATE tuition_messages SET is_read=1 WHERE session_id=%s AND student_id=%s "
                    "AND sender_role=%s AND is_read=0", (sid, student_id, other))
        con.commit()
    return jsonify({"ok": True, "messages": msgs,
                    "session": {"status": s["status"], "teacher_available": s["teacher_available"]}})


@tuition_bp.route("/api/tuition/sessions/<int:sid>/inbox", methods=["GET"])
@need_user("teacher")
def inbox(sid):
    _activate_due()
    with db() as (con, cur):
        s = _session(cur, sid, g.tu)
        if not s:
            return _err("Session not found", 404)
        cur.execute("""SELECT u.id,u.full_name,
              (SELECT COUNT(*) FROM tuition_messages m WHERE m.session_id=%s AND m.student_id=u.id
                  AND m.sender_role='student' AND m.is_read=0),
              (SELECT body FROM tuition_messages m WHERE m.session_id=%s AND m.student_id=u.id ORDER BY id DESC LIMIT 1),
              (SELECT video_ts FROM tuition_messages m WHERE m.session_id=%s AND m.student_id=u.id
                  AND m.sender_role='student' AND m.is_read=0 ORDER BY id LIMIT 1)
            FROM tuition_enrollments e JOIN tuition_users u ON u.id=e.student_id WHERE e.course_id=%s""",
                    (sid, sid, sid, s["course_id"]))
        rows = [{"id": r[0], "name": r[1], "unread": r[2], "last": r[3] or "", "video_ts": r[4]} for r in cur.fetchall()]
    rows.sort(key=lambda r: (-r["unread"], r["name"].lower()))
    return jsonify({"ok": True, "students": rows,
                    "session": {"status": s["status"], "teacher_available": s["teacher_available"]}})


@tuition_bp.route("/api/tuition/messages/<int:mid>/image", methods=["GET"])
@need_user("teacher", "student")
def msg_image(mid):
    with db() as (con, cur):
        cur.execute("""SELECT m.image_file,m.student_id,c.teacher_id FROM tuition_messages m
                       JOIN tuition_sessions s ON s.id=m.session_id JOIN tuition_courses c ON c.id=s.course_id
                       WHERE m.id=%s""", (mid,))
        r = cur.fetchone()
    if not r or not r[0] or g.tu["id"] not in (r[1], r[2]):
        return _err("Not found", 404)
    return _send_stored(r[0])


# ── assignments ─────────────────────────────────────────────
@tuition_bp.route("/api/tuition/courses/<int:cid>/assignments", methods=["GET"])
@need_user("teacher", "student")
def assign_list(cid):
    u = g.tu
    with db() as (con, cur):
        if not _course(cur, cid, u):
            return _err("Course not found", 404)
        if u["role"] == "teacher":
            cur.execute("""SELECT a.id,a.title,a.instructions,a.due_at,a.max_score,a.file_name,a.kind,
                  (SELECT COUNT(*) FROM tuition_submissions s WHERE s.assignment_id=a.id),
                  (SELECT COUNT(*) FROM tuition_submissions s WHERE s.assignment_id=a.id AND s.marked_at IS NOT NULL)
                  FROM tuition_assignments a WHERE a.course_id=%s ORDER BY a.id DESC""", (cid,))
            out = [{"id": r[0], "title": r[1], "instructions": r[2], "due_at": _iso(r[3]), "max_score": r[4],
                    "file_name": r[5], "kind": r[6], "submitted": r[7], "marked": r[8]} for r in cur.fetchall()]
        else:
            cur.execute("""SELECT a.id,a.title,a.instructions,a.due_at,a.max_score,a.file_name,a.kind,
                  s.id,s.body,s.file_name,s.submitted_at,s.score,s.feedback
                  FROM tuition_assignments a LEFT JOIN tuition_submissions s
                    ON s.assignment_id=a.id AND s.student_id=%s WHERE a.course_id=%s ORDER BY a.id DESC""", (u["id"], cid))
            out = [{"id": r[0], "title": r[1], "instructions": r[2], "due_at": _iso(r[3]), "max_score": r[4],
                    "file_name": r[5], "kind": r[6],
                    "mine": ({"id": r[7], "body": r[8], "file_name": r[9], "submitted_at": _iso(r[10]),
                              "score": r[11], "feedback": r[12]} if r[7] else None)} for r in cur.fetchall()]
    return jsonify({"ok": True, "assignments": out})


@tuition_bp.route("/api/tuition/courses/<int:cid>/assignments", methods=["POST"])
@need_user("teacher")
def assign_create(cid):
    title = " ".join((request.form.get("title") or "").split())[:150]
    instr = (request.form.get("instructions") or "").strip()[:4000]
    due = _parse_dt(request.form.get("due_at")) if request.form.get("due_at") else None
    mx = _int(request.form.get("max_score"), 100)
    if not title or not (1 <= mx <= 1000):
        return _err("Enter a title and a maximum score between 1 and 1000")
    with db() as (con, cur):
        if not _course(cur, cid, g.tu):
            return _err("Course not found", 404)
        stored, orig, err = _save_upload(request.files.get("file"), DOC_EXT, 10)
        if err:
            return _err(err)
        kind = "exam" if request.form.get("kind") == "exam" else "assignment"
        cur.execute("INSERT INTO tuition_assignments(course_id,title,instructions,due_at,max_score,file_path,file_name,kind) "
                    "VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id", (cid, title, instr, due, mx, stored, orig, kind))
        aid = cur.fetchone()[0]; con.commit()
    return jsonify({"ok": True, "id": aid})


def _assignment(cur, aid, u):
    cur.execute("""SELECT a.id,a.course_id,a.max_score,a.file_path,a.file_name,a.due_at FROM tuition_assignments a
                   WHERE a.id=%s""", (aid,))
    a = cur.fetchone()
    if not a or not _course(cur, a[1], u):
        return None
    return a


@tuition_bp.route("/api/tuition/assignments/<int:aid>/file", methods=["GET"])
@need_user("teacher", "student")
def assign_file(aid):
    with db() as (con, cur):
        a = _assignment(cur, aid, g.tu)
    return _send_stored(a[3], a[4]) if a and a[3] else _err("Not found", 404)


@tuition_bp.route("/api/tuition/assignments/<int:aid>/submit", methods=["POST"])
@need_user("student")
def assign_submit(aid):
    body = (request.form.get("body") or "").strip()[:6000]
    with db() as (con, cur):
        a = _assignment(cur, aid, g.tu)
        if not a:
            return _err("Assignment not found", 404)
        cur.execute("SELECT price_tzs FROM tuition_courses WHERE id=%s", (a[1],))
        if not T.has_access(cur, g.tu["id"], a[1], cur.fetchone()[0]):
            return _err("Payment required", 402)
        cur.execute("SELECT marked_at FROM tuition_submissions WHERE assignment_id=%s AND student_id=%s", (aid, g.tu["id"]))
        ex = cur.fetchone()
        if ex and ex[0]:
            return _err("This work has already been marked", 409)
        stored, orig, err = _save_upload(request.files.get("file"), DOC_EXT, 10)
        if err:
            return _err(err)
        if not body and not stored and not ex:
            return _err("Write your answer or attach a file")
        cur.execute("""INSERT INTO tuition_submissions(assignment_id,student_id,body,file_path,file_name)
                       VALUES(%s,%s,%s,%s,%s)
                       ON CONFLICT(assignment_id,student_id) DO UPDATE SET body=EXCLUDED.body,
                         file_path=COALESCE(EXCLUDED.file_path,tuition_submissions.file_path),
                         file_name=COALESCE(EXCLUDED.file_name,tuition_submissions.file_name),
                         submitted_at=NOW(), annotations=NULL""", (aid, g.tu["id"], body, stored, orig))
        con.commit()
    return jsonify({"ok": True, "late": bool(a[5] and _now() > a[5])})


@tuition_bp.route("/api/tuition/assignments/<int:aid>/submissions", methods=["GET"])
@need_user("teacher")
def subs_list(aid):
    with db() as (con, cur):
        a = _assignment(cur, aid, g.tu)
        if not a:
            return _err("Assignment not found", 404)
        cur.execute("""SELECT u.id,u.full_name,s.id,s.body,s.file_name,s.submitted_at,s.score,s.feedback
                       FROM tuition_enrollments e JOIN tuition_users u ON u.id=e.student_id
                       LEFT JOIN tuition_submissions s ON s.student_id=u.id AND s.assignment_id=%s
                       WHERE e.course_id=%s ORDER BY u.full_name""", (aid, a[1]))
        rows = [{"student_id": r[0], "name": r[1],
                 "sub": ({"id": r[2], "body": r[3], "file_name": r[4], "submitted_at": _iso(r[5]),
                          "score": r[6], "feedback": r[7], "late": bool(a[5] and r[5] and r[5] > a[5])} if r[2] else None)}
                for r in cur.fetchall()]
    return jsonify({"ok": True, "max_score": a[2], "rows": rows})


@tuition_bp.route("/api/tuition/submissions/<int:subid>/file", methods=["GET"])
@need_user("teacher", "student")
def sub_file(subid):
    with db() as (con, cur):
        cur.execute("""SELECT s.file_path,s.file_name,s.student_id,c.teacher_id FROM tuition_submissions s
                       JOIN tuition_assignments a ON a.id=s.assignment_id JOIN tuition_courses c ON c.id=a.course_id
                       WHERE s.id=%s""", (subid,))
        r = cur.fetchone()
    if not r or not r[0] or g.tu["id"] not in (r[2], r[3]):
        return _err("Not found", 404)
    return _send_stored(r[0], r[1])


@tuition_bp.route("/api/tuition/submissions/<int:subid>/mark", methods=["POST"])
@need_user("teacher")
def sub_mark(subid):
    d = request.get_json(silent=True) or {}
    try: score = float(d.get("score"))
    except (TypeError, ValueError): return _err("Enter a score")
    with db() as (con, cur):
        cur.execute("""SELECT a.max_score FROM tuition_submissions s JOIN tuition_assignments a ON a.id=s.assignment_id
                       JOIN tuition_courses c ON c.id=a.course_id WHERE s.id=%s AND c.teacher_id=%s""", (subid, g.tu["id"]))
        r = cur.fetchone()
        if not r:
            return _err("Submission not found", 404)
        if not (0 <= score <= r[0]):
            return _err(f"Score must be between 0 and {r[0]}")
        cur.execute("UPDATE tuition_submissions SET score=%s,feedback=%s,marked_at=NOW() WHERE id=%s",
                    (score, str(d.get("feedback") or "").strip()[:2000], subid))
        con.commit()
    return jsonify({"ok": True})

# ── red-pen marking on a submission ─────────────────────────
def _clean_ann(a):
    """Validate marking data. Returns a clean dict, or None if it is malformed."""
    if not isinstance(a, dict):
        return None
    items = []
    for it in (a.get("items") or [])[:300]:
        if not isinstance(it, dict) or it.get("t") not in ("tick", "cross"):
            continue
        try:
            x = min(max(float(it.get("x")), 0), 100)
            y = min(max(float(it.get("y")), 0), 100)
            m = it.get("m")
            m = None if m in (None, "") else round(float(m), 2)
        except (TypeError, ValueError):
            return None
        if m is not None and not (0 <= m < 100):
            return None
        items.append({"t": it["t"], "x": round(x, 2), "y": round(y, 2), "m": m})
    t = a.get("total") if isinstance(a.get("total"), dict) else {}
    try:
        man = t.get("manual")
        man = None if man in (None, "") else round(float(man), 2)
        tx = min(max(float(t.get("x", 78)), 0), 100)
        ty = min(max(float(t.get("y", 2)), 0), 100)
    except (TypeError, ValueError):
        return None
    if man is not None and not (0 <= man <= 100000):
        return None
    return {"items": items, "total": {"x": round(tx, 2), "y": round(ty, 2), "hidden": bool(t.get("hidden")),
                                      "pct": bool(t.get("pct")), "manual": man}}


@tuition_bp.route("/api/tuition/submissions/<int:subid>/annotate", methods=["POST"])
@need_user("teacher")
def sub_annotate(subid):
    d = request.get_json(silent=True) or {}
    ann = _clean_ann(d.get("annotations"))
    if ann is None:
        return _err("Bad marking data")
    finish = bool(d.get("finish"))
    score = ann["total"]["manual"]
    if score is None:
        score = round(sum(i["m"] or 0 for i in ann["items"]), 2)
    with db() as (con, cur):
        cur.execute("""SELECT a.max_score FROM tuition_submissions s JOIN tuition_assignments a ON a.id=s.assignment_id
                       JOIN tuition_courses c ON c.id=a.course_id WHERE s.id=%s AND c.teacher_id=%s""",
                    (subid, g.tu["id"]))
        r = cur.fetchone()
        if not r:
            return _err("Submission not found", 404)
        if finish:
            if score > r[0]:
                return _err(f"Total {score:g} is more than the maximum score {r[0]}")
            cur.execute("UPDATE tuition_submissions SET annotations=%s,score=%s,marked_at=NOW() WHERE id=%s",
                        (Json(ann), score, subid))
        else:
            cur.execute("UPDATE tuition_submissions SET annotations=%s WHERE id=%s", (Json(ann), subid))
        con.commit()
    return jsonify({"ok": True, "score": score, "returned": finish})


@tuition_bp.route("/api/tuition/submissions/<int:subid>/paper", methods=["GET"])
@need_user("teacher", "student")
def sub_paper(subid):
    u = g.tu
    with db() as (con, cur):
        cur.execute("""SELECT s.body,s.file_path,s.file_name,s.student_id,s.score,s.feedback,s.marked_at,s.annotations,
                              a.max_score,a.title,c.teacher_id
                       FROM tuition_submissions s JOIN tuition_assignments a ON a.id=s.assignment_id
                       JOIN tuition_courses c ON c.id=a.course_id WHERE s.id=%s""", (subid,))
        r = cur.fetchone()
    if not r:
        return _err("Not found", 404)
    teacher = u["id"] == r[10]
    if not teacher and not (u["id"] == r[3] and r[6]):        # students only see work that has been returned
        return _err("Not found", 404)
    ext = (r[1] or "").rsplit(".", 1)[-1].lower()
    return jsonify({"ok": True, "editable": teacher, "body": r[0], "has_file": bool(r[1]),
                    "is_image": ext in IMG_EXT, "is_pdf": ext == "pdf", "file_name": r[2], "score": r[4], "feedback": r[5],
                    "max_score": r[8], "title": r[9], "annotations": r[7] or {}})

@tuition_bp.route("/api/tuition/courses/<int:cid>/progress", methods=["GET"])
@need_user("teacher", "student")
def progress(cid):
    u = g.tu
    with db() as (con, cur):
        if not _course(cur, cid, u):
            return _err("Course not found", 404)
        extra, params = ("AND u.id=%s", [cid, u["id"]]) if u["role"] == "student" else ("", [cid])
        cur.execute(f"""SELECT u.id,u.full_name,COUNT(DISTINCT a.id),COUNT(s.id),COUNT(s.score),
                               AVG(s.score*100.0/a.max_score)
                        FROM tuition_enrollments e JOIN tuition_users u ON u.id=e.student_id
                        LEFT JOIN tuition_assignments a ON a.course_id=e.course_id
                        LEFT JOIN tuition_submissions s ON s.assignment_id=a.id AND s.student_id=u.id
                        WHERE e.course_id=%s {extra} GROUP BY u.id,u.full_name ORDER BY u.full_name""", params)
        rows = [{"id": r[0], "name": r[1], "assigned": r[2], "submitted": r[3], "marked": r[4],
                 "avg_pct": round(float(r[5]), 1) if r[5] is not None else None} for r in cur.fetchall()]
    return jsonify({"ok": True, "rows": rows})


# ── payments ────────────────────────────────────────────────
@tuition_bp.route("/api/tuition/pay", methods=["POST"])
@need_user("student")
def pay():
    d = request.get_json(silent=True) or {}
    try:
        res = T.start_payment(g.tu["id"], _int(d.get("course_id")), d.get("phone") or "", _int(d.get("session_id")))
    except ValueError as e:
        return _err(str(e))
    except SnippeError as e:
        return _err(str(e), 502)
    return jsonify({"ok": True, **res})


@tuition_bp.route("/api/tuition/pay/check/<int:pid>", methods=["POST"])
@need_user("student")
def pay_check(pid):
    with db() as (con, cur):
        cur.execute("SELECT student_id FROM tuition_payments WHERE id=%s", (pid,))
        r = cur.fetchone()
    if not r or r[0] != g.tu["id"]:
        return _err("Payment not found", 404)
    return jsonify({"ok": True, "status": T.finalize_payment(pid)})

# ── discovery: search, course catalog, teacher profiles, ratings ──
def _tokens(q):
    return re.findall(r"\w+", (q or "").lower())[:6]


def _text_score(text, toks):
    """exact word 4, word-prefix 3, substring 1, summed over the query words."""
    text = (text or "").lower()
    words = re.findall(r"\w+", text)
    s = 0
    for t in toks:
        if t in words: s += 4
        elif any(w.startswith(t) for w in words): s += 3
        elif t in text: s += 1
    return s


def _boost(avg, n):
    """Smoothed rating (prior 3.0 worth 2 votes), so one lucky 5-star doesn't outrank an established teacher."""
    return (float(avg) * n + 3.0 * 2) / (n + 2)


def _contact(p):
    p = p or ""
    return ("0" + p[3:]) if p.startswith("255") else p


@tuition_bp.route("/api/tuition/search", methods=["GET"])
@need_user("teacher", "student")
def search():
    try:
        T.purge_old()
    except Exception:
        current_app.logger.exception("tuition purge failed")
    toks = _tokens(request.args.get("q"))
    pats = ["%" + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for t in toks]
    with db() as (con, cur):
        cur.execute("""
            SELECT c.id,c.subject,c.charge_mode,c.price_tzs,c.access_days,t.id,t.full_name,t.username,
                   COALESCE((SELECT AVG(r.stars) FROM tuition_ratings r WHERE r.teacher_id=t.id),0),
                   (SELECT COUNT(*) FROM tuition_ratings r WHERE r.teacher_id=t.id),
                   (SELECT COUNT(*) FROM tuition_sessions s WHERE s.course_id=c.id AND s.scheduled_at > NOW() AT TIME ZONE 'utc'),
                   (SELECT MIN(s.scheduled_at) FROM tuition_sessions s WHERE s.course_id=c.id AND s.scheduled_at > NOW() AT TIME ZONE 'utc')
            FROM tuition_courses c JOIN tuition_users t ON t.id=c.teacher_id
            WHERE EXISTS (SELECT 1 FROM tuition_sessions s WHERE s.course_id=c.id AND s.scheduled_at > NOW() AT TIME ZONE 'utc')
            AND c.program_id IS NULL
              AND (%s OR c.subject ILIKE ANY(%s::text[]) OR t.full_name ILIKE ANY(%s::text[]) OR t.username ILIKE ANY(%s::text[]))
            ORDER BY c.id DESC LIMIT 500""", (not toks, pats, pats, pats))
        rows = cur.fetchall()
    courses, teachers = [], {}
    for cid, subj, mode, price, days, tid, tname, tuser, avg, n, upc, nxt in rows:
        ts = _text_score(subj, toks)
        ns = _text_score(f"{tname} {tuser}", toks)
        if toks and not (ts or ns):
            continue
        b = _boost(avg, n)
        courses.append((ts * 10 + ns * 6 + b * 2 + min(upc, 3), subj.lower(), {
            "id": cid, "subject": subj, "charge_mode": mode, "price": price, "access_days": days,
            "teacher_id": tid, "teacher": tname, "rating": round(float(avg), 1), "ratings": n,
            "upcoming": upc, "next": _iso(nxt)}))
        if tid not in teachers and (not toks or ns):
            teachers[tid] = (ns * 10 + b * 2, tname.lower(), {
                "id": tid, "name": tname, "username": tuser, "rating": round(float(avg), 1), "ratings": n})
    courses.sort(key=lambda x: (-x[0], x[1]))          # best score first, then A-Z
    tlist = sorted(teachers.values(), key=lambda x: (-x[0], x[1]))
    return jsonify({"ok": True, "courses": [c[2] for c in courses[:30]], "teachers": [t[2] for t in tlist[:8]]})


@tuition_bp.route("/api/tuition/catalog/course/<int:cid>", methods=["GET"])
@need_user("teacher", "student")
def catalog_course(cid):
    with db() as (con, cur):
        cur.execute("""SELECT c.id,c.subject,c.charge_mode,c.price_tzs,c.access_days,t.id,t.full_name,
                              COALESCE((SELECT AVG(r.stars) FROM tuition_ratings r WHERE r.teacher_id=t.id),0),
                              (SELECT COUNT(*) FROM tuition_ratings r WHERE r.teacher_id=t.id)
                       FROM tuition_courses c JOIN tuition_users t ON t.id=c.teacher_id WHERE c.id=%s AND c.program_id IS NULL""", (cid,))
        r = cur.fetchone()
        if not r:
            return _err("Course not found", 404)
        cur.execute("""SELECT id,title,scheduled_at,price_tzs FROM tuition_sessions
                       WHERE course_id=%s AND status<>'ended' ORDER BY scheduled_at""", (cid,))
        sessions = [{"id": s[0], "title": s[1], "scheduled_at": _iso(s[2]), "price": s[3]} for s in cur.fetchall()]
        enrolled = False
        if g.tu["role"] == "student":
            cur.execute("SELECT 1 FROM tuition_enrollments WHERE course_id=%s AND student_id=%s", (cid, g.tu["id"]))
            enrolled = cur.fetchone() is not None
    return jsonify({"ok": True, "enrolled": enrolled, "sessions": sessions,
                    "course": {"id": r[0], "subject": r[1], "charge_mode": r[2], "price": r[3], "access_days": r[4],
                               "teacher_id": r[5], "teacher": r[6], "rating": round(float(r[7]), 1), "ratings": r[8]}})


@tuition_bp.route("/api/tuition/catalog/course/<int:cid>/join", methods=["POST"])
@need_user("student")
def catalog_join(cid):
    with db() as (con, cur):
        cur.execute("SELECT max_students FROM tuition_courses WHERE id=%s AND program_id IS NULL", (cid,))
        c = cur.fetchone()
        if not c:
            return _err("Course not found", 404)
        cur.execute("SELECT 1 FROM tuition_enrollments WHERE course_id=%s AND student_id=%s", (cid, g.tu["id"]))
        if not cur.fetchone():
            cur.execute("SELECT COUNT(*) FROM tuition_enrollments WHERE course_id=%s", (cid,))
            if cur.fetchone()[0] >= c[0]:
                return _err("This course is full", 409)
            cur.execute("INSERT INTO tuition_enrollments(course_id,student_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",
                        (cid, g.tu["id"]))
            con.commit()
    return jsonify({"ok": True, "course_id": cid})


@tuition_bp.route("/api/tuition/teachers/<int:tid>", methods=["GET"])
@need_user("teacher", "student")
def teacher_profile(tid):
    with db() as (con, cur):
        cur.execute("SELECT id,full_name,username,phone FROM tuition_users WHERE id=%s AND role='teacher'", (tid,))
        t = cur.fetchone()
        if not t:
            return _err("Teacher not found", 404)
        cur.execute("SELECT COALESCE(AVG(stars),0),COUNT(*) FROM tuition_ratings WHERE teacher_id=%s", (tid,))
        avg, n = cur.fetchone()
        cur.execute("""SELECT c.id,c.subject,c.charge_mode,c.price_tzs,c.access_days,
                         (SELECT COUNT(*) FROM tuition_sessions s WHERE s.course_id=c.id AND s.scheduled_at > NOW() AT TIME ZONE 'utc'),
                         (SELECT MIN(s.scheduled_at) FROM tuition_sessions s WHERE s.course_id=c.id AND s.scheduled_at > NOW() AT TIME ZONE 'utc')
                       FROM tuition_courses c WHERE c.teacher_id=%s
                       AND c.program_id IS NULL
                         AND EXISTS (SELECT 1 FROM tuition_sessions s WHERE s.course_id=c.id AND s.scheduled_at > NOW() AT TIME ZONE 'utc')
                       ORDER BY 7""", (tid,))
        courses = [{"id": r[0], "subject": r[1], "charge_mode": r[2], "price": r[3], "access_days": r[4],
                    "upcoming": r[5], "next": _iso(r[6])} for r in cur.fetchall()]
        cur.execute("""SELECT u.full_name,r.stars,r.comment,r.updated_at FROM tuition_ratings r
                       JOIN tuition_users u ON u.id=r.student_id WHERE r.teacher_id=%s AND r.comment<>''
                       ORDER BY r.updated_at DESC LIMIT 5""", (tid,))
        reviews = [{"name": r[0], "stars": r[1], "comment": r[2], "at": _iso(r[3])} for r in cur.fetchall()]
        can_rate, mine = False, None
        if g.tu["role"] == "student":
            cur.execute("""SELECT 1 FROM tuition_enrollments e JOIN tuition_courses c ON c.id=e.course_id
                           WHERE c.teacher_id=%s AND e.student_id=%s LIMIT 1""", (tid, g.tu["id"]))
            can_rate = cur.fetchone() is not None
            cur.execute("SELECT stars,comment FROM tuition_ratings WHERE teacher_id=%s AND student_id=%s", (tid, g.tu["id"]))
            m = cur.fetchone()
            mine = {"stars": m[0], "comment": m[1]} if m else None
    return jsonify({"ok": True, "can_rate": can_rate, "mine": mine, "courses": courses, "reviews": reviews,
                    "teacher": {"id": t[0], "name": t[1], "username": t[2], "contact": _contact(t[3]),
                                "rating": round(float(avg), 1), "ratings": n}})


@tuition_bp.route("/api/tuition/teachers/<int:tid>/rate", methods=["POST"])
@need_user("student")
def teacher_rate(tid):
    d = request.get_json(silent=True) or {}
    stars = _int(d.get("stars"))
    if stars is None or not (1 <= stars <= 5):
        return _err("Choose 1 to 5 stars")
    comment = str(d.get("comment") or "").strip()[:500]
    with db() as (con, cur):
        cur.execute("""SELECT 1 FROM tuition_enrollments e JOIN tuition_courses c ON c.id=e.course_id
                       WHERE c.teacher_id=%s AND e.student_id=%s LIMIT 1""", (tid, g.tu["id"]))
        if not cur.fetchone():
            return _err("Join one of this teacher's courses before rating", 403)
        cur.execute("""INSERT INTO tuition_ratings(teacher_id,student_id,stars,comment) VALUES(%s,%s,%s,%s)
                       ON CONFLICT(teacher_id,student_id) DO UPDATE SET stars=EXCLUDED.stars,
                         comment=EXCLUDED.comment, updated_at=NOW()""", (tid, g.tu["id"], stars, comment))
        con.commit()
    return jsonify({"ok": True})

# ══ COURSES (programs): application, instalments, timetable ══════════════
def _clean_subjects(raw):
    """List (or comma/newline string) -> unique, trimmed subject names. Commas are stripped from names
    because applications store the chosen subjects as a comma-joined string."""
    if isinstance(raw, str):
        raw = re.split(r"[,\n]", raw)
    out, seen = [], set()
    for x in (raw if isinstance(raw, list) else [])[:40]:
        s = " ".join(str(x).replace(",", " ").split())[:60]
        if s and s.lower() not in seen:
            seen.add(s.lower()); out.append(s)
    return out


def _prog_row(cur, pid, u):
    cur.execute("""SELECT p.id,p.name,p.description,p.fee_tzs,p.advance_tzs,p.installments,p.max_students,p.status,
                          p.timetable,p.join_token,t.full_name,p.teacher_id,p.subjects,p.duration_days,p.trial_days
                   FROM tuition_programs p JOIN tuition_users t ON t.id=p.teacher_id WHERE p.id=%s""", (pid,))
    r = cur.fetchone()
    if not r: return None
    if u["role"] == "teacher" and r[11] != u["id"]: return None
    if u["role"] == "student":
        cur.execute("SELECT 1 FROM tuition_applications WHERE program_id=%s AND student_id=%s", (pid, u["id"]))
        if not cur.fetchone(): return None
    return dict(zip(("id", "name", "description", "fee", "advance", "installments", "max_students", "status",
                     "timetable", "join_token", "teacher", "teacher_id", "subjects", "duration_days", "trial_days"), r))


def _prog_vals(d, base):
    gv = lambda k: d.get(k, base.get(k))
    name = " ".join(str(gv("name") or "").split())[:120]
    fee, adv = _int(gv("fee"), 0), _int(gv("advance"), 0)
    inst, mx = _int(gv("installments"), 1), _int(gv("max_students"), 100)
    dur, trial = _int(gv("duration_days"), 90), _int(gv("trial_days"), 7)
    if not 1 <= dur <= 730: return None, "Course length must be between 1 and 730 days"
    if not 0 <= trial <= 60: return None, "Free trial must be between 0 and 60 days"
    if not name: return None, "Enter the course name"
    if fee < 0 or 0 < fee < 500: return None, "Fee must be 0 (free) or at least 500 TZS"
    if adv < 0 or 0 < adv < 500 or adv > fee: return None, "Advance must be 0, or between 500 TZS and the full fee"
    if not 1 <= inst <= 12: return None, "Instalments must be between 1 and 12"
    if not 1 <= mx <= 1000: return None, "Maximum students must be between 1 and 1000"
    status = gv("status") if gv("status") in ("open", "closed") else "open"
    return {"name": name, "description": str(gv("description") or "").strip()[:3000], "fee": fee, "advance": adv,
            "installments": inst, "max_students": mx, "status": status,
            "timetable": str(gv("timetable") or "")[:6000],
            "subjects": _clean_subjects(gv("subjects")), "duration_days":dur, "trial_days": trial,}, None


@tuition_bp.route("/api/tuition/programs", methods=["GET"])
@need_user("teacher", "student")
def programs_list():
    u = g.tu
    with db() as (con, cur):
        if u["role"] == "teacher":
            cur.execute("""SELECT p.id,p.name,p.fee_tzs,p.installments,p.status,
                  (SELECT COUNT(*) FROM tuition_applications a WHERE a.program_id=p.id AND a.status='registered'),
                  (SELECT COUNT(*) FROM tuition_applications a WHERE a.program_id=p.id AND a.status='applied'),
                  (SELECT COUNT(*) FROM tuition_courses c WHERE c.program_id=p.id)
                  FROM tuition_programs p WHERE p.teacher_id=%s ORDER BY p.id DESC""", (u["id"],))
            out = [dict(zip(("id", "name", "fee", "installments", "status", "registered", "applied", "topics"), r))
                   for r in cur.fetchall()]
        else:
            cur.execute("""SELECT p.id,p.name,p.fee_tzs,p.installments,p.status,t.full_name,a.status
                  FROM tuition_applications a JOIN tuition_programs p ON p.id=a.program_id
                  JOIN tuition_users t ON t.id=p.teacher_id WHERE a.student_id=%s ORDER BY a.created_at DESC""", (u["id"],))
            out = [dict(zip(("id", "name", "fee", "installments", "status", "teacher", "my_status"), r))
                   for r in cur.fetchall()]
    return jsonify({"ok": True, "programs": out})


@tuition_bp.route("/api/tuition/programs", methods=["POST"])
@need_user("teacher")
def program_create():
    v, err = _prog_vals(request.get_json(silent=True) or {}, {})
    if err: return _err(err)
    with db() as (con, cur):
        cur.execute("""INSERT INTO tuition_programs(teacher_id,name,description,fee_tzs,advance_tzs,installments,max_students,status,join_token,subjects,duration_days,trial_days)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,'open',%s,%s,%s,%s) RETURNING id""",
                    (g.tu["id"], v["name"], v["description"], v["fee"], v["advance"], v["installments"],
                     v["max_students"], secrets.token_urlsafe(8), Json(v["subjects"]), v["duration_days"], v["trial_days"]))
        pid = cur.fetchone()[0]; con.commit()
    return jsonify({"ok": True, "id": pid})


@tuition_bp.route("/api/tuition/programs/<int:pid>", methods=["POST"])
@need_user("teacher")
def program_update(pid):
    with db() as (con, cur):
        base = _prog_row(cur, pid, g.tu)
        if not base: return _err("Course not found", 404)
        v, err = _prog_vals(request.get_json(silent=True) or {}, base)
        if err: return _err(err)
        cur.execute("""UPDATE tuition_programs SET name=%s,description=%s,fee_tzs=%s,advance_tzs=%s,installments=%s,
                       max_students=%s,status=%s,timetable=%s,subjects=%s,duration_days=%s,trial_days=%s WHERE id=%s""",
                    (v["name"], v["description"], v["fee"], v["advance"], v["installments"], v["max_students"],
                     v["status"], v["timetable"], Json(v["subjects"]), v["duration_days"], v["trial_days"], pid))
        con.commit()
    return jsonify({"ok": True})

@tuition_bp.route("/api/tuition/programs/<int:pid>", methods=["GET"])
@need_user("teacher", "student")
def program_get(pid):
    u = g.tu
    if u["role"] == "student":
        TP.refresh_pending(pid, u["id"])
    with db() as (con, cur):
        p = _prog_row(cur, pid, u)
        if not p: return _err("Course not found", 404)
        out = {"ok": True, "topics": [], "applicants": [], "mine": None, "history": [],
               "stats": {"registered": 0, "applied": 0, "collected": 0}}
        member = u["role"] == "teacher"
        if u["role"] == "student":
            p.pop("join_token", None)
            cur.execute("SELECT status,full_name,access_until FROM tuition_applications WHERE program_id=%s AND student_id=%s", (pid, u["id"]))
            a = cur.fetchone()
            paid, cnt = TP.paid_summary(cur, pid, u["id"])
            out["mine"] = {"status": a[0], "name": a[1], "paid": paid, "count": cnt,
                           "balance": max(p["fee"] - paid, 0), "until": _iso(a[2])}
            member = a[0] == "registered"
            cur.execute("SELECT id,amount,kind,status,created_at FROM tuition_program_payments WHERE program_id=%s "
                        "AND student_id=%s ORDER BY id DESC LIMIT 10", (pid, u["id"]))
            out["history"] = [{"id": r[0], "amount": r[1], "kind": r[2], "status": r[3], "at": _iso(r[4])} for r in cur.fetchall()]
        if member:
            cur.execute("""SELECT c.id,c.subject,(SELECT COUNT(*) FROM tuition_enrollments e WHERE e.course_id=c.id),
                                  (SELECT COUNT(*) FROM tuition_sessions s WHERE s.course_id=c.id),c.prog_subject
                           FROM tuition_courses c WHERE c.program_id=%s ORDER BY c.id""", (pid,))
            topics = [{"id": r[0], "subject": r[1], "students": r[2], "sessions": r[3],
                       "prog_subject": r[4], "program_id": pid} for r in cur.fetchall()]
            if u["role"] == "student":
                mine_s = _my_subjects(cur, pid, u["id"])
                topics = [t for t in topics if not t["prog_subject"] or t["prog_subject"].lower() in mine_s]
            out["topics"] = topics
        if u["role"] == "teacher":
            cur.execute("""SELECT a.id,a.student_id,a.full_name,a.phone,a.subjects,a.note,a.status,
                  COALESCE((SELECT SUM(x.amount) FROM tuition_program_payments x WHERE x.program_id=a.program_id
                            AND x.student_id=a.student_id AND x.applied=1),0)
                  FROM tuition_applications a WHERE a.program_id=%s ORDER BY a.created_at DESC""", (pid,))
            out["applicants"] = [dict(zip(("id", "student_id", "name", "phone", "subjects", "note", "status", "paid"), r))
                                 for r in cur.fetchall()]
            for a in out["applicants"]:
                a["phone"] = ("0" + a["phone"][3:]) if a["phone"].startswith("255") else a["phone"]
            s = out["stats"]
            s["registered"] = sum(a["status"] == "registered" for a in out["applicants"])
            s["applied"] = sum(a["status"] == "applied" for a in out["applicants"])
            s["collected"] = sum(a["paid"] for a in out["applicants"])
    out["program"] = p
    return jsonify(out)


# ── public application ──────────────────────────────────────
@tuition_bp.route("/api/tuition/p/<token>", methods=["GET"])
def prog_public(token):
    with db() as (con, cur):
        cur.execute("""SELECT p.name,p.description,p.fee_tzs,p.advance_tzs,p.installments,p.status,t.full_name,
                         p.max_students,(SELECT COUNT(*) FROM tuition_applications a WHERE a.program_id=p.id),p.subjects
                       FROM tuition_programs p JOIN tuition_users t ON t.id=p.teacher_id WHERE p.join_token=%s""", (token,))
        r = cur.fetchone()
    if not r: return _err("Course not found", 404)
    return jsonify({"ok": True, "name": r[0], "description": r[1], "fee": r[2], "advance": r[3],
                    "installments": r[4], "status": r[5], "teacher": r[6], "spots": max(r[7] - r[8], 0),
                    "subjects": r[9] or []})


@tuition_bp.route("/api/tuition/p/<token>/apply", methods=["POST"])
@need_user("student")
def prog_apply(token):
    d = request.get_json(silent=True) or {}
    name = " ".join((d.get("full_name") or g.tu["full_name"] or "").split())[:80]
    phone = normalize_phone(d.get("phone"))
    if len(name) < 3: return _err("Enter your full name")
    if not phone: return _err("Enter a valid phone number, e.g. 0712345678")
    note = str(d.get("note") or "").strip()[:1000]
    raw = d.get("subjects")
    picked = re.split(r"[,\n]", raw) if isinstance(raw, str) else (raw if isinstance(raw, list) else [])
    with db() as (con, cur):
        cur.execute("SELECT id,status,max_students,advance_tzs,subjects FROM tuition_programs WHERE join_token=%s", (token,))
        p = cur.fetchone()
        if not p: return _err("Course not found", 404)
        allowed = p[4] or []
        if allowed:                                   # only subjects the teacher offered are accepted
            lookup = {a.lower(): a for a in allowed}
            chosen = []
            for x in picked:
                canon = lookup.get(" ".join(str(x).split()).lower())
                if canon and canon not in chosen: chosen.append(canon)
            if not chosen: return _err("Pick at least one subject from the list")
            subjects = ", ".join(chosen)
        else:                                         # older courses with no subject list: free text
            subjects = ", ".join(" ".join(str(x).split()) for x in picked if str(x).strip())[:300]
        cur.execute("SELECT 1 FROM tuition_applications WHERE program_id=%s AND student_id=%s", (p[0], g.tu["id"]))
        if cur.fetchone():
            cur.execute("UPDATE tuition_applications SET full_name=%s,phone=%s,subjects=%s,note=%s "
                        "WHERE program_id=%s AND student_id=%s", (name, phone, subjects, note, p[0], g.tu["id"]))
        else:
            if p[1] != "open": return _err("Applications for this course are closed", 409)
            cur.execute("SELECT COUNT(*) FROM tuition_applications WHERE program_id=%s", (p[0],))
            if cur.fetchone()[0] >= p[2]: return _err("This course is full", 409)
            cur.execute("INSERT INTO tuition_applications(program_id,student_id,full_name,phone,subjects,note) "
                        "VALUES(%s,%s,%s,%s,%s,%s)", (p[0], g.tu["id"], name, phone, subjects, note))
        if p[3] == 0:
            TP.register(cur, p[0], g.tu["id"])
        con.commit()
    return jsonify({"ok": True, "program_id": p[0]})


@tuition_bp.route("/api/tuition/programs/<int:pid>/pay", methods=["POST"])
@need_user("student")
def program_pay(pid):
    d = request.get_json(silent=True) or {}
    try:
        res = TP.start_payment(g.tu["id"], pid, d.get("amount"), d.get("phone") or "")
    except ValueError as e:
        return _err(str(e))
    except SnippeError as e:
        return _err(str(e), 502)
    return jsonify({"ok": True, **res})


@tuition_bp.route("/api/tuition/program_pay/check/<int:pay_id>", methods=["POST"])
@need_user("student")
def program_pay_check(pay_id):
    with db() as (con, cur):
        cur.execute("SELECT student_id FROM tuition_program_payments WHERE id=%s", (pay_id,))
        r = cur.fetchone()
    if not r or r[0] != g.tu["id"]:
        return _err("Payment not found", 404)
    return jsonify({"ok": True, "status": TP.finalize_payment(pay_id)})


# ── notes ───────────────────────────────────────────────────
def _notes_ok(cur, u, course_id, program_id):
    if course_id:
        c = _course(cur, course_id, u)
        if not c: return False
        return True if u["role"] == "teacher" else T.has_access(cur, u["id"], course_id, c["price"])
    if program_id:
        cur.execute("SELECT teacher_id FROM tuition_programs WHERE id=%s", (program_id,))
        r = cur.fetchone()
        if not r: return False
        if u["role"] == "teacher": return r[0] == u["id"]
        cur.execute("""SELECT 1 FROM tuition_applications a JOIN tuition_programs p ON p.id=a.program_id
                       WHERE a.program_id=%s AND a.student_id=%s AND a.status='registered'
                         AND (p.fee_tzs=0 OR a.access_until > (NOW() AT TIME ZONE 'utc'))""",
                    (program_id, u["id"]))
        return cur.fetchone() is not None
    return False


@tuition_bp.route("/api/tuition/notes", methods=["GET"])
@need_user("teacher", "student")
def notes_list():
    cid, pid = _int(request.args.get("course_id")), _int(request.args.get("program_id"))
    with db() as (con, cur):
        if not _notes_ok(cur, g.tu, cid, pid): return _err("Not allowed", 403)
        if cid:
            cur.execute("SELECT id,title,body,file_name,created_at,'','' FROM tuition_notes WHERE course_id=%s ORDER BY id DESC", (cid,))
        else:   # course level = its own notes + every topic's notes
            cur.execute("""SELECT n.id,n.title,n.body,n.file_name,n.created_at,
                                  CASE WHEN n.course_id IS NULL THEN n.subject ELSE c.prog_subject END,
                                  COALESCE(c.subject,'')
                           FROM tuition_notes n LEFT JOIN tuition_courses c ON c.id=n.course_id
                           WHERE n.program_id=%s OR c.program_id=%s ORDER BY n.id DESC""", (pid, pid))
        rows = [{"id": r[0], "title": r[1], "body": r[2], "file_name": r[3], "at": _iso(r[4]),
                 "subject": r[5] or "", "topic": r[6]} for r in cur.fetchall()]
        if pid and g.tu["role"] == "student":
            mine_s = _my_subjects(cur, pid, g.tu["id"])
            rows = [n for n in rows if not n["subject"] or n["subject"].lower() in mine_s]
    return jsonify({"ok": True, "notes": rows})


@tuition_bp.route("/api/tuition/notes", methods=["POST"])
@need_user("teacher")
def notes_create():
    cid, pid = _int(request.form.get("course_id")), _int(request.form.get("program_id"))
    title = " ".join((request.form.get("title") or "").split())[:150]
    body = (request.form.get("body") or "").strip()[:6000]
    if not title: return _err("Enter a title")
    with db() as (con, cur):
        if not _notes_ok(cur, g.tu, cid, pid): return _err("Not allowed", 403)
        subj = ""
        if not cid:
            cur.execute("SELECT subjects FROM tuition_programs WHERE id=%s", (pid,))
            allowed = cur.fetchone()[0] or []
            want = " ".join(str(request.form.get("subject") or "").split()).lower()
            subj = next((a for a in allowed if a.lower() == want), "")
        stored, orig, err = _save_upload(request.files.get("file"), DOC_EXT, 20)
        if err: return _err(err)
        if not body and not stored: return _err("Write some text or attach a file")
        cur.execute("INSERT INTO tuition_notes(course_id,program_id,title,body,file_path,file_name,subject) VALUES(%s,%s,%s,%s,%s,%s,%s)",
                    (cid if cid else None, None if cid else pid, title, body, stored, orig, subj))
        con.commit()
    return jsonify({"ok": True})


@tuition_bp.route("/api/tuition/notes/<int:nid>/file", methods=["GET"])
@need_user("teacher", "student")
def notes_file(nid):
    with db() as (con, cur):
        cur.execute("SELECT course_id,program_id,file_path,file_name FROM tuition_notes WHERE id=%s", (nid,))
        r = cur.fetchone()
        if not r or not r[2] or not _notes_ok(cur, g.tu, r[0], r[1]): return _err("Not found", 404)
    return _send_stored(r[2], r[3])


@tuition_bp.route("/api/tuition/notes/<int:nid>", methods=["DELETE"])
@need_user("teacher")
def notes_delete(nid):
    with db() as (con, cur):
        cur.execute("SELECT course_id,program_id,file_path FROM tuition_notes WHERE id=%s", (nid,))
        r = cur.fetchone()
        if not r or not _notes_ok(cur, g.tu, r[0], r[1]): return _err("Not found", 404)
        cur.execute("DELETE FROM tuition_notes WHERE id=%s", (nid,)); con.commit()
    if r[2]:
        try: os.remove(os.path.join(TUITION_FILE_DIR, os.path.basename(r[2])))
        except OSError: pass
    return jsonify({"ok": True})


# ── exams → DrDemic Mini ────────────────────────────────────
@tuition_bp.route("/api/tuition/programs/<int:pid>/exams", methods=["GET"])
@need_user("teacher")
def program_exams(pid):
    with db() as (con, cur):
        if not _prog_row(cur, pid, g.tu): return _err("Course not found", 404)
        cur.execute("""SELECT a.id,a.title,c.subject,a.max_score,
                         (SELECT COUNT(*) FROM tuition_submissions s WHERE s.assignment_id=a.id AND s.score IS NOT NULL)
                       FROM tuition_assignments a JOIN tuition_courses c ON c.id=a.course_id
                       WHERE c.program_id=%s AND a.kind='exam' ORDER BY a.id DESC""", (pid,))
        rows = [dict(zip(("id", "title", "subject", "max_score", "marked"), r)) for r in cur.fetchall()]
    return jsonify({"ok": True, "exams": rows})


@tuition_bp.route("/api/tuition/programs/<int:pid>/to_mini", methods=["POST"])
@need_user("teacher")
def program_to_mini(pid):
    d = request.get_json(silent=True) or {}
    ids = [i for i in (_int(x) for x in (d.get("assignment_ids") or [])) if i]
    try:
        res = TP.send_results(g.tu["id"], pid, d.get("title"), ids)
    except ValueError as e:
        return _err(str(e))
    return jsonify({"ok": True, **res})


@tuition_bp.route("/api/tuition/mini/open", methods=["POST"])
@need_user("teacher", "student")
def mini_open():
    u = g.tu
    with db() as (con, cur):
        if u["role"] == "student":
            cur.execute("SELECT 1 FROM tuition_applications WHERE student_id=%s AND status='registered' LIMIT 1", (u["id"],))
            if not cur.fetchone(): return _err("Register in a course first", 403)
        sess = TP.mini_session(cur, u); con.commit()
    return jsonify({"ok": True, **sess})

# ══ SOLVING SESSIONS: questions with predicted wrong answers ═════════════════
def _norm_answer(s):
    return re.sub(r"\s+", "", str(s or "")).lower().replace(",", "")


def _same_answer(a, b):
    a, b = _norm_answer(a), _norm_answer(b)
    if a == b:
        return True
    try:
        return abs(float(a) - float(b)) < 1e-9      # 66 == 66.0
    except ValueError:
        return False


def _solving(cur, sid, u):
    s = _session(cur, sid, u)
    return s if s and s["kind"] == "solving" else None


@tuition_bp.route("/api/tuition/sessions/<int:sid>/questions", methods=["POST"])
@need_user("teacher")
def question_create(sid):
    body = (request.form.get("body") or "").strip()[:3000]
    other = (request.form.get("other_feedback") or "").strip()[:1000]
    try:
        raw = json.loads(request.form.get("rules") or "[]")
    except ValueError:
        return _err("Bad answers data")
    rules = []
    for x in (raw if isinstance(raw, list) else [])[:30]:
        if not isinstance(x, dict):
            continue
        ans = str(x.get("answer") or "").strip()[:200]
        if ans:
            rules.append((ans, 1 if x.get("correct") else 0, str(x.get("feedback") or "").strip()[:1000]))
    img = request.files.get("image")
    if not body and not (img and img.filename):
        return _err("Write the question")
    if not any(r[1] for r in rules):
        return _err("Add at least one correct answer")
    with db() as (con, cur):
        if not _solving(cur, sid, g.tu):
            return _err("Solving session not found", 404)
        fname, _, err = _save_upload(img, IMG_EXT, 5)
        if err:
            return _err(err)
        cur.execute("SELECT COALESCE(MAX(position),0)+1 FROM tuition_questions WHERE session_id=%s", (sid,))
        pos = cur.fetchone()[0]
        cur.execute("INSERT INTO tuition_questions(session_id,position,body,image_file,other_feedback) "
                    "VALUES(%s,%s,%s,%s,%s) RETURNING id", (sid, pos, body, fname, other))
        qid = cur.fetchone()[0]
        for ans, ok, fb in rules:
            cur.execute("INSERT INTO tuition_answer_rules(question_id,answer,is_correct,feedback) VALUES(%s,%s,%s,%s)",
                        (qid, ans, ok, fb))
        con.commit()
    return jsonify({"ok": True, "id": qid})


@tuition_bp.route("/api/tuition/sessions/<int:sid>/questions", methods=["GET"])
@need_user("teacher", "student")
def question_list(sid):
    u = g.tu
    with db() as (con, cur):
        s = _solving(cur, sid, u)
        if not s:
            return _err("Solving session not found", 404)
        if u["role"] == "student":
            if not T.has_session_access(cur, u["id"], s):
                return _err("Payment required", 402)
            if not _started(s):
                return _err("This session opens at its start time.", 403)
        cur.execute("SELECT id,position,body,image_file IS NOT NULL,other_feedback FROM tuition_questions "
                    "WHERE session_id=%s ORDER BY position,id", (sid,))
        qs = [{"id": r[0], "position": r[1], "body": r[2], "has_image": r[3], "other_feedback": r[4]}
              for r in cur.fetchall()]
        ids = [q["id"] for q in qs]
        if u["role"] == "teacher":
            cur.execute("SELECT question_id,answer,is_correct,feedback FROM tuition_answer_rules "
                        "WHERE question_id=ANY(%s) ORDER BY id", (ids,))
            rules = {}
            for qid, a, c, f in cur.fetchall():
                rules.setdefault(qid, []).append({"answer": a, "correct": bool(c), "feedback": f})
            cur.execute("""SELECT question_id,COUNT(DISTINCT student_id),
                                  COUNT(DISTINCT student_id) FILTER (WHERE is_correct=1)
                           FROM tuition_attempts WHERE question_id=ANY(%s) GROUP BY question_id""", (ids,))
            st = {r[0]: r for r in cur.fetchall()}
            for q in qs:
                q["rules"] = rules.get(q["id"], [])
                q["tried"] = st[q["id"]][1] if q["id"] in st else 0
                q["solved"] = st[q["id"]][2] if q["id"] in st else 0
        else:
            cur.execute("""SELECT question_id,COUNT(*),COUNT(*) FILTER (WHERE is_correct=1)
                           FROM tuition_attempts WHERE student_id=%s AND question_id=ANY(%s) GROUP BY question_id""",
                        (u["id"], ids))
            cnt = {r[0]: r for r in cur.fetchall()}
            cur.execute("""SELECT DISTINCT ON (question_id) question_id,is_correct,feedback FROM tuition_attempts
                           WHERE student_id=%s AND question_id=ANY(%s) ORDER BY question_id,id DESC""", (u["id"], ids))
            last = {r[0]: r for r in cur.fetchall()}
            for q in qs:
                q.pop("other_feedback")              # students never get the answer key
                c = cnt.get(q["id"])
                q["attempts"] = c[1] if c else 0
                q["solved"] = bool(c and c[2])
                l = last.get(q["id"])
                q["last_feedback"] = l[2] if l else ""
                q["last_correct"] = bool(l and l[1])
    return jsonify({"ok": True, "questions": qs})


@tuition_bp.route("/api/tuition/questions/<int:qid>/attempt", methods=["POST"])
@need_user("student")
def question_attempt(qid):
    ans = str((request.get_json(silent=True) or {}).get("answer") or "").strip()[:200]
    if not ans:
        return _err("Type your answer")
    with db() as (con, cur):
        cur.execute("SELECT session_id,other_feedback FROM tuition_questions WHERE id=%s", (qid,))
        q = cur.fetchone()
        s = _solving(cur, q[0], g.tu) if q else None
        if not s:
            return _err("Question not found", 404)
        if s["status"] == "ended":
            return _err("This session has ended", 409)
        if not _started(s):
            return _err("This session has not started yet", 409)
        if not T.has_session_access(cur, g.tu["id"], s):
            return _err("Payment required", 402)
        cur.execute("SELECT answer,is_correct,feedback FROM tuition_answer_rules WHERE question_id=%s ORDER BY id", (qid,))
        hits = [r for r in cur.fetchall() if _same_answer(r[0], ans)]
        hit = next((h for h in hits if h[1]), hits[0] if hits else None)
        ok, fb = (bool(hit[1]), hit[2]) if hit else (False, q[1])
        if not fb:
            fb = "Correct! Well done." if ok else "Not correct. Try again."
        cur.execute("INSERT INTO tuition_attempts(question_id,student_id,answer,is_correct,feedback) VALUES(%s,%s,%s,%s,%s)",
                    (qid, g.tu["id"], ans, 1 if ok else 0, fb))
        con.commit()
    return jsonify({"ok": True, "correct": ok, "feedback": fb})


@tuition_bp.route("/api/tuition/questions/<int:qid>", methods=["DELETE"])
@need_user("teacher")
def question_delete(qid):
    with db() as (con, cur):
        cur.execute("""SELECT q.image_file FROM tuition_questions q JOIN tuition_sessions s ON s.id=q.session_id
                       JOIN tuition_courses c ON c.id=s.course_id WHERE q.id=%s AND c.teacher_id=%s""",
                    (qid, g.tu["id"]))
        r = cur.fetchone()
        if not r:
            return _err("Question not found", 404)
        cur.execute("DELETE FROM tuition_questions WHERE id=%s", (qid,))
        con.commit()
    if r[0]:
        try: os.remove(os.path.join(TUITION_FILE_DIR, os.path.basename(r[0])))
        except OSError: pass
    return jsonify({"ok": True})


@tuition_bp.route("/api/tuition/questions/<int:qid>/image", methods=["GET"])
@need_user("teacher", "student")
def question_image(qid):
    with db() as (con, cur):
        cur.execute("SELECT session_id,image_file FROM tuition_questions WHERE id=%s", (qid,))
        r = cur.fetchone()
        s = _session(cur, r[0], g.tu) if r and r[1] else None
        if s and g.tu["role"] == "student" and not T.has_session_access(cur, g.tu["id"], s):
            s = None
    return _send_stored(r[1]) if s else _err("Not found", 404)


@tuition_bp.route("/api/tuition/sessions/<int:sid>/attempts", methods=["GET"])
@need_user("teacher")
def attempts_list(sid):
    stid = _int(request.args.get("student_id"))
    with db() as (con, cur):
        if not _solving(cur, sid, g.tu):
            return _err("Solving session not found", 404)
        cur.execute("""SELECT q.position,a.answer,a.is_correct FROM tuition_attempts a
                       JOIN tuition_questions q ON q.id=a.question_id
                       WHERE q.session_id=%s AND a.student_id=%s ORDER BY a.id DESC LIMIT 40""", (sid, stid))
        rows = [{"position": r[0], "answer": r[1], "correct": bool(r[2])} for r in cur.fetchall()]
    return jsonify({"ok": True, "attempts": rows})