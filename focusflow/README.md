# FocusFlow AI

Smart productivity and career dashboard: tasks, a focus timer, a DSA practice tracker, career goals,
analytics and an AI assistant that answers from your own activity data.

**Stack:** React + Vite (frontend), Flask (backend), PostgreSQL on Neon (SQLite for local development),
Groq AI, Google sign-in, deployed on Render as a single web service.

## Project structure
- `frontend/` - React app. `npm run build` creates `frontend/dist`, which Flask serves in production.
- `backend/` - Flask API (`app.py`), database layer (`database.py`) and tests.
- `render.yaml` - Render Blueprint (build + start commands and environment variables).

## Run locally
```powershell
# 1. Backend (terminal 1)
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env        # then fill in the values you have
python app.py                  # http://127.0.0.1:5000

# 2. Frontend (terminal 2)
cd frontend
npm install
npm run dev                    # http://localhost:5173  (it forwards /api to the backend)
```
With `DATABASE_URL` empty, the backend stores data in `backend/focusflow.db` (SQLite).
Set `DATABASE_URL` to a Neon connection string to develop against PostgreSQL instead.

## Tests
```powershell
cd backend
pytest                          # SQLite
$env:DATABASE_URL="postgresql://..."; pytest   # the same suite against PostgreSQL
```

## Deploy on Render with Neon (free)
1. **Neon:** create a project, click **Connect**, copy the connection string (it must end with `?sslmode=require`).
   The tables are created automatically on every deploy.
2. **GitHub:** push this folder to a new repository. `.env`, `*.db`, `node_modules` and `dist` are git-ignored.
3. **Render:** **New -> Blueprint** -> choose the repo. Fill in the values marked `sync: false`:

   | Variable | Value |
   | --- | --- |
   | `DATABASE_URL` | your Neon connection string |
   | `GROQ_API_KEY` | key from https://console.groq.com/keys |
   | `GROQ_MODEL` | `openai/gpt-oss-120b` (Groq retired `llama-3.3-70b-versatile` on 2026-08-16) |
   | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | from Google Cloud Console (see below) |
   | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` | for password-reset email (Gmail: `smtp.gmail.com`, `587`, and a Google *App Password*) |

   `SECRET_KEY` is generated for you. You do **not** need `GOOGLE_REDIRECT_URI`, `FRONTEND_URL` or `PASSWORD_RESET_URL`:
   the app builds them from its own address.
4. Open the service URL once it says **Live** (the first request after idle takes about a minute on the free plan).

### Google sign-in
1. Google Cloud Console -> **APIs & Services -> Credentials -> Create credentials -> OAuth client ID -> Web application**
   (or edit your existing client).
2. **Authorized JavaScript origins:** `https://<your-service>.onrender.com`
3. **Authorized redirect URIs:** `https://<your-service>.onrender.com/api/auth/google/callback`
   (and `http://localhost:5000/api/auth/google/callback` for local development).
4. Copy the client ID and secret into Render's **Environment** tab and redeploy.
5. While the consent screen is in *Testing* mode, add your Gmail under **Audience -> Test users**.

An existing email/password account is never taken over by a Google sign-in: link Google from **Settings** while logged in.

## API overview
Task ownership comes from the server-side session; a client-supplied `user_id` is rejected. State-changing requests
need the `X-CSRF-Token` returned by `GET /api/auth/csrf`.

- Auth: `/api/auth/register`, `/login`, `/logout`, `/me`, `/google`, `/google/callback`, `/forgot-password`, `/reset-password`
- Tasks: `/api/tasks`; focus sessions and goals: `/api/focus/...`; DSA tracker: `/api/dsa/...`
- Career goals and skills: `/api/career/...`; analytics: `/api/analytics/...`; AI chat: `/api/ai/chat`

Password-reset tokens are stored only as SHA-256 hashes and expire after 30 minutes, and the forgot-password response
never reveals whether an email address is registered.

## Notes
- Data is stored in Neon, so it survives Render restarts and redeploys. Neon's free plan has limited storage and short backups.
- Never commit `backend/.env`. If a key was ever shared (for example in a zip), create a new one.
