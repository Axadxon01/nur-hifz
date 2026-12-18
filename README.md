# Nur Hifz

Sura, duo, hadis va fiqhni yodlash ilovasi: PWA (frontend) + FastAPI (backend) + Postgres.

## Tuzilma
- `frontend/` — ilova (bitta HTML, oflayn ishlaydi), `admin.html` — kontent paneli
- `backend/` — FastAPI: akkaunt, sinxronlash, reyting, guruhlar, kontent API, push
- `render.yaml` — Render Blueprint (web service; baza tashqaridan: `DATABASE_URL`)

## Render'ga qo'yish
1. Render → New → Blueprint → shu repo.
2. Render'da `DATABASE_URL` ga Postgres manzilini kiriting (masalan neon.tech bepul bazasi). Bo'sh qolsa server vaqtinchalik SQLite bilan ishlaydi va qayta ishga tushganda ma'lumot o'chadi.
3. `python tools/gen_vapid.py` natijasini `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY` ga kiriting (push uchun; ixtiyoriy).
4. `ADMIN_TOKEN` ni Render muhit o'zgaruvchilaridan ko'ring va `/admin.html` da ishlating.

## Lokal ishga tushirish
```
cd backend && pip install -r requirements.txt
python -m pytest -q
uvicorn app.main:app --reload
```
Brauzer: http://localhost:8000

## Muhim
- Hadis/fiqh matnlari ustoz tomonidan tekshirilmagan; ilovada "Ustoz tekshirmagan" deb ko'rsatiladi. Admin panelda tekshirilgach belgilanadi.
- Render free tarifida server uxlab qoladi va free Postgres muddatli bo'lishi mumkin: jiddiy foydalanish uchun pullik tarif.
