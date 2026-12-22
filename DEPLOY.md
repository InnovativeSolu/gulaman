# Deploying Gulaman Orders (Vercel + Neon)

You run these steps once, from your laptop. Your brother only needs the final link and his password.

## 1. Database: Neon (free Postgres)
1. Sign up at https://neon.com and create a project. Pick the region **closest to the
   Philippines** (Singapore, `aws-ap-southeast-1`, if offered).
2. On the project dashboard, click **Connect** and copy the connection string with
   **Connection pooling** turned on (the host contains `-pooler`). It looks like
   `postgresql://USER:PASSWORD@ep-xxx-pooler.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.
   Treat it like a password.

## 2. Try it locally against Neon
```
cd ~/sweng/gulaman
cp .env.example .env.local        # fill in DATABASE_URL + the three GULAMAN_* values, INSIDE the '' quotes
chmod 600 .env.local
./run.sh                          # http://127.0.0.1:5000. Tables are created on first start
```
Generate the secret with `python3 -c 'import secrets; print(secrets.token_hex(32))'`.
If your brother already has orders in the old Windows version (`%APPDATA%\gulaman\gulaman.db`),
get that file from him and import it **before** anyone adds new orders:
```
set -a; source .env.local; set +a
.venv/bin/python backup.py --from-sqlite /path/to/gulaman.db
```

## 3. Deploy to Vercel
```
npx vercel login                  # sign in (GitHub/Google/email)
npx vercel link                   # create the project. Accept the detected settings
npx vercel env add DATABASE_URL production        # paste each value when asked
npx vercel env add GULAMAN_SECRET production
npx vercel env add GULAMAN_ADMIN_PW production
npx vercel env add GULAMAN_VIEWER_PW production
npx vercel --prod                 # prints the live https://….vercel.app address
```
`vercel link` may offer to pull environment variables: say no (it would overwrite `.env.local`).
`vercel.json` keeps the app in Singapore (`sin1`), next to the Neon database.

**Live address: https://gulaman-express.vercel.app** (added 2026-12-22 with
`npx vercel domains add gulaman-express.vercel.app gulaman`; it follows every production deploy).
`gulaman-eight.vercel.app` is the address Vercel picked. `gulaman.vercel.app` is someone else's site:
never type a password there.

## 4. Check it, then hand it over
On your phone (mobile data): open the address, log in as admin, add/edit/delete a test order,
log out, log in as viewer. Then delete the test orders and send your brother:
- the address (he can "Add to Home Screen")
- the admin password, sent separately from the link (e.g. tell him on a call)

## Day to day
- **Backups** run automatically every day while this laptop is on (systemd user timer `gulaman-backup.timer`, catches up after it was off): orders + a full copy of the code into `~/Backups/gulaman/`, last 30 of each; a failure pops up a desktop notification. Run one now: `./backup-daily.sh`. Check the timer: `systemctl --user list-timers gulaman-backup.timer`. Copy `~/Backups/gulaman/` to a USB drive or cloud storage now and then. Restore code: `git clone ~/Backups/gulaman/code-DATE.bundle gulaman`.
  → `~/Backups/gulaman/gulaman-DATE_TIME.json` (keeps the last 30).
  Restore into an empty database: `.venv/bin/python backup.py --restore FILE.json`.
- **Update the app**: commit, run the tests, `npx vercel --prod`.
- **Undo a bad deploy**: Vercel dashboard → Deployments → previous one → *Instant Rollback*
  (or `npx vercel rollback`).
- **Accounts**: the Accounts page (admins) makes one login per person, sets new passwords and turns accounts off, no deploy needed.
  The Activity page lists who changed what.
- **Change a password of the shared logins** (admin, viewer): `npx vercel env rm GULAMAN_ADMIN_PW production`, `env add` again,
  then `npx vercel --prod`. Once redeployed, every device signed in with the old password is logged
  out (do this after a lost phone). Changing `GULAMAN_SECRET` logs everyone out.
- First load after a quiet period can take a few seconds (both services sleep when idle).
