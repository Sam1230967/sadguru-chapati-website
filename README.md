# Sadguru Chapati Center — Standalone Business Website

A premium, multi-page public website with a shopping cart, WhatsApp order checkout, and full CMS Admin Panel for **Sadguru Chapati Center (Katraj, Pune, Maharashtra)**.

> **100% Standalone & Isolated:** This project has its **own folder, own SQLite database (`data/sadguru_website.db`), own uploads folder (`static/uploads/`), own session cookie (`sadguru_web_session`), and own Admin Panel (`/admin/login`)**. It shares nothing with your existing operations app (`sadguru-chapati-center`).

## Quick Start (Windows)

Double-click **`run_website.bat`**, or run in PowerShell:

```powershell
cd C:\Users\Samarth\.gemini\antigravity\scratch\sadguru-website
.\.venv\Scripts\python.exe app.py
```

Open in your browser:
- **Customer Website:** http://127.0.0.1:5050
- **Admin Panel:** http://127.0.0.1:5050/admin/login

### Default Admin Credentials
- **Username:** `admin`
- **Password:** `Sadguru@2026`

*(Change these immediately after signing in under **Admin Security → Update Credentials**, or override via `SADGURU_ADMIN_USER` / `SADGURU_ADMIN_PASS` environment variables before first startup.)*

## Pages & URLs

| Page | URL |
|------|-----|
| Home | `/` |
| About Us | `/about` |
| All Products | `/products` |
| Chapati | `/products/chapati` |
| Bhakri | `/products/bhakri` |
| Puran Poli | `/products/puran-poli` |
| Other Specialties | `/products/other` |
| Services | `/services` |
| Gallery | `/gallery` |
| Contact Us | `/contact` |
| Shopping Cart & WhatsApp Checkout | `/cart` |
| Admin Login | `/admin/login` |
| Admin Dashboard | `/admin/dashboard` |

## Deployment (Render / Railway / VPS)

Set these environment variables in your host:
- `SADGURU_WEB_SECRET_KEY` — a long random string
- `SADGURU_ADMIN_USER` — your admin username (used on initial DB creation)
- `SADGURU_ADMIN_PASS` — a strong admin password (used on initial DB creation)
- `SADGURU_WEB_DB_PATH` — optional persistent disk path (e.g., `/var/data/sadguru_website.db`)

Start command (included in `Procfile`):
```
gunicorn app:app --bind 0.0.0.0:$PORT
```

## Notes
- All 12 seeded products intentionally start with **no invented prices** (`Price on Request`). Enter your real prices in **Admin Panel → Products & Prices**.
- No fake testimonials or dummy orders are seeded.
