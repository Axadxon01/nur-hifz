import json
import os
from datetime import datetime, timedelta, timezone

VAPID_PUBLIC = os.getenv("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE = os.getenv("VAPID_PRIVATE_KEY", "")
VAPID_SUB = os.getenv("VAPID_SUBJECT", "mailto:admin@example.com")
ENABLED = bool(VAPID_PUBLIC and VAPID_PRIVATE)

MESSAGES = [
    "Bugungi takrorlash vaqti keldi. Bir necha daqiqa yetarli.",
    "Streakni uzmang: bugun kamida bitta duoni takrorlang.",
    "Nur Hifz: bugungi yodlash sizni kutmoqda.",
]


def local_now(sub, now_utc):
    return now_utc + timedelta(minutes=sub.tz_min)


def is_due(sub, now_utc, studied_today=False):
    """Due when the local clock passed the reminder time (within 2h window), once per local day."""
    ln = local_now(sub, now_utc)
    day = ln.strftime("%Y-%m-%d")
    if sub.last_sent == day or studied_today:
        return False
    try:
        h, m = map(int, sub.remind.split(":"))
    except Exception:
        return False
    delta = (ln.hour * 60 + ln.minute) - (h * 60 + m)
    return 0 <= delta < 120


def send(sub, text):
    from pywebpush import WebPushException, webpush
    try:
        webpush(subscription_info=sub.sub, data=json.dumps({"title": "Nur Hifz", "body": text}),
                vapid_private_key=VAPID_PRIVATE, vapid_claims={"sub": VAPID_SUB})
        return True
    except WebPushException as e:
        code = getattr(e.response, "status_code", None)
        return False if code in (404, 410) else None  # False=gone, None=temporary error


def run_once(db, now_utc=None, sender=send):
    from .models import Progress, PushSub
    now_utc = now_utc or datetime.now(timezone.utc)
    sent = 0
    for s in db.query(PushSub).all():
        studied = False
        if s.user_id:
            p = db.get(Progress, s.user_id)
            local_day = str(int((now_utc.timestamp() + s.tz_min * 60) // 86400))
            studied = bool(p and local_day in (p.data or {}).get("days", {}))
        if not is_due(s, now_utc, studied):
            continue
        r = sender(s, MESSAGES[now_utc.toordinal() % len(MESSAGES)])
        if r is False:
            db.delete(s)
        elif r:
            s.last_sent = local_now(s, now_utc).strftime("%Y-%m-%d")
            sent += 1
    db.commit()
    return sent
