"""xwiki web app: cross-wiki activity of tracked users, behind Wikimedia OAuth 2.0."""
import functools
import json
import math
import os
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlencode

import requests
from authlib.integrations.flask_client import OAuth
from dotenv import load_dotenv
from flask import (Flask, abort, flash, g, jsonify, redirect, render_template, request, session,
                   url_for)
from werkzeug.middleware.proxy_fix import ProxyFix

import db
from users import canonical_username

load_dotenv()

DEV = os.getenv("XWIKI_DEV") == "1"  # local development only: enables /dev-login

app = Flask(__name__)
# Toolforge terminates HTTPS at its front proxy; trust its headers so external URLs are https://
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

secret = os.getenv("FLASK_SECRET_KEY")
if not secret:
    if not DEV:
        raise RuntimeError("FLASK_SECRET_KEY must be set (every worker needs the same key)")
    secret = "dev-only-secret"
app.config.update(
    SECRET_KEY=secret,
    SESSION_COOKIE_SECURE=not DEV,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=7),
)

OAUTH_BASE = os.getenv("OAUTH_BASE", "https://meta.wikimedia.org/w/rest.php/oauth2")
oauth = OAuth(app)
oauth.register(
    name="wikimedia",
    client_id=os.getenv("OAUTH_CLIENT_ID"),
    client_secret=os.getenv("OAUTH_CLIENT_SECRET"),
    authorize_url=f"{OAUTH_BASE}/authorize",
    access_token_url=f"{OAUTH_BASE}/access_token",
    client_kwargs={"token_endpoint_auth_method": "client_secret_post",
                   **({"scope": os.getenv("OAUTH_SCOPE")} if os.getenv("OAUTH_SCOPE") else {})},
)

# Super admins are set only through configuration, so nobody can remove or demote them from the web.
SUPERADMINS = {canonical_username(u) for u in os.getenv("XWIKI_SUPERADMINS", "").split(",") if u.strip()}
db.ensure_schema()

# viewer: sees activity · admin: also manages tracked accounts and viewers
# superadmin: also manages admins (adds, removes, promotes, demotes)
LEVEL = {None: 0, "viewer": 1, "admin": 2, "superadmin": 3}
ROLE_NAMES = {"viewer": "Viewer", "admin": "Admin", "superadmin": "Super admin"}

USER_AGENT = os.getenv("USER_AGENT", "xwiki/2.0 (https://xwiki.toolforge.org; User:MdsShakil)")
PAGE_SIZE = 50
TYPES = {"edit": "Edit", "new": "New page", "log": "Log"}


# --------------------------------------------------------------------------- auth

@app.before_request
def load_user():
    g.user, g.role = session.get("username"), None
    if g.user:
        with db.connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT role FROM allowed_users WHERE username=%s", (g.user,))
            row = cur.fetchone()
        g.role = "superadmin" if g.user in SUPERADMINS else (row["role"] if row else None)
    if request.method == "POST" and request.endpoint not in ("oauth_callback",):
        if not secrets.compare_digest(request.form.get("csrf", ""), session.get("csrf", "-")):
            abort(400, "Your session expired. Reload the page and try again.")


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def requires(role="viewer"):
    def deco(view):
        @functools.wraps(view)
        def wrapper(*a, **kw):
            if not g.user:
                return redirect(url_for("login_page", next=request.full_path.rstrip("?")))
            if g.role is None:
                return render_template("denied.html"), 403
            if LEVEL[g.role] < LEVEL[role]:
                abort(403, "Your role doesn't allow this.")
            return view(*a, **kw)
        return wrapper
    return deco


@app.route("/login")
def login_page():
    if g.user and g.role:
        return redirect(url_for("index"))
    return render_template("login.html", next=request.args.get("next", ""))


@app.route("/login/start")
def login_start():
    nxt = request.args.get("next", "")
    session["next"] = nxt if nxt.startswith("/") and not nxt.startswith("//") else "/"
    redirect_uri = os.getenv("OAUTH_REDIRECT_URI") or url_for("oauth_callback", _external=True)
    return oauth.wikimedia.authorize_redirect(redirect_uri)


@app.route("/oauth/callback")
def oauth_callback():
    if "error" in request.args:
        flash("Sign-in was cancelled.", "error")
        return redirect(url_for("login_page"))
    token = oauth.wikimedia.authorize_access_token()
    profile = oauth.wikimedia.get(f"{OAUTH_BASE}/resource/profile", token=token).json()
    session.clear()
    session.permanent = True
    session["username"] = canonical_username(profile["username"])
    return redirect(session.pop("next", None) or url_for("index"))


@app.route("/dev-login")
def dev_login():
    if not DEV:
        abort(404)
    session.clear()
    session["username"] = canonical_username(request.args.get("user", "Dev"))
    return redirect(url_for("index"))


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login_page"))


# --------------------------------------------------------------------------- helpers

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def parse_date(value, end=False):
    try:
        d = datetime.strptime(value, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return d + timedelta(days=1) if end else d


def stream_status(cur):
    raw = db.get_state(cur, "heartbeat")
    if not raw:
        return {"state": "never", "label": "Consumer has not run yet"}
    hb = json.loads(raw)
    at = datetime.fromisoformat(hb["at"]).replace(tzinfo=None)
    age = (utcnow() - at).total_seconds()
    state = "live" if age < 120 else "stalled"
    return {"state": state, "age": age, "at": at, "rate": hb.get("rate"),
            "label": "Stream live" if state == "live" else "Stream stalled"}


@app.context_processor
def inject():
    def link(**changes):
        args = {k: v for k, v in request.args.items() if v}
        args.update({k: v for k, v in changes.items()})
        args = {k: v for k, v in args.items() if v not in (None, "")}
        return f"{request.path}?{urlencode(args)}" if args else request.path

    role = g.get("role")
    return {"user": g.get("user"), "role": role, "csrf_token": csrf_token, "link": link, "TYPES": TYPES,
            "is_admin": LEVEL[role] >= LEVEL["admin"], "is_superadmin": role == "superadmin",
            "ROLE_NAMES": ROLE_NAMES, "can_manage": can_manage}


@app.template_filter("wikilink")
def wikilink(title):
    return quote((title or "").replace(" ", "_"), safe="/:")


@app.template_filter("initials")
def initials(name):
    parts = [p for p in (name or "?").split() if p]
    return "".join(p[0] for p in parts[:2]).upper() or "?"


@app.template_filter("asdt")
def asdt(value):
    """ISO string for a datetime from MariaDB."""
    return value.isoformat() if isinstance(value, datetime) else str(value or "").replace(" ", "T")


@app.template_filter("dayname")
def dayname(day, now):
    if day == now.date():
        return "Today"
    if day == now.date() - timedelta(days=1):
        return "Yesterday"
    return f"{day:%A}, {day.day} {day:%B %Y}"


@app.template_filter("hue")
def hue(name):
    return sum(ord(c) * (i + 1) for i, c in enumerate(name or "")) % 360


def global_account(name):
    """Exact name of the global (SUL) account, None if it doesn't exist, or the input if the check fails."""
    try:
        r = requests.get("https://meta.wikimedia.org/w/api.php", timeout=6, headers={"User-Agent": USER_AGENT},
                         params={"action": "query", "meta": "globaluserinfo", "guiuser": name,
                                 "format": "json", "formatversion": "2"})
        info = r.json()["query"]["globaluserinfo"]
    except Exception:
        return name  # don't block admins if Meta-Wiki is unreachable
    return None if info.get("missing") else info.get("name", name)


def can_manage(target_role, new_role=None):
    """Whether the signed-in user may add, change or remove an account that currently has target_role.

    target_role is None for an account without access yet; new_role is None for a removal.
    """
    actor = g.get("role")
    if target_role == "superadmin" or new_role == "superadmin":
        return False  # configuration only
    if actor == "superadmin":
        return True
    if actor == "admin":
        return target_role in (None, "viewer") and new_role in (None, "viewer")
    return False


def current_role(cur, name):
    if name in SUPERADMINS:
        return "superadmin"
    cur.execute("SELECT role FROM allowed_users WHERE username=%s", (name,))
    row = cur.fetchone()
    return row["role"] if row else None


# --------------------------------------------------------------------------- views

@app.route("/")
@requires("viewer")
def index():
    f = {
        "user": canonical_username(request.args.get("user", "")),
        "wiki": request.args.get("wiki", "").strip(),
        "type": request.args.get("type", "") if request.args.get("type") in TYPES else "",
        "q": request.args.get("q", "").strip(),
        "from": request.args.get("from", ""),
        "to": request.args.get("to", ""),
    }
    page = request.args.get("page", "1")
    page = max(1, int(page)) if page.isdigit() else 1

    where, params = [], []
    if f["user"]:
        where.append("user = %s"); params.append(f["user"])
    if f["wiki"]:
        where.append("wiki = %s"); params.append(f["wiki"])
    if f["type"]:
        where.append("type = %s"); params.append(f["type"])
    if f["q"]:
        where.append("(title LIKE %s OR comment LIKE %s)"); params += [f"%{f['q']}%"] * 2
    if (d := parse_date(f["from"])):
        where.append("ts >= %s"); params.append(d)
    if (d := parse_date(f["to"], end=True)):
        where.append("ts < %s"); params.append(d)
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""

    now = utcnow()
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) AS n FROM events {where_sql}", params)
        total = cur.fetchone()["n"]
        pages = max(1, math.ceil(total / PAGE_SIZE))
        page = min(page, pages)
        cur.execute(f"""SELECT * FROM events {where_sql} ORDER BY ts DESC, id DESC
                        LIMIT %s OFFSET %s""", params + [PAGE_SIZE, (page - 1) * PAGE_SIZE])
        rows = cur.fetchall()

        cur.execute("""SELECT t.username, t.note,
                          (SELECT COUNT(*) FROM events e WHERE e.user = t.username AND e.ts >= %s) AS week,
                          (SELECT MAX(ts) FROM events e WHERE e.user = t.username) AS last_seen
                       FROM tracked_users t ORDER BY t.username""", (now - timedelta(days=7),))
        tracked = cur.fetchall()
        cur.execute("SELECT COUNT(*) AS n FROM events WHERE ts >= %s", (now - timedelta(days=1),))
        day = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n, COUNT(DISTINCT wiki) AS w FROM events WHERE ts >= %s",
                    (now - timedelta(days=7),))
        week = cur.fetchone()
        cur.execute("SELECT wiki, COUNT(*) AS n FROM events GROUP BY wiki ORDER BY n DESC LIMIT 200")
        wikis = cur.fetchall()
        status = stream_status(cur)

    groups = []
    for r in rows:
        day_key = r["ts"].date()
        if not groups or groups[-1][0] != day_key:
            groups.append((day_key, []))
        groups[-1][1].append(r)

    return render_template("index.html", f=f, groups=groups, total=total, page=page, pages=pages,
                           tracked=tracked, wikis=wikis, status=status, now=now,
                           stats={"day": day, "week": week["n"], "wikis": week["w"], "tracked": len(tracked)})


@app.route("/tracked", methods=["GET", "POST"])
@requires("admin")
def tracked_users():
    with db.connection() as conn, conn.cursor() as cur:
        if request.method == "POST":
            name = canonical_username(request.form.get("username"))
            exact = global_account(name) if name else None
            if not name:
                flash("Enter a username.", "error")
            elif exact is None:
                flash(f"No global account named “{name}”. Usernames are case-sensitive after the first letter.", "error")
            else:
                name = exact
                db.upsert_tracked(cur, name, request.form.get("note", "").strip()[:255] or None, g.user)
                flash(f"Now tracking {name}. New activity appears within a minute.", "success")
            return redirect(url_for("tracked_users"))
        cur.execute("""SELECT t.*, (SELECT COUNT(*) FROM events e WHERE e.user = t.username) AS events,
                              (SELECT MAX(ts) FROM events e WHERE e.user = t.username) AS last_seen
                       FROM tracked_users t ORDER BY t.username""")
        rows = cur.fetchall()
    return render_template("tracked.html", rows=rows)


@app.post("/tracked/remove")
@requires("admin")
def tracked_remove():
    name = canonical_username(request.form.get("username"))
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM tracked_users WHERE username=%s", (name,))
        if request.form.get("purge") == "1":
            cur.execute("DELETE FROM events WHERE user=%s", (name,))
    flash(f"Stopped tracking {name}.", "success")
    return redirect(url_for("tracked_users"))


@app.route("/access", methods=["GET", "POST"])
@requires("admin")
def access():
    with db.connection() as conn, conn.cursor() as cur:
        if request.method == "POST":
            name = canonical_username(request.form.get("username"))
            new_role = request.form.get("role", "viewer")
            if new_role not in ("viewer", "admin"):
                abort(400, "Unknown role.")
            target = current_role(cur, name) if name else None
            if not name:
                flash("Enter a username.", "error")
            elif name == g.user:
                flash("You can't change your own access.", "error")
            elif target == new_role:
                flash(f"{name} is already {ROLE_NAMES[new_role].lower()}.", "error")
            elif not can_manage(target, new_role):
                abort(403, f"Only a super admin can make that change for {name}.")
            else:
                exact = global_account(name) if target is None else name
                if exact is None:
                    flash(f"No global account named \u201c{name}\u201d. Usernames are case-sensitive after the first letter.", "error")
                else:
                    db.upsert_allowed(cur, exact, new_role, g.user)
                    verb = "can now sign in" if target is None else "is now"
                    flash(f"{exact} {verb} as {ROLE_NAMES[new_role].lower()}.", "success")
            return redirect(url_for("access"))
        cur.execute("SELECT * FROM allowed_users ORDER BY FIELD(role, 'admin', 'viewer'), username")
        rows = [r for r in cur.fetchall() if r["username"] not in SUPERADMINS]
    supers = [{"username": u, "role": "superadmin", "added_by": None} for u in sorted(SUPERADMINS)]
    return render_template("access.html", rows=supers + rows)


@app.post("/access/remove")
@requires("admin")
def access_remove():
    name = canonical_username(request.form.get("username"))
    with db.connection() as conn, conn.cursor() as cur:
        target = current_role(cur, name)
        if name == g.user:
            flash("You can't remove your own access.", "error")
        elif target is None:
            flash(f"{name} has no access.", "error")
        elif not can_manage(target):
            abort(403, f"Only a super admin can remove {name}.")
        else:
            cur.execute("DELETE FROM allowed_users WHERE username=%s", (name,))
            flash(f"Removed access for {name}.", "success")
    return redirect(url_for("access"))


@app.route("/healthz")
def healthz():
    with db.connection() as conn, conn.cursor() as cur:
        s = stream_status(cur)
    return jsonify(state=s["state"], age_seconds=s.get("age")), 200


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
def error(e):
    return render_template("error.html", code=e.code, message=e.description), e.code


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "8000")), debug=DEV)
