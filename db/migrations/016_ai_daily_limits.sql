-- 016 - a daily limit on AI calls per account (SEC-Aryaman-02)
--
-- THE PROBLEM THIS SOLVES
--   AI marking, hints, practice questions and question import need a sign-in,
--   but nothing counted them. One account could use up the Gemini quota of the
--   whole class, or run up a bill on a paid key.
--
-- THE SHAPE
--   * ai_daily_limits: THE SETTING. Calls per day, one row per role. Change it
--     here in the SQL editor; the app needs no redeploy:
--       update public.ai_daily_limits set calls_per_day = 500 where role = 'student';
--   * ai_usage: calls made today, one row per account and
--     email address. The day is the UTC day.
--   * book_ai_call(): the app calls this BEFORE every AI call. It counts the
--     call for the signed-in account and says whether it may be made. It takes
--     no arguments, so there is no account, number or date to fake.
--   * Neither table can be read or written by app users, and no function
--     lowers a count. Calling book_ai_call() by hand only uses up one's own
--     calls.
--   * The count belongs to the account and to a one-way hash of its email, and
--     has no link to profiles. Deleting the account and signing up again with
--     the same email therefore does not reset it. Rows of earlier days are
--     removed by the next AI call anybody makes.
--
-- Run after 015_hand_in_hardening.sql, on its own, and BEFORE the app code that
-- uses it is deployed: without this function the app makes no AI calls (the
-- built-in marker and templates take over). Safe to re-run; a limit you have
-- changed is kept.

begin;

create table if not exists public.ai_daily_limits (
    role          text primary key check (role in ('student', 'teacher')),
    calls_per_day integer not null check (calls_per_day >= 0)
);

-- One question marked is one call, and so is one new hint on a missed question.
-- A ten-question set tried three times, all wrong, takes about 50; a student
-- can do that six times in a day. A teacher can have 80 papers of ten
-- questions marked.
insert into public.ai_daily_limits (role, calls_per_day)
values ('student', 300), ('teacher', 800)
on conflict (role) do nothing;

create table if not exists public.ai_usage (
    day          date not null,
    auth_user_id uuid not null,   -- no foreign key on purpose, see above
    email_hash   text not null,
    calls        integer not null default 0 check (calls >= 0),
    primary key (day, auth_user_id, email_hash)
);

-- RLS with no policies, and no grants: only book_ai_call() gets in.
alter table public.ai_daily_limits enable row level security;
alter table public.ai_usage        enable row level security;
revoke all on public.ai_daily_limits from public, anon, authenticated;
revoke all on public.ai_usage        from public, anon, authenticated;

create or replace function public.book_ai_call()
returns jsonb
language plpgsql
volatile
security definer
set search_path = public
as $fn$
declare
    v_uid   uuid := auth.uid();
    v_day   date := (now() at time zone 'utc')::date;
    v_role  text;
    v_hash  text;
    v_limit integer;
    v_used  integer;
begin
    select p.role,
           encode(sha256(convert_to(
               coalesce(nullif(lower(btrim(u.email)), ''), u.id::text), 'UTF8')), 'hex')
      into v_role, v_hash
      from auth.users u
      join public.profiles p on p.auth_user_id = u.id
     where u.id = v_uid;
    if v_role is null then
        raise exception 'Not signed in' using errcode = '42501';
    end if;

    -- One booking at a time per account, so two tabs cannot both take the last call.
    perform pg_advisory_xact_lock(hashtextextended('book_ai_call:' || v_uid::text, 0));

    delete from public.ai_usage d
     where (d.day, d.auth_user_id, d.email_hash) in (
        select o.day, o.auth_user_id, o.email_hash from public.ai_usage o
         where o.day < v_day
           for update skip locked);

    select l.calls_per_day into v_limit
      from public.ai_daily_limits l where l.role = v_role;
    v_limit := coalesce(v_limit, 0);  -- no setting, no AI

    select coalesce(sum(a.calls), 0) into v_used
      from public.ai_usage a
     where a.day = v_day
       and (a.auth_user_id = v_uid or a.email_hash = v_hash);

    if v_used >= v_limit then
        return jsonb_build_object('allowed', false, 'used', v_used, 'limit', v_limit);
    end if;

    insert into public.ai_usage as a (day, auth_user_id, email_hash, calls)
    values (v_day, v_uid, v_hash, 1)
    on conflict (day, auth_user_id, email_hash)
        do update set calls = a.calls + 1;

    return jsonb_build_object('allowed', true, 'used', v_used + 1, 'limit', v_limit);
end;
$fn$;
revoke all on function public.book_ai_call() from public, anon;
grant execute on function public.book_ai_call() to authenticated;

commit;

notify pgrst, 'reload schema';
