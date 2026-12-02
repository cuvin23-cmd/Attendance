# Staff Attendance — server setup (all free, no card)

You do this once. ~15 minutes. After that, everyone opens one link on their
phone, adds it to the home screen, and logs in.

## Part 1 — Supabase database (5 min, free, no card)

1. Go to **supabase.com** → sign up / sign in (Google login is fine).
2. **New project** → name `attendance-app` → set a database password (save it
   somewhere safe) → region **Mumbai (ap-south-1)** → Create. Wait ~2 min.
3. Top bar → **Connect** → **Transaction pooler** tab → copy the URI. It
   looks like:
   `postgresql://postgres.xxxxx:[YOUR-PASSWORD]@aws-1-ap-south-1.pooler.supabase.com:6543/postgres`
   (Port **6543** = the transaction pooler — best for this app.)
   **Important:** on the pooler host the username must be
   `postgres.` + your project ref (the `xxxxx` above) — plain `postgres`
   does NOT work there and fails with "password authentication failed".
   Copy the string exactly as Supabase shows it; only replace
   `[YOUR-PASSWORD]`.
   **This string is a password. Never paste it in chat.**
   - Replace `[YOUR-PASSWORD]` with the database password from step 2.
   - If your password has special characters, URL-encode them:
     `@` → `%40`, `#` → `%23`, `/` → `%2F`, `?` → `%3F`, `:` → `%3A`.
   (You do NOT need to run schema.sql — the app creates its tables itself
   on first start.)

## Part 2 — Render (free web server, 5 min)

1. Create a GitHub repo (e.g. `attendance-app`) and upload **every file** from
   this package to the repo root: `app.py`, `db.py`, `index.html`,
   `icon-192.png`, `icon-512.png`, `schema.sql`, `requirements.txt`,
   `render.yaml`, `SETUP.md`, `DEPLOY.txt`.
2. Go to **dashboard.render.com** → **New → Web Service** →
   **Build and deploy from a Git repository** → select your repo.
3. Render reads `render.yaml` automatically. Plan: **Free**.
4. Before deploying, open **Environment** and add:
   - `DATABASE_URL` → the connection string from Part 1
     (with `[YOUR-PASSWORD]` replaced by the real database password)
   - (`SECRET_KEY` is auto-generated.)
5. **Deploy.** First build takes a few minutes.

## Part 3 — First use (5 min)

1. Open your app link, e.g. `https://attendance-app.onrender.com`.
2. The first screen asks you to **create the admin account** — your name,
   username `admin`, and a PIN you choose. Remember the PIN.
3. Log in → **Today** tab → the top card shows **today's office QR code**
   and a 6-digit code. Show it on the office screen, or print the page and
   keep it at the entrance. A new code is generated every day. Working
   days are Mon–Sat (Settings tab, change if needed).
4. **Staff** tab → add each staff member with a name, a username and a PIN.
   Tell each person their username + PIN.
   Also add one account with Account type **“QR display screen”** (any
   name/username/PIN, e.g. name “Office Screen”). Log in with it on the
   office phone/TV/computer — it shows only the daily QR code,
   full-screen, and refreshes itself. Use that for showing the QR, not
   your admin login.
5. Each staff member opens the link on their phone, uses the browser menu →
   **Add to Home screen**, logs in, and taps **“Turn on the reminder”** once
   (allows notifications). On iPhone they must open the app from the home
   screen icon for the reminder to work.
6. Send Muse your app link — Muse switches on the automatic **9:30 AM
   reminder** (it messages only staff who have not marked yet, only on
   working days).

## Daily use

- Staff open the app each morning and tap **“I am in office today”**,
  then scan the office QR code with the phone camera (or type the day's
  6-digit code if the camera does not work). The same scan marks their
  exit in the evening. **“I am on leave today”** needs no code.
- You open the **Today** tab to see everyone at a glance, and the
  **Month** tab for present / leave / absent totals.
- If someone's phone is dead, you can mark their leave yourself from the
  Today tab (“Mark leave” button).
