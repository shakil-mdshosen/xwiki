"""Follow Wikimedia's global RecentChanges stream and store events by tracked users.

Run as a Toolforge continuous job. It resumes from the last stored stream position
after a restart and writes a heartbeat the dashboard uses to show stream health.
"""
import json
import logging
import os
import time
from datetime import datetime, timezone

import requests
from dotenv import load_dotenv

import db
from users import canonical_username

load_dotenv()

STREAM_URL = os.getenv("EVENTSTREAM_URL", "https://stream.wikimedia.org/v2/stream/recentchange")
USER_AGENT = os.getenv("USER_AGENT", "xwiki/2.0 (https://xwiki.toolforge.org; User:MdsShakil)")
TRACKED_REFRESH_SEC = int(os.getenv("TRACKED_REFRESH_SEC", "30"))
CHECKPOINT_SEC = int(os.getenv("CHECKPOINT_SEC", "5"))
SKIP_TYPES = {"categorize"}  # category membership noise

log = logging.getLogger("xwiki.consumer")


def sse_events(response):
    """Yield (event_id, data) pairs from a text/event-stream response."""
    event_id, data = None, []
    for raw in response.iter_lines(decode_unicode=True):
        if raw is None:
            continue
        if raw == "":
            if data:
                yield event_id, "\n".join(data)
            data = []
            continue
        if raw.startswith(":"):
            continue
        field, _, value = raw.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "data":
            data.append(value)
        elif field == "id":
            event_id = value


def to_row(ev):
    rev = ev.get("revision") or {}
    length = ev.get("length") or {}
    return {
        "meta_id": ev["meta"]["id"],
        "wiki": ev.get("wiki", ""),
        "server_url": ev.get("server_url", ""),
        "namespace": ev.get("namespace"),
        "title": ev.get("title") or "",
        "user": canonical_username(ev.get("user")),
        "type": ev.get("type", ""),
        "log_type": ev.get("log_type"),
        "log_action": ev.get("log_action"),
        "rev_new": rev.get("new"),
        "rev_old": rev.get("old"),
        "len_old": length.get("old"),
        "len_new": length.get("new"),
        "minor": 1 if ev.get("minor") else 0,
        "bot": 1 if ev.get("bot") else 0,
        "comment": ev.get("comment"),
        "ts": datetime.fromtimestamp(ev["timestamp"], timezone.utc).replace(tzinfo=None),
    }


def load_tracked(cur):
    cur.execute("SELECT username FROM tracked_users")
    return {r["username"] for r in cur.fetchall()}


def run_once(conn):
    with conn.cursor() as cur:
        tracked = load_tracked(cur)
        last_id = db.get_state(cur, "last_event_id")
    headers = {"User-Agent": USER_AGENT, "Accept": "text/event-stream"}
    if last_id:
        headers["Last-Event-ID"] = last_id
    log.info("connecting (tracking %d users, resume=%s)", len(tracked), bool(last_id))

    with requests.get(STREAM_URL, headers=headers, stream=True, timeout=(10, 60)) as resp:
        resp.raise_for_status()
        pending, seen = [], 0
        last_checkpoint = last_refresh = time.monotonic()
        current_id = last_id
        for event_id, data in sse_events(resp):
            seen += 1
            current_id = event_id or current_id
            try:
                ev = json.loads(data)
            except ValueError:
                continue
            if ev.get("meta", {}).get("domain") == "canary" or ev.get("type") in SKIP_TYPES:
                continue
            if canonical_username(ev.get("user")) in tracked and "timestamp" in ev:
                pending.append(to_row(ev))

            now = time.monotonic()
            # flush matches and the stream position every few seconds, not per event
            if now - last_checkpoint >= CHECKPOINT_SEC or len(pending) >= 50:
                conn.ping(reconnect=True)
                with conn.cursor() as cur:
                    if pending:
                        db.insert_events(cur, pending)
                        log.info("stored %d event(s)", len(pending))
                        pending = []
                    if current_id:
                        db.set_state(cur, "last_event_id", current_id)
                    db.set_state(cur, "heartbeat", json.dumps({
                        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "rate": round(seen / max(now - last_checkpoint, 1e-6), 1),
                        "stream_dt": ev.get("meta", {}).get("dt"),
                    }))
                last_checkpoint, seen = now, 0
            if now - last_refresh >= TRACKED_REFRESH_SEC:
                with conn.cursor() as cur:
                    tracked = load_tracked(cur)
                last_refresh = now


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db.ensure_schema()
    delay = 2
    while True:
        conn = None
        try:
            conn = db.connect()
            run_once(conn)
            delay = 2  # the server closes streams periodically; reconnect promptly
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (400, 416):
                log.warning("stored stream position rejected, starting from now")
                with db.connection() as c2, c2.cursor() as cur:
                    cur.execute("DELETE FROM state WHERE name='last_event_id'")
            else:
                log.exception("stream error")
        except Exception:
            log.exception("consumer error")
        finally:
            if conn:
                conn.close()
        time.sleep(delay)
        delay = min(delay * 2, 60)


if __name__ == "__main__":
    main()
