# Deployment Guide

Two parts: (A) bring the Supabase database up to date, then (B) deploy the app on Streamlit Community Cloud. Do A first, because sign-in only works once the migrations are in.

The app still runs in demo mode with no database at all. You only need part A for real accounts and saved data.

---

## Part A - Apply the Supabase schema and migrations

### A1. Know which case you are in

| Case | What to run |
|---|---|
| **Existing project** (you already ran `schema.sql` and `policies.sql` before) | Skip A2. Run A3, then A4 |
| **Brand-new project** | A2, A3, A4 |

Every file is idempotent (safe to run twice), so if you are not sure, follow the brand-new path.

Open **supabase.com -> your project -> SQL Editor -> New query**. For each file below: open it in your editor, copy **the whole file**, paste it into a new query, click **Run**, and wait for `Success. No rows returned` before moving on. Use a fresh query tab for each file.

### A2. Base schema (brand-new project only)

1. `db/schema.sql` - tables, constraints, indexes, the `max_marks` trigger.

`schema.sql` already includes the columns the migrations add, but run the migrations anyway: they also create the sign-up trigger, the functions, the storage bucket and the invite tables. `db/policies.sql` runs last (A4).

### A3. Migrations, in this order

Run migration 008 in the Supabase SQL editor before deploying the code in this
repository, and the same for every later one up to 016: the app now reads
tables and functions from 012, 013, 014 and 016 (teacher accounts made on the Admin page,
named classes, schools, the daily AI limit). Existing deployments apply whichever of these they
have not had yet, in order. Each file is one transaction, so a failure applies
nothing.

| Step | File | What it adds |
|---|---|---|
| 1 | `db/migrations/001_shared_library.sql` | `assessments.is_shared`, `assessments.copied_from_id` |
| 2 | `db/migrations/002_auth_profiles.sql` | Trigger `on_auth_user_created`: a profile is made at sign-up, always `role = 'student'` |
| 3 | `db/migrations/003_roster.sql` | `class_invites` table and join-code functions (`join_class`, `rotate_class_code`, ...) |
| 4 | `db/migrations/004_profile_details.sql` | Name at sign-up, `profiles.avatar_url`, `delete_my_account()`, the `avatars` storage bucket and its policies |
| 5 | `db/migrations/005_teacher_invites.sql` | `teacher_invites` table (hashed codes) and `redeem_teacher_invite(code)`. Needs pgcrypto, which the file enables |
| 6 | `db/migrations/006_submission_attempts.sql` | `submissions.attempt_number`, so the attempt loop survives a reload |
| 7 | `db/migrations/007_bug_fixes.sql` | Scopes question reads and freezes student submissions after review |
| 8 | `db/migrations/008_qa_hardening.sql` | Student-safe grading views, guarded question grading writes, class-code rate limits, and archived teacher assessments that preserve student history |
| 9 | `db/migrations/009_app_feedback.sql` | `app_feedback` for the sidebar survey |
| 10 | `db/migrations/010_admin.sql` | The Admin page's functions (invite codes, teachers) |
| 11 | `db/migrations/011_admin_passkey.sql` | The Admin page opens with `ADMIN_PASSKEY`; its functions run for `service_role` only |
| 12 | `db/migrations/012_admin_create_teacher.sql` | `admin_make_teacher`: the Admin page creates teacher accounts directly |
| 13 | `db/migrations/013_classes_and_schools.sql` | Named classes (several per teacher, each with its own code), `profiles.school`, school and year group at sign-up, `my_class()` and `list_schools()`. Existing codes and students move into a "My class" per teacher |
| 14 | `db/migrations/014_hand_in_teacher_work.sql` | Students hand in work their teacher set from My Work (unmarked, answers frozen); the teacher marks it on Review Grading |
| 15 | `db/migrations/015_hand_in_hardening.sql` | Closes the ways a student could change the marks, date or attempt number of handed-in work |
| 16 | `db/migrations/016_ai_daily_limits.sql` | A daily limit on AI calls per account. Without it the app makes no AI calls |

Quick check of what a project has, with the publishable key only (no data is
read): calling `/rest/v1/rpc/admin_make_teacher` or `/rest/v1/rpc/my_class`
answers "permission denied" when the function exists and `PGRST202` when that
migration has not been run.

### A4. (Re-)run the policies

Before step 7, run `db/policies.sql` once to install the helpers used by those migrations. After step 8, run it again to sync the final Row Level Security and view definitions. Re-running it is how an existing project picks up newer rules.

### A5. Verify

Run each query in the SQL editor and compare with the expected result.

**Tables and RLS** - expect `profiles, assessments, questions, submissions, submission_answers, grading_results, study_camps, study_sessions, class_invites, class_join_attempt_windows, teacher_invites, ai_daily_limits, ai_usage`, all with `rowsecurity = true`:
```sql
select tablename, rowsecurity
  from pg_tables
 where schemaname = 'public'
 order by tablename;
```

**Migration columns** - expect 4 rows:
```sql
select table_name, column_name
  from information_schema.columns
 where table_schema = 'public'
   and (table_name, column_name) in (('assessments','is_shared'),
                                     ('assessments','copied_from_id'),
                                     ('profiles','avatar_url'),
                                     ('submissions','attempt_number'));
```

**Sign-up trigger** - expect `on_auth_user_created`:
```sql
select tgname
  from pg_trigger
 where tgrelid = 'auth.users'::regclass and not tgisinternal;
```

**Functions** - expect 7 rows:
```sql
select proname
  from pg_proc
 where pronamespace = 'public'::regnamespace
   and proname in ('handle_new_auth_user','delete_my_account','generate_class_code',
                   'rotate_class_code','join_class','leave_class','redeem_teacher_invite')
 order by proname;
```

**Policies** - check there is a list for each table, plus four `avatars_*` policies on `storage.objects`:
```sql
select schemaname, tablename, policyname
  from pg_policies
 where schemaname in ('public', 'storage')
 order by schemaname, tablename, policyname;
```

### A6. Check the avatars bucket

```sql
select id, public, file_size_limit, allowed_mime_types
  from storage.buckets
 where id = 'avatars';
```
Expect one row: `public = true`, `file_size_limit = 2097152` (2 MB), types `image/png, image/jpeg, image/webp`.

Also check in the dashboard: **Storage -> Buckets** shows `avatars` marked Public. Under **Storage -> Policies** it has `avatars_insert_own`, `avatars_update_own`, `avatars_delete_own`, `avatars_select_own`.

### A7. Make the first teacher

No page in the app turns someone into a teacher. After the teacher has signed up in the app, use either:

- **Invite code (005):** mint a code with the query in the comment block at the bottom of `005_teacher_invites.sql`, copy it (it is shown once), and give it to the teacher privately. They enter it in the teacher invite form on their **Profile** page.
- **By hand:** run the `update public.profiles set role = 'teacher' ...` statement in the comments at the bottom of `002_auth_profiles.sql`, with their email.

### A8. Supabase Auth settings

In **Authentication**:

1. **Sign In / Providers -> Email**: enabled. Keep **Confirm email** on. The app already handles it: after sign-up it says "Check your email to confirm it, then sign in", and signing in before confirming shows "Confirm your email address first".
2. **URL Configuration -> Site URL**: set to your deployed app URL, e.g. `https://<your-app>.streamlit.app`. This is where the confirmation email link sends people. If you leave it as `http://localhost:3000`, confirmation links break for everyone else.
3. **URL Configuration -> Redirect URLs**: add the same `https://<your-app>.streamlit.app` and, for local testing, `http://localhost:8501`.
4. Free Supabase projects send only a few auth emails per hour. For user testing with many sign-ups, either set up custom SMTP (**Authentication -> Emails -> SMTP Settings**) or create test users in **Authentication -> Users -> Add user** with "Auto Confirm User" ticked.

### A9. Find the keys

**Project Settings -> API Keys** (or **Data API**):
- **Project URL** -> `SUPABASE_URL`
- **Publishable key** (`sb_publishable_...`) -> `SUPABASE_PUBLISHABLE_KEY`
- **Secret key** / `service_role` -> `SUPABASE_SERVICE_ROLE_KEY`, **only** if you want the Admin page. It bypasses every RLS policy: put it in Streamlit secrets and nowhere else.

---

## Part B - Deploy on Streamlit Community Cloud

### B1. Before you push

1. Run the tests locally: `.venv/Scripts/python -m pytest`. All should pass.
2. Check no secrets are tracked: `git status` must not list `.env` or `.streamlit/secrets.toml`. Both are in `.gitignore`. `.streamlit/secrets.toml.example` is safe to commit (empty values).
3. `requirements.txt` is at the repo root. Community Cloud installs from it. Versions are pinned to the set the tests pass with; to upgrade, change a pin, reinstall and re-run the tests before pushing.

### B2. Push to GitHub

Push `main` to the GitHub repository (currently `origin` = `github.com/aryamanrastogi-jpg/Capstone`). The repo can be private; Community Cloud asks for access.

### B3. Create the app

1. Go to **share.streamlit.io**, sign in with GitHub.
2. **Create app -> Deploy a public app from GitHub** (or "Yup, I have an app").
3. Repository: `aryamanrastogi-jpg/Capstone`. Branch: `main`. **Main file path: `app.py`**.
4. **App URL**: pick a subdomain, e.g. `campprep-ai-capstone`. This is the URL you put in Supabase Site URL (A8).
5. Open **Advanced settings**:
   - **Python version**: `3.12`. The pinned `requirements.txt` was installed fresh and the full test suite passed on Python 3.12.9 (and on 3.14.3, the local `.venv`). Avoid 3.10 or older: pandas 3 needs 3.11+.
   - **Secrets**: paste the block below (template in `.streamlit/secrets.toml.example`).
6. Click **Deploy**. The first build takes a few minutes.

### B4. Secrets

```toml
SUPABASE_URL = "https://<project-ref>.supabase.co"
SUPABASE_PUBLISHABLE_KEY = "sb_publishable_..."
LLM_API_KEY = "<Gemini key from aistudio.google.com/apikey>"
LLM_MODEL = "gemini:gemini-3.8-flash"
# Optional: the Admin page at /admin
ADMIN_PASSKEY = "<your admin passkey>"
SUPABASE_SERVICE_ROLE_KEY = "<service_role / secret key>"
```

- Keys must be at **root level** - no `[supabase]` section header. Community Cloud exposes root-level secrets as environment variables, and `utils/config.py` reads everything with `os.getenv`. Keys inside a `[section]` are not exported as environment variables, so the app would not see them.
- `LLM_API_KEY` / `LLM_MODEL` turn on AI grading with Google Gemini (free tier works). Leave them empty and grading stays rule-based. The free tier is rate-limited; an answer that hits the limit is marked by the rule-based grader instead, and the page says so. Use a current model id: Google now serves the 2.5 models only to projects that used them before, so a newer key set to `gemini-2.5-flash` gets every call refused.
- Each account has a daily limit on AI calls (one question marked, one new hint on a missed question, one page of approach hints, or practice questions for one topic or one day of a study camp, is one call; a ten-question set tried three times with everything wrong takes about 50): 300 for a student, 800 for a teacher. To change it, no redeploy needed: `update public.ai_daily_limits set calls_per_day = 500 where role = 'student';` in the SQL editor. Over the limit the built-in marker and templates take over until midnight UTC. A call that Google answers with "busy" can be tried up to three times, and still counts as one. The limit is per account, not for the whole class, so also set a spending limit at Google if the key is on a paid plan.
- `ADMIN_PASSKEY` + `SUPABASE_SERVICE_ROLE_KEY` switch on the Admin page (`/admin`; nothing links to it, so share the address privately). Anyone with the passkey gets full admin, so generate it (`python -c "import secrets; print(secrets.token_urlsafe(24))"`) and rotate it if it might have leaked. Leave both out and admin stays off. The service key is used by the Admin page only, after the passkey checks out; never put it anywhere but these secrets.
- To change secrets later: app menu (three dots) -> **Settings -> Secrets**. The app restarts on save.

### B5. After the first deploy

1. Copy the real app URL into Supabase **Site URL** and **Redirect URLs** (A8) if it differs.
2. Smoke test on the live URL:
   - Landing page loads; **Explore the demo** works as student and teacher.
   - Sign up with a new email, confirm via the email link, sign in.
   - Profile page: change the name, upload a small PNG avatar.
   - As a teacher (after A7): create an assessment, see the class join code.
   - As a student: join with the code, upload `data/samples/assessment_01_response_C.txt`.
3. Record page load times for `docs/success-metrics.md` (M9).

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Build fails installing packages | Python version too new or too old for a package | Advanced settings -> set Python 3.12 or 3.13, then **Reboot app** |
| `ModuleNotFoundError` on start | Package missing from `requirements.txt` | Add it, push; the app redeploys automatically |
| Sign-in says "Supabase is not configured on this instance." | Secrets missing, misspelled, or under a `[section]` | Put `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` at root level, save, reboot |
| `policies.sql` fails: `column "avatar_url" ... does not exist` | Policies run before migration 004 on an older schema | Run `004_profile_details.sql`, then `policies.sql` again |
| `column "is_shared" does not exist` when saving an assessment | Migration 001 not applied | Run `001_shared_library.sql`, then `policies.sql` |
| "Signed in, but this account has no profile." | Trigger from 002/004 missing | Run 002 then 004_profile_details; check the trigger query in A5. Users created before the trigger need a profile added by hand |
| `function extensions.digest does not exist` running 005 | pgcrypto not enabled | 005 enables it; if it still fails, enable **pgcrypto** in **Database -> Extensions**, then re-run 005 |
| `must be owner of table objects` running 004_profile_details | Storage policies cannot be created from SQL on this project | Create the bucket and the four `avatars_*` policies in **Storage -> Policies** in the dashboard, with the same rules as the file, then re-run the rest |
| Avatar upload fails | Bucket missing, file over 2 MB, or not png/jpeg/webp | Run the A6 query; upload a smaller png |
| Confirmation email link opens `localhost` | Site URL not updated | Set Site URL to the `streamlit.app` URL (A8) |
| "Email rate limit exceeded" | Free-tier email limit | Wait an hour, use custom SMTP, or add users with Auto Confirm |
| "Invalid login credentials" | Wrong password, or the user was never created | Check **Authentication -> Users** |
| Student cannot see teacher's assessments | Student not on the teacher's roster | Student joins with the class code, or check `profiles.teacher_id` |
| App is slow to open | Community Cloud sleeps apps that are not used | First load wakes it (up to ~1 min); measure load time after it is awake |
| Uploaded PDF gives no text | Scanned image PDF (no OCR) or over 5 MB | Use a digital PDF or `.txt` under 5 MB (`maxUploadSize` in `.streamlit/config.toml`) |
| Changes pushed but not live | Deploy still running or failed | App menu -> **Manage app** to see logs; **Reboot app** |
