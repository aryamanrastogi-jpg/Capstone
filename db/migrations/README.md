# Migrations

`db/schema.sql` is written with `create table if not exists`. That makes it safe
to run on a fresh project — and useless for changing one that already exists. A
column added to `schema.sql` after you have applied it will never appear in your
database, because the table it belongs to is already there and the statement
does nothing.

So every change to an applied schema gets a numbered file here, and
`schema.sql` is kept in step so a brand-new project still gets everything in one
pass. Both paths have to end up at the same shape.

**New project: run `db/setup_all.sql` only.** It holds the schema, every migration and the final policies in the right order, in one transaction. The numbered files below are for upgrading a project that already ran some of them; on an empty database `003` fails without the helper functions from `db/policies.sql`.

To upgrade an existing project: run `001` through `006` in order in the Supabase SQL editor. Apply
`db/policies.sql` once so its helper functions exist, then run `007` and `008`
in order. Run `008` before deploying code that depends on its changes. Finally
re-run `db/policies.sql` to sync the policy/view definitions. Each step is
idempotent.

`009` (the in-app survey) runs on its own after that, and needs nothing
else re-run. It is also in `db/setup_all.sql`.

`010` (the Admin page) runs after `009`, and `011` after `010`, each on its
own. Both are in `db/setup_all.sql` too. Since `011` the Admin page opens with
the `ADMIN_PASSKEY` secret and calls the database with
`SUPABASE_SERVICE_ROLE_KEY`; see the operator notes at the bottom of `011`.
`012` (the Admin page creates teacher accounts) runs after `011`, on its own;
it is in `db/setup_all.sql` too.

`014` (students hand in teacher-set work) runs after `013`, on its own; it is
in `db/setup_all.sql` too, and `db/policies.sql` carries the same guards.

`015` (hand-in hardening: no grading rows written by students on handed-in work, no withdrawing it once marking starts, one open hand-in per set, server-set attempt and date, answers only for the set's own questions) runs after `014`, on its own; it is in `db/setup_all.sql` too, and `db/policies.sql` carries the same definitions.

`016` (a daily limit on AI calls per account) runs after `015`, on its own, and BEFORE the app code that uses it is deployed: without it the app makes no AI calls. The numbers are in the table `ai_daily_limits` (student 300, teacher 800); change them there, no redeploy needed. It is in `db/setup_all.sql` too.

`013` (several named classes per teacher, schools, and the student's view of
their class) runs after `012`, on its own, and BEFORE the app code that uses it
is deployed. It moves existing class codes and students into a "My class" per
teacher, so codes already handed out keep working. It is in `db/setup_all.sql`
too. Re-running `db/policies.sql` afterwards is safe: its profiles column grant
now includes `school` wherever that column exists.

After running `008`, before deploying, check on a test project that a
student's self-study submission still gets an AI estimate saved, and that a
teacher can approve, edit and flag a result. Both write to `grading_results`
with an upsert.

| File | What it does |
|---|---|
| `001_shared_library.sql` | Adds `is_shared` and `copied_from_id` to `assessments` for the shared question library |
| `002_auth_profiles.sql` | Creates a profile automatically when someone signs up, and pins the role to `student` |
| `003_roster.sql` | Class join codes, and the functions that let a student join a class without `teacher_id` becoming writable |
| `004_profile_details.sql` | Name at sign-up becomes the display name, `profiles.avatar_url`, the `avatars` storage bucket, and `delete_my_account()` |
| `005_teacher_invites.sql` | Hashed, expiring teacher invite codes and `redeem_teacher_invite(code)` - the only route to the teacher role besides an operator |
| `006_submission_attempts.sql` | `submissions.attempt_number`, so the attempt loop survives a reload |
| `007_bug_fixes.sql` | Audit fixes: students read teacher/shared questions via `student_questions` (BUG-001), teachers read only their own and their students' questions (BUG-002), a student's submission freezes once reviewed (BUG-016), camp baseline may be NULL (BUG-010) |
| `008_qa_hardening.sql` | Pins student grading rows to real questions, separates student-safe grading reads (direct table reads are limited to non-sensitive columns, which upserts still need), preserves student work when a teacher account is deleted, limits class-code guesses, and revokes public execution of helper functions |
| `009_app_feedback.sql` | `app_feedback` for the sidebar survey (a 1-5 rating, what to include, any feedback). Signed-in users can only add their own rows; nobody can read them through the app, so they are read in the Supabase dashboard |
| `010_admin.sql` | `app_admins` (added by hand only) and admin-only functions behind the Admin page: create, list and cancel teacher invite codes, list teachers, demote a teacher. Every function refuses anyone not in `app_admins` |
| `011_admin_passkey.sql` | The Admin page opens with a passkey instead of an account: drops `app_admins` and `is_app_admin()`, and makes every admin function executable by `service_role` only, with a guard that also checks the service-role claim |
| `012_admin_create_teacher.sql` | `admin_make_teacher(auth user id)`, service-role only: the Admin page creates the sign-in with Supabase Auth's admin API, then this turns the new profile into a teacher |
| `013_classes_and_schools.sql` | `classes` (a teacher's named classes, each with its own code via `class_invites.class_id`), `profiles.class_id` and `profiles.school`, school and year group taken from the sign-up metadata, `my_class()` (a student's class and teacher by name), `list_schools()` (teachers' schools, callable signed out), `rotate_class_code(p_class_id)`; every function that moves or promotes a user now clears or sets `class_id` too, and `join_class` keeps 008's rate limit |
| `014_hand_in_teacher_work.sql` | A student may insert non-self-study work, as `pending`, for a live set owned by their current teacher (`app_is_my_teachers_set`), with its answers added once before any marking (`app_submission_has_results`); it goes to the teacher's Review queue. Same guards in `db/policies.sql` |
| `015_hand_in_hardening.sql` | Handed-in work: students write grading rows only on their own self-study work, cannot withdraw handed-in work once a grading row exists, have one open hand-in per set with the attempt number, date and teacher mark set by the server, and answer only questions of the submission's own set (`app_question_in_set`) |
| `016_ai_daily_limits.sql` | `ai_daily_limits` (calls per day, per role), `ai_usage` (today's count per account, closed to app users) and `book_ai_call()`, which the app calls before every AI call |

## Checking what you have applied

```sql
select column_name
  from information_schema.columns
 where table_schema = 'public' and table_name = 'assessments'
 order by ordinal_position;
```
