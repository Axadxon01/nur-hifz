import asyncio
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from . import push as P
from . import tg as TG
from .db import Base, SessionLocal, engine, get_db
from .models import Content, Group, Member, Progress, PushSub, User
from .security import RateLimit, hash_password, make_token, read_token, verify_password
from .sync import merge, sanitize

ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")
FRONTEND = Path(os.getenv("FRONTEND_DIR", Path(__file__).resolve().parents[2] / "frontend"))
SEED = Path(__file__).resolve().parents[1] / "seed"
auth_limit = RateLimit(10, 60)


def seed():
    rows = []
    for f in sorted(SEED.glob("*.json")):
        rows += json.loads(f.read_text(encoding="utf-8"))
    hf = FRONTEND / "hadith1000.json"
    if hf.is_file():
        for h in json.loads(hf.read_text(encoding="utf-8")).get("items", []):
            d = {"id": h["id"], "kind": "h", **{k: h[k] for k in ("no", "rawi", "tag", "kitob", "ar", "uz", "en") if k in h}}
            rows.append({"kind": "hadith", "slug": h["id"], "title": h.get("tag", ""),
                         "search": " ".join([h.get("uz", ""), h.get("en", ""), h.get("tag", ""), h.get("kitob", ""), h.get("rawi", "")]), "data": d})
    with SessionLocal() as db:
        have = set(db.scalars(select(Content.slug)).all())
        n = 0
        for row in rows:
            if row["slug"] in have:
                continue
            have.add(row["slug"])
            db.add(Content(kind=row["kind"], slug=row["slug"], title=row.get("title", ""),
                           search=row.get("search", "").lower(), data=row["data"], verified=False))
            n += 1
        if n:
            db.commit()


async def push_loop():
    while True:
        await asyncio.sleep(60)
        try:
            with SessionLocal() as db:
                await asyncio.to_thread(P.run_once, db)
        except Exception as e:  # keep the loop alive
            print("push loop error:", e)


@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(engine)
    seed()
    if TG.ENABLED:
        asyncio.create_task(asyncio.to_thread(lambda: print('telegram setup:', TG.setup())))
    task = asyncio.create_task(push_loop()) if P.ENABLED else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="Nur Hifz API", lifespan=lifespan)


# ---------- helpers ----------
def current_user(authorization: str = Header(default=""), db: Session = Depends(get_db)) -> User:
    uid = read_token(authorization.removeprefix("Bearer ").strip()) if authorization else None
    user = db.get(User, uid) if uid else None
    if not user:
        raise HTTPException(401, "Kirish talab qilinadi")
    return user


def admin(x_admin_token: str = Header(default="")):
    if not ADMIN_TOKEN or not secrets.compare_digest(x_admin_token, ADMIN_TOKEN):
        raise HTTPException(403, "Admin ruxsati yo'q")


def ip(req: Request) -> str:
    return (req.headers.get("x-forwarded-for") or req.client.host or "?").split(",")[0].strip()


def user_out(u: User):
    return {"id": u.id, "email": u.email, "name": u.name, "show_in_board": u.show_in_board, "xp": u.xp, "streak": u.streak}


# ---------- schemas ----------
class Reg(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(default="", max_length=60)


class Login(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class MePatch(BaseModel):
    name: str | None = Field(default=None, max_length=60)
    show_in_board: bool | None = None


class SyncIn(BaseModel):
    state: dict


class GroupIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)


class JoinIn(BaseModel):
    code: str = Field(min_length=4, max_length=10)


class ContentIn(BaseModel):
    kind: str = Field(max_length=20)
    slug: str = Field(max_length=80, pattern=r"^[a-z0-9_-]+$")
    title: str = ""
    search: str = ""
    data: dict
    verified: bool = False
    verified_by: str = ""


class VerifyIn(BaseModel):
    verified: bool
    by: str = Field(default="", max_length=120)


class SubIn(BaseModel):
    subscription: dict
    time: str = Field(default="20:00", pattern=r"^\d{2}:\d{2}$")
    tz_min: int = Field(default=300, ge=-840, le=840)


# ---------- api ----------
@app.get("/api/health")
def health():
    return {"ok": True, "telegram": TG.ENABLED}


@app.post("/api/auth/register")
def register(b: Reg, req: Request, db: Session = Depends(get_db)):
    if not auth_limit.ok("r" + ip(req)):
        raise HTTPException(429, "Juda ko'p urinish. Biroz kuting")
    email = b.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "Bu email ro'yxatdan o'tgan")
    u = User(email=email, name=b.name.strip(), pw_hash=hash_password(b.password))
    db.add(u)
    db.commit()
    return {"token": make_token(u.id), "user": user_out(u)}


class TgIn(BaseModel):
    init_data: str = Field(max_length=4096)


@app.post("/api/auth/telegram")
def auth_telegram(b: TgIn, req: Request, db: Session = Depends(get_db)):
    if not TG.ENABLED:
        raise HTTPException(503, "Telegram bot sozlanmagan")
    if not auth_limit.ok("t" + ip(req)):
        raise HTTPException(429, "Juda ko'p urinish. Biroz kuting")
    tu = TG.verify_init_data(b.init_data)
    if not tu:
        raise HTTPException(401, "Telegram ma'lumoti yaroqsiz")
    email = f"tg{tu['id']}@telegram.invalid"
    u = db.scalar(select(User).where(User.email == email))
    if not u:
        name = (tu.get("first_name") or tu.get("username") or "Telegram")[:60]
        u = User(email=email, name=name, pw_hash=hash_password(secrets.token_urlsafe(32)))
        db.add(u)
        db.commit()
    return {"token": make_token(u.id), "user": user_out(u)}


@app.post("/api/tg/webhook")
async def tg_webhook(req: Request, x_telegram_bot_api_secret_token: str = Header(default="")):
    if not TG.ENABLED or not secrets.compare_digest(x_telegram_bot_api_secret_token, TG.webhook_secret()):
        raise HTTPException(403, "Ruxsat yo'q")
    try:
        upd = await req.json()
    except Exception:
        return {"ok": True}
    await asyncio.to_thread(TG.handle_update, upd, FRONTEND)
    return {"ok": True}


@app.post("/api/auth/login")
def login(b: Login, req: Request, db: Session = Depends(get_db)):
    if not auth_limit.ok("l" + ip(req)):
        raise HTTPException(429, "Juda ko'p urinish. Biroz kuting")
    u = db.scalar(select(User).where(User.email == b.email.lower()))
    if not u or not verify_password(b.password, u.pw_hash):
        raise HTTPException(401, "Email yoki parol noto'g'ri")
    return {"token": make_token(u.id), "user": user_out(u)}


@app.get("/api/me")
def me(u: User = Depends(current_user)):
    return user_out(u)


@app.patch("/api/me")
def patch_me(b: MePatch, u: User = Depends(current_user), db: Session = Depends(get_db)):
    if b.name is not None:
        u.name = b.name.strip()
    if b.show_in_board is not None:
        u.show_in_board = b.show_in_board
    db.add(u)
    db.commit()
    return user_out(u)


@app.delete("/api/me")
def delete_me(u: User = Depends(current_user), db: Session = Depends(get_db)):
    db.query(Member).filter(Member.user_id == u.id).delete()
    db.query(PushSub).filter(PushSub.user_id == u.id).delete()
    db.query(Group).filter(Group.owner_id == u.id).delete()
    db.delete(u)
    db.commit()
    return {"deleted": True}


@app.get("/api/sync")
def get_sync(u: User = Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(Progress, u.id)
    return {"state": p.data if p else {}, "updated": p.updated.isoformat() if p else None}


@app.put("/api/sync")
def put_sync(b: SyncIn, u: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        client = sanitize(b.state)
    except (TypeError, ValueError):
        raise HTTPException(422, "Noto'g'ri holat formati")
    p = db.get(Progress, u.id)
    merged = merge(p.data if p else {}, client)
    if p:
        p.data = merged
    else:
        db.add(Progress(user_id=u.id, data=merged))
    u.xp, u.streak = merged["xp"], merged["streak"]
    db.add(u)
    db.commit()
    return {"state": merged}


@app.get("/api/leaderboard")
def leaderboard(limit: int = Query(20, ge=1, le=50), db: Session = Depends(get_db)):
    rows = db.scalars(select(User).where(User.show_in_board.is_(True)).order_by(User.xp.desc()).limit(limit)).all()
    return [{"rank": i + 1, "name": r.name or "Foydalanuvchi", "xp": r.xp, "streak": r.streak} for i, r in enumerate(rows)]


@app.post("/api/groups")
def new_group(b: GroupIn, u: User = Depends(current_user), db: Session = Depends(get_db)):
    code = secrets.token_hex(3).upper()
    g = Group(name=b.name.strip(), code=code, owner_id=u.id)
    db.add(g)
    db.flush()
    db.add(Member(group_id=g.id, user_id=u.id))
    db.commit()
    return {"id": g.id, "name": g.name, "code": g.code}


@app.post("/api/groups/join")
def join_group(b: JoinIn, u: User = Depends(current_user), db: Session = Depends(get_db)):
    g = db.scalar(select(Group).where(Group.code == b.code.upper().strip()))
    if not g:
        raise HTTPException(404, "Guruh topilmadi")
    if not db.scalar(select(Member.id).where(Member.group_id == g.id, Member.user_id == u.id)):
        db.add(Member(group_id=g.id, user_id=u.id))
        db.commit()
    return {"id": g.id, "name": g.name, "code": g.code}


@app.get("/api/groups")
def my_groups(u: User = Depends(current_user), db: Session = Depends(get_db)):
    out = []
    for g in db.scalars(select(Group).join(Member, Member.group_id == Group.id).where(Member.user_id == u.id)):
        users = db.scalars(select(User).join(Member, Member.user_id == User.id).where(Member.group_id == g.id)
                           .order_by(User.xp.desc())).all()
        out.append({"id": g.id, "name": g.name, "code": g.code, "owner": g.owner_id == u.id,
                    "members": [{"name": m.name or "Foydalanuvchi", "xp": m.xp, "streak": m.streak} for m in users]})
    return out


@app.delete("/api/groups/{gid}/leave")
def leave_group(gid: int, u: User = Depends(current_user), db: Session = Depends(get_db)):
    db.query(Member).filter(Member.group_id == gid, Member.user_id == u.id).delete()
    db.commit()
    return {"left": True}


def content_out(c: Content):
    return {"id": c.id, "kind": c.kind, "slug": c.slug, "title": c.title, "data": c.data,
            "verified": c.verified, "verified_by": c.verified_by, "updated": c.updated.isoformat()}


@app.get("/api/content")
def list_content(kind: str = "", q: str = "", verified: bool | None = None,
                 limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    st = select(Content)
    if kind:
        st = st.where(Content.kind == kind)
    if verified is not None:
        st = st.where(Content.verified.is_(verified))
    if q.strip():
        like = f"%{re.sub(r'[%_]', '', q.strip().lower())}%"
        st = st.where(or_(Content.search.like(like), Content.title.ilike(like)))
    total = db.scalar(select(func.count()).select_from(st.subquery()))
    rows = db.scalars(st.order_by(Content.id).limit(limit).offset(offset)).all()
    return {"total": total, "items": [content_out(c) for c in rows]}


@app.get("/api/content/{slug}")
def one_content(slug: str, db: Session = Depends(get_db)):
    c = db.scalar(select(Content).where(Content.slug == slug))
    if not c:
        raise HTTPException(404, "Topilmadi")
    return content_out(c)


@app.post("/api/admin/content", dependencies=[Depends(admin)])
def admin_add(b: ContentIn, db: Session = Depends(get_db)):
    if db.scalar(select(Content.id).where(Content.slug == b.slug)):
        raise HTTPException(409, "Bu slug mavjud")
    c = Content(kind=b.kind, slug=b.slug, title=b.title, search=(b.search or b.title).lower(), data=b.data,
                verified=b.verified, verified_by=b.verified_by)
    db.add(c)
    db.commit()
    return content_out(c)


@app.put("/api/admin/content/{slug}", dependencies=[Depends(admin)])
def admin_edit(slug: str, b: ContentIn, db: Session = Depends(get_db)):
    c = db.scalar(select(Content).where(Content.slug == slug))
    if not c:
        raise HTTPException(404, "Topilmadi")
    c.kind, c.title, c.data = b.kind, b.title, b.data
    c.search = (b.search or b.title).lower()
    c.verified, c.verified_by = False, ""  # editing text invalidates review
    db.commit()
    return content_out(c)


@app.post("/api/admin/content/{slug}/verify", dependencies=[Depends(admin)])
def admin_verify(slug: str, b: VerifyIn, db: Session = Depends(get_db)):
    c = db.scalar(select(Content).where(Content.slug == slug))
    if not c:
        raise HTTPException(404, "Topilmadi")
    c.verified, c.verified_by = b.verified, b.by if b.verified else ""
    db.commit()
    return content_out(c)


@app.delete("/api/admin/content/{slug}", dependencies=[Depends(admin)])
def admin_del(slug: str, db: Session = Depends(get_db)):
    db.query(Content).filter(Content.slug == slug).delete()
    db.commit()
    return {"deleted": True}


@app.get("/api/push/key")
def push_key():
    return {"enabled": P.ENABLED, "key": P.VAPID_PUBLIC}


@app.post("/api/push/subscribe")
def push_sub(b: SubIn, authorization: str = Header(default=""), db: Session = Depends(get_db)):
    ep = b.subscription.get("endpoint", "")
    if not ep.startswith("https://") or "keys" not in b.subscription:
        raise HTTPException(422, "Noto'g'ri obuna")
    uid = read_token(authorization.removeprefix("Bearer ").strip()) if authorization else None
    s = db.scalar(select(PushSub).where(PushSub.endpoint == ep)) or PushSub(endpoint=ep, sub=b.subscription)
    s.sub, s.remind, s.tz_min, s.user_id = b.subscription, b.time, b.tz_min, uid
    db.add(s)
    db.commit()
    return {"ok": True}


@app.post("/api/push/unsubscribe")
def push_unsub(b: SubIn, db: Session = Depends(get_db)):
    db.query(PushSub).filter(PushSub.endpoint == b.subscription.get("endpoint", "")).delete()
    db.commit()
    return {"ok": True}


# ---------- frontend (same origin, so no CORS needed) ----------
if FRONTEND.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="web")
