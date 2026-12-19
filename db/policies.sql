-- Camp Prep AI - Phase 2 Row Level Security
--
-- Apply this in the Supabase SQL editor AFTER db/schema.sql.
-- Safe to re-run.
--
-- WHAT THIS FILE IS FOR
--   Today the rules that matter - "a student never sees another student's
--   work", "a student never sees a model answer", "only a teacher can approve a
--   score" - are enforced in Python, in the service layer. That is fine while
--   the store is session state, because there is nothing else to talk to.
--   The moment the data lives in Supabase, the publishable key is in the browser's
--   reach and PostgREST will answer anyone who asks. So every one of those
--   rules is restated here, in the database, where it holds regardless of what
--   the application does.
--
--   Read this file as the real specification of who can see what. The Python
--   is a convenience on top of it.
--
-- THE ONE HONEST GAP: see "MODEL ANSWERS" at the bottom.

begin;

-- ---------------------------------------------------------------------------
-- Helper functions
-- ---------------------------------------------------------------------------
-- These are `security definer` so they bypass RLS on profiles. Without that, a
-- policy on profiles that needs to look at profiles recurses forever.
--
-- `stable` lets the planner call them once per statement rather than per row.

create or replace function public.app_profile_id()
returns text
language sql
stable
security definer
set search_path = public
as $fn$
    select id from public.profiles where auth_user_id = auth.uid();
$fn$;

comment on function public.app_profile_id() is
    'The signed-in user''s application profile id, or null when not signed in.';

revoke all on function public.app_profile_id() from public, anon;
grant execute on function public.app_profile_id() to authenticated;

create or replace function public.app_is_teacher()
returns boolean
language sql
stable
security definer
set search_path = public
as $fn$
    select coalesce(
        (select role = 'teacher' from public.profiles where auth_user_id = auth.uid()),
        false);
$fn$;

revoke all on function public.app_is_teacher() from public, anon;
grant execute on function public.app_is_teacher() to authenticated;

-- The teacher whose roster the signed-in student is on. Null for a teacher.
create or replace function public.app_my_teacher_id()
returns text
language sql
stable
security definer
set search_path = public
as $fn$
    select teacher_id from public.profiles where auth_user_id = auth.uid();
$fn$;

revoke all on function public.app_my_teacher_id() from public, anon;
grant execute on function public.app_my_teacher_id() to authenticated;

-- Is this profile a student on the signed-in teacher's roster?
create or replace function public.app_teaches(student_profile_id text)
returns boolean
language sql
stable
security definer
set search_path = public
as $fn$
    select exists (
        select 1
          from public.profiles s
         where s.id = student_profile_id
           and s.teacher_id = public.app_profile_id()
    ) and public.app_is_teacher();
$fn$;

revoke all on function public.app_teaches(text) from public, anon;
grant execute on function public.app_teaches(text) to authenticated;

create or replace function public.app_submission_finalised(p_submission_id text)
returns boolean
language sql
stable
security definer
set search_path = public
as $fn$
    select exists (
        select 1
          from public.grading_results g
          join public.submissions s on s.id = g.submission_id
         where g.submission_id = p_submission_id
           and s.student_id = public.app_profile_id()
           and g.review_status in ('approved', 'edited', 'flagged')
    );
$fn$;
revoke all on function public.app_submission_finalised(text) from public, anon;
grant execute on function public.app_submission_finalised(text) to authenticated;

-- ---------------------------------------------------------------------------
-- Turn RLS on everywhere
-- ---------------------------------------------------------------------------
-- Enabling RLS with no policy denies everything. Each table below then opens
-- exactly the access it should have, and nothing wider.
alter table public.profiles           enable row level security;
alter table public.assessments        enable row level security;
alter table public.questions          enable row level security;
alter table public.submissions        enable row level security;
alter table public.submission_answers enable row level security;
alter table public.grading_results    enable row level security;
alter table public.study_camps        enable row level security;
alter table public.study_sessions     enable row level security;

-- ---------------------------------------------------------------------------
-- profiles
-- ---------------------------------------------------------------------------
-- You can read yourself. A teacher can read their roster. A student cannot
-- enumerate their classmates - the anonymous codes are not a licence to browse.
drop policy if exists profiles_select_self on public.profiles;
create policy profiles_select_self on public.profiles
    for select to authenticated
    using (auth_user_id = auth.uid() or public.app_teaches(id));

-- A user may edit their own display name and year group.
drop policy if exists profiles_update_self on public.profiles;
create policy profiles_update_self on public.profiles
    for update to authenticated
    using (auth_user_id = auth.uid())
    with check (auth_user_id = auth.uid());

-- NOTE: there is deliberately NO insert policy and NO policy granting a change
-- of `role`. Profiles are created by a service-role process at sign-up, and the
-- role is assigned there. A user who could insert or update their own role
-- could make themselves a teacher and read the whole class - which is exactly
-- the hole demo mode has and Phase 2 exists to close.
--
-- The update policy above still technically permits writing `role`. Postgres
-- has no column-level RLS, so that is closed with a column grant instead:
revoke update on public.profiles from authenticated;
grant update (display_name, year_group, avatar_url) on public.profiles to authenticated;
-- The school (migration 013) is writable too. Granted only where the column
-- exists, so this file still runs on a database that has not had 013 yet. The
-- revoke above removes column grants as well, which is why it is restated here.
do $do$
begin
    if exists (select 1 from information_schema.columns
                where table_schema = 'public' and table_name = 'profiles'
                  and column_name = 'school') then
        execute 'grant update (school) on public.profiles to authenticated';
    end if;
end
$do$;

-- The one application path to role='teacher' is
-- public.redeem_teacher_invite(code) in db/migrations/005_teacher_invites.sql:
-- a security-definer function that promotes only auth.uid(), and only against
-- an operator-minted, hashed, expiring code. Its table, teacher_invites, has
-- RLS on and no policies here on purpose - no client role can read it. It is
-- not created in this file because it depends on the migration's pgcrypto.

-- ---------------------------------------------------------------------------
-- assessments
-- ---------------------------------------------------------------------------
-- A student sees: their own typed-up sets, plus the teacher-authored sets
-- belonging to the teacher whose roster they are on, plus the unowned seed set,
-- plus anything a student has deliberately shared into the public library.
-- A teacher sees: their own, plus anything their students created.
--
-- Note what the shared clause does NOT do: it grants select only. Update and
-- delete stay owner-only below, so a shared set can be read and copied by
-- anyone but changed by nobody except the person who wrote it.
drop policy if exists assessments_select on public.assessments;
create policy assessments_select on public.assessments
    for select to authenticated
    using (
        (not is_archived and owner_id = public.app_profile_id())
        or (not is_archived and not student_created and owner_id is null)
        or (not is_archived and not student_created and owner_id = public.app_my_teacher_id())
        or (not is_archived and public.app_teaches(owner_id))
        or (not is_archived and is_shared and student_created)
        or (is_archived and exists (
            select 1 from public.submissions s
             where s.assessment_id = assessments.id
               and s.student_id = public.app_profile_id()
        ))
    );

-- Anyone signed in can author a set, but only as themselves, and a student
-- cannot pass it off as teacher-authored (which would publish it to the class).
drop policy if exists assessments_insert_own on public.assessments;
create policy assessments_insert_own on public.assessments
    for insert to authenticated
    with check (
        owner_id = public.app_profile_id()
        and (student_created or public.app_is_teacher())
    );

drop policy if exists assessments_update_own on public.assessments;
create policy assessments_update_own on public.assessments
    for update to authenticated
    using (owner_id = public.app_profile_id())
    with check (owner_id = public.app_profile_id());

drop policy if exists assessments_delete_own on public.assessments;
create policy assessments_delete_own on public.assessments
    for delete to authenticated
    using (owner_id = public.app_profile_id());

-- ---------------------------------------------------------------------------
-- questions
-- ---------------------------------------------------------------------------
-- Direct reads are for the person who authored the set, for a teacher on sets
-- their students own, and for a teacher on the unowned seed set - not for
-- every teacher on everything (BUG-002, migration 007). A student reads other
-- people's questions through public.student_questions instead, which does not
-- carry the model answer. See "MODEL ANSWERS" at the bottom.
drop policy if exists questions_select on public.questions;
create policy questions_select on public.questions
    for select to authenticated
    using (
        exists (
            select 1 from public.assessments a
             where a.id = questions.assessment_id
               and (not a.is_archived and (a.owner_id = public.app_profile_id()
                    or public.app_teaches(a.owner_id)
                    or (a.owner_id is null
                        and not a.student_created
                        and public.app_is_teacher())))
        )
    );

drop policy if exists questions_write on public.questions;
create policy questions_write on public.questions
    for all to authenticated
    using (
        exists (
            select 1 from public.assessments a
             where a.id = questions.assessment_id
               and a.owner_id = public.app_profile_id()
        )
    )
    with check (
        exists (
            select 1 from public.assessments a
             where a.id = questions.assessment_id
               and a.owner_id = public.app_profile_id()
        )
    );

-- ---------------------------------------------------------------------------
-- student_questions: what a student is allowed to read
-- ---------------------------------------------------------------------------
-- model_answer and marking_criteria are not columns of this view. Not blanked,
-- not filtered in the application - absent. A student querying this view cannot
-- ask for them, because from where they sit those columns do not exist.
--
-- The view is intentionally NOT `security_invoker`, so it runs as its owner and
-- bypasses the questions policy above. That means the visibility rule has to be
-- restated in its WHERE clause, which is what the second half of this does.
-- grading_results_insert reads this view, so Postgres refuses to drop the view
-- while the policy exists. Drop it first; it is recreated further down.
drop policy if exists grading_results_insert on public.grading_results;
drop view if exists public.student_questions;
create view public.student_questions as
    select q.id,
           q.assessment_id,
           q.position,
           q.question_text,
           q.max_marks
      from public.questions q
      join public.assessments a on a.id = q.assessment_id
     where (not a.is_archived and a.owner_id = public.app_profile_id())
        or (not a.is_archived and not a.student_created and a.owner_id is null)
        or (not a.is_archived and not a.student_created and a.owner_id = public.app_my_teacher_id())
        or (not a.is_archived and public.app_teaches(a.owner_id))
        -- Shared library sets, matching assessments_select (BUG-001, 007).
        or (a.is_shared and a.student_created and not a.is_archived)
        or (a.is_archived and exists (
            select 1 from public.submissions s
             where s.assessment_id = a.id
               and s.student_id = public.app_profile_id()
        ));

grant select on public.student_questions to authenticated;

comment on view public.student_questions is
    'Questions without model answers or marking criteria. The student-facing read path.';

-- ---------------------------------------------------------------------------
-- submissions
-- ---------------------------------------------------------------------------
-- The rule the whole product rests on: a student sees their own work and
-- nobody else's. A teacher sees the work of the students on their roster.
drop policy if exists submissions_select on public.submissions;
create policy submissions_select on public.submissions
    for select to authenticated
    using (
        student_id = public.app_profile_id()
        or public.app_teaches(student_id)
    );

drop policy if exists submissions_insert_own on public.submissions;
create policy submissions_insert_own on public.submissions
    for insert to authenticated
    with check (
        exists (
            select 1 from public.assessments a
             where a.id = submissions.assessment_id and not a.is_archived
        )
        and (student_id = public.app_profile_id()
             or public.app_teaches(student_id))
    );

drop policy if exists submissions_update on public.submissions;
create policy submissions_update on public.submissions
    for update to authenticated
    using (student_id = public.app_profile_id() or public.app_teaches(student_id))
    with check (student_id = public.app_profile_id() or public.app_teaches(student_id));

drop policy if exists submissions_delete_own on public.submissions;
create policy submissions_delete_own on public.submissions
    for delete to authenticated
    using (student_id = public.app_profile_id()
        and not public.app_submission_finalised(id)
        -- 015: handed-in work can't be withdrawn once anything is marked on it.
        and (is_self_study
             or not exists (select 1 from public.grading_results g
                             where g.submission_id = submissions.id)));

-- ---------------------------------------------------------------------------
-- submission_answers
-- ---------------------------------------------------------------------------
-- Answers inherit the visibility of the submission they belong to. Written as a
-- lookup rather than a duplicated rule so the two can never disagree.
drop policy if exists submission_answers_all on public.submission_answers;
create policy submission_answers_all on public.submission_answers
    for all to authenticated
    using (
        exists (
            select 1 from public.submissions s
             where s.id = submission_answers.submission_id
               and (s.student_id = public.app_profile_id()
                    or public.app_teaches(s.student_id))
        )
    )
    with check (
        exists (
            select 1 from public.submissions s
             where s.id = submission_answers.submission_id
               and (s.student_id = public.app_profile_id()
                    or public.app_teaches(s.student_id))
        )
    );

-- ---------------------------------------------------------------------------
-- Freezing a student's own submission (BUG-016, migration 007)
-- ---------------------------------------------------------------------------
-- submissions_update and submission_answers_all let a student write their own
-- rows, and Postgres has no column-level RLS. These triggers narrow that for
-- the student only: teacher-uploaded work is read-only to them, everything is
-- frozen once a result is approved or edited, identity columns never change,
-- and only a teacher can make a submission 'reviewed'. The reasoning is in
-- db/migrations/007_bug_fixes.sql. Since 014 a student may also hand in work
-- their own teacher set (unmarked, answers added once): see
-- db/migrations/014_hand_in_teacher_work.sql.
-- Is this a live set owned by the signed-in student's current teacher?
create or replace function public.app_is_my_teachers_set(p_assessment_id text)
returns boolean
language sql
stable
security definer
set search_path = public
as $fn$
    select exists (
        select 1
          from public.assessments a
          join public.profiles me on me.id = public.app_profile_id()
         where a.id = p_assessment_id
           and not a.is_archived
           and not a.student_created
           and me.teacher_id is not null
           and a.owner_id = me.teacher_id
    );
$fn$;
revoke all on function public.app_is_my_teachers_set(text) from public, anon;
grant execute on function public.app_is_my_teachers_set(text) to authenticated;

-- Has anything been marked on this submission yet? Read past RLS on purpose:
-- the trigger needs the answer whoever is asking.
create or replace function public.app_submission_has_results(p_submission_id text)
returns boolean
language sql
stable
security definer
set search_path = public
as $fn$
    select exists (
        select 1 from public.grading_results g where g.submission_id = p_submission_id
    );
$fn$;
revoke all on function public.app_submission_has_results(text) from public, anon;
grant execute on function public.app_submission_has_results(text) to authenticated;

-- 015: does this question belong to this set? Read past RLS on purpose, like
-- the helper above: a student cannot read a teacher's questions table directly.
create or replace function public.app_question_in_set(p_question_id text, p_assessment_id text)
returns boolean
language sql
stable
security definer
set search_path = public
as $fn$
    select exists (
        select 1 from public.questions q
         where q.id = p_question_id
           and q.assessment_id = p_assessment_id
    );
$fn$;
revoke all on function public.app_question_in_set(text, text) from public, anon;
grant execute on function public.app_question_in_set(text, text) to authenticated;

create or replace function public.submissions_guard_student_write()
returns trigger
language plpgsql
set search_path = public
as $fn$
declare
    v_me text := public.app_profile_id();
    v_student_id text;
begin
    if tg_op = 'INSERT' then
        v_student_id := new.student_id;
    else
        v_student_id := old.student_id;
    end if;

    -- Only the student writing their own row is restricted here. Teachers,
    -- and the service role / SQL editor (no profile), are left to RLS.
    if v_me is null
       or v_student_id is distinct from v_me
       or public.app_is_teacher() then
        return new;
    end if;

    if tg_op = 'INSERT' then
        if new.status = 'reviewed' then
            raise exception 'Students can only add their own self-study work.'
                using errcode = '42501';
        end if;
        if new.is_self_study then
            return new;
        end if;
        -- 014: handing in work their own teacher set, unmarked.
        if new.status = 'pending' and public.app_is_my_teachers_set(new.assessment_id) then
            -- 015: one open hand-in per set, and the server, not the student,
            -- sets the attempt number and the date. The teacher's mark is the
            -- teacher's to write.
            if exists (select 1 from public.submissions s
                        where s.student_id = v_me
                          and s.assessment_id = new.assessment_id
                          and not s.is_self_study
                          and s.status <> 'reviewed') then
                raise exception 'You have already handed in this work.'
                    using errcode = '23505';
            end if;
            new.teacher_awarded_score := null;
            new.submitted_at := now();
            select coalesce(max(s.attempt_number), 0) + 1
              into new.attempt_number
              from public.submissions s
             where s.student_id = v_me
               and s.assessment_id = new.assessment_id
               and not s.is_self_study;
            return new;
        end if;
        raise exception 'You can only hand in work your own teacher set.'
            using errcode = '42501';
    end if;

    -- UPDATE by the student themselves.
    if not old.is_self_study then
        raise exception 'Only your teacher can change work they uploaded.'
            using errcode = '42501';
    end if;
    if public.app_submission_finalised(old.id) then
        raise exception 'This work has been reviewed by your teacher and can no longer be changed.'
            using errcode = '42501';
    end if;
    if new.id is distinct from old.id
       or new.student_id is distinct from old.student_id
       or new.assessment_id is distinct from old.assessment_id
       or new.is_self_study is distinct from old.is_self_study
       or new.attempt_number is distinct from old.attempt_number then
        raise exception 'These details of a submission cannot be changed.'
            using errcode = '42501';
    end if;
    if new.status = 'reviewed' and old.status is distinct from 'reviewed' then
        raise exception 'Only a teacher can mark work as reviewed.'
            using errcode = '42501';
    end if;
    return new;
end;
$fn$;

drop trigger if exists submissions_guard_student_write on public.submissions;
create trigger submissions_guard_student_write
    before insert or update on public.submissions
    for each row
    execute function public.submissions_guard_student_write();

create or replace function public.submission_answers_guard_student_write()
returns trigger
language plpgsql
set search_path = public
as $fn$
declare
    v_me text := public.app_profile_id();
    v_submission_id text;
    v_sub public.submissions%rowtype;
begin
    if tg_op = 'DELETE' then
        v_submission_id := old.submission_id;
    else
        v_submission_id := new.submission_id;
    end if;

    select * into v_sub from public.submissions s where s.id = v_submission_id;

    -- No parent row: this is the cascade from deleting the submission itself,
    -- which submissions_delete_own already allowed. Otherwise only the student
    -- writing their own answers is restricted, as above. 014: the answers of
    -- work handed in to the teacher may be added once, before any marking.
    if found
       and v_me is not null
       and v_sub.student_id = v_me
       and not public.app_is_teacher()
       and (public.app_submission_finalised(v_sub.id)
            or (not v_sub.is_self_study
                and not (tg_op = 'INSERT'
                         and not public.app_submission_has_results(v_sub.id)))) then
        raise exception 'This work can no longer be changed.'
            using errcode = '42501';
    end if;

    -- 015: an answer must be for a question of the submission's own set.
    if tg_op <> 'DELETE'
       and v_sub.id is not null
       and v_me is not null
       and v_sub.student_id = v_me
       and not public.app_is_teacher()
       and not public.app_question_in_set(new.question_id, v_sub.assessment_id) then
        raise exception 'That question is not part of this work.'
            using errcode = '42501';
    end if;

    if tg_op = 'DELETE' then
        return old;
    end if;
    return new;
end;
$fn$;

drop trigger if exists submission_answers_guard_student_write on public.submission_answers;
create trigger submission_answers_guard_student_write
    before insert or update or delete on public.submission_answers
    for each row
    execute function public.submission_answers_guard_student_write();

-- ---------------------------------------------------------------------------
-- grading_results
-- ---------------------------------------------------------------------------
-- Readable by the student it concerns and by their teacher.
drop policy if exists grading_results_select on public.grading_results;
create policy grading_results_select on public.grading_results
    for select to authenticated
    using (
        exists (
            select 1 from public.submissions s
             where s.id = grading_results.submission_id
               and (s.student_id = public.app_profile_id()
                    or public.app_teaches(s.student_id))
        )
    );

-- A student's self-study upload produces an AI estimate, so a student must be
-- able to write a grading row for their own submission. What they must NOT be
-- able to do is approve it: teacher_approved_score and review_status are the
-- difference between an estimate and a mark.
drop policy if exists grading_results_insert on public.grading_results;
create policy grading_results_insert on public.grading_results
    for insert to authenticated
    with check (
        suggested_score <= max_marks
        and exists (
            select 1 from public.submissions s
             where s.id = grading_results.submission_id
               and (s.student_id = public.app_profile_id()
                    or public.app_teaches(s.student_id))
        )
        and (
            public.app_teaches(
                (select s.student_id from public.submissions s
                  where s.id = grading_results.submission_id))
            -- A student may only ever insert an unreviewed, unapproved row.
            or (review_status = 'awaiting_review'
                and teacher_approved_score is null
                and teacher_approved_feedback is null
                and exists (
                    select 1 from public.submissions s
                    join public.student_questions q on q.assessment_id = s.assessment_id
                     where s.id = grading_results.submission_id
                       and s.student_id = public.app_profile_id()
                       and s.is_self_study
                       and q.id = grading_results.question_id
                       and q.max_marks = grading_results.max_marks
                ))
        )
    );

-- Only a teacher updates a grading result. This is the review gate: the thing
-- that makes a score official is a teacher, and now the database agrees.
drop policy if exists grading_results_update_teacher on public.grading_results;
create policy grading_results_update_teacher on public.grading_results
    for update to authenticated
    using (
        exists (
            select 1 from public.submissions s
             where s.id = grading_results.submission_id
               and public.app_teaches(s.student_id)
        )
    )
    with check (
        exists (
            select 1 from public.submissions s
             where s.id = grading_results.submission_id
               and public.app_teaches(s.student_id)
        )
    );

-- Students must never receive teacher-only diagnostics. SECURITY DEFINER views
-- own their row predicates, while table SELECT is withheld from client roles.
revoke select on public.grading_results from public, anon, authenticated;
-- Column-level read access, not none. The app writes this table with a plain
-- INSERT or UPDATE (services/repository.py), and finding the row to update
-- reads the key columns. It must NOT upsert: under RLS, INSERT ... ON CONFLICT
-- DO UPDATE needs SELECT on every column, and is refused with 42501.
-- teacher_note, errors and correct_elements stay ungranted, so a direct read
-- cannot reach them; both roles read those through the views.
grant select (submission_id, question_id, max_marks, suggested_score,
              confidence, student_feedback, review_status,
              teacher_approved_score, teacher_approved_feedback, graded_at)
    on public.grading_results to authenticated;
drop view if exists public.student_grading_results;
create view public.student_grading_results as
    select g.submission_id, g.question_id, g.max_marks, g.suggested_score,
           g.confidence,
           coalesce((
               select jsonb_agg(jsonb_build_object(
                   'error_type', item->>'error_type',
                   'explanation', 'Review this step.'
               ))
                 from jsonb_array_elements(g.errors) as items(item)
           ), '[]'::jsonb) as errors,
           g.student_feedback, g.review_status,
           g.teacher_approved_score, g.teacher_approved_feedback
      from public.grading_results g
      join public.submissions s on s.id = g.submission_id
     where s.student_id = public.app_profile_id()
       and not public.app_is_teacher();
grant select on public.student_grading_results to authenticated;

drop view if exists public.teacher_grading_results;
create view public.teacher_grading_results as
    select g.*
      from public.grading_results g
      join public.submissions s on s.id = g.submission_id
     where public.app_teaches(s.student_id);
grant select on public.teacher_grading_results to authenticated;

-- ---------------------------------------------------------------------------
-- study_camps and study_sessions
-- ---------------------------------------------------------------------------
-- A camp is private to the student. A teacher can see that one exists and how
-- it is going, because that is the point of the oversight view.
drop policy if exists study_camps_select on public.study_camps;
create policy study_camps_select on public.study_camps
    for select to authenticated
    using (student_id = public.app_profile_id() or public.app_teaches(student_id));

drop policy if exists study_camps_insert_own on public.study_camps;
create policy study_camps_insert_own on public.study_camps
    for insert to authenticated
    with check (student_id = public.app_profile_id());

drop policy if exists study_camps_delete_own on public.study_camps;
create policy study_camps_delete_own on public.study_camps
    for delete to authenticated
    using (student_id = public.app_profile_id());

-- Deliberately no UPDATE policy on study_camps.
--
-- baseline_percentage is the number the whole improvement story is measured
-- against. If it can be edited after the fact, "I went from 60% to 90%" stops
-- being a claim about the student and becomes a claim about the last person to
-- touch the row. A camp that started from the wrong baseline is deleted and
-- created again, which is honest; it is not quietly rebased.

drop policy if exists study_sessions_select on public.study_sessions;
create policy study_sessions_select on public.study_sessions
    for select to authenticated
    using (
        exists (
            select 1 from public.study_camps c
             where c.id = study_sessions.camp_id
               and (c.student_id = public.app_profile_id()
                    or public.app_teaches(c.student_id))
        )
    );

-- The student owns their own progress: marking a day done, recording a score.
drop policy if exists study_sessions_write_own on public.study_sessions;
create policy study_sessions_write_own on public.study_sessions
    for all to authenticated
    using (
        exists (
            select 1 from public.study_camps c
             where c.id = study_sessions.camp_id
               and c.student_id = public.app_profile_id()
        )
    )
    with check (
        exists (
            select 1 from public.study_camps c
             where c.id = study_sessions.camp_id
               and c.student_id = public.app_profile_id()
        )
    );

commit;

-- ===========================================================================
-- MODEL ANSWERS - the gap this file does not close
-- ===========================================================================
-- public.student_questions keeps model answers out of anything a student's
-- session can read. That is the right shape, and it is enough for a student
-- working through their own typed-up set, which has no model answers anyway.
--
-- It is NOT enough the moment a student's self-study upload is graded against a
-- TEACHER's assessment. Grading compares the answer to the model answer, so
-- whatever performs the grading must be able to read it - and today grading
-- runs in `services/grading_service.py`, inside the student's own session.
--
-- Streamlit runs that Python on the server, not in the browser, so the model
-- answer is not literally shipped to the student's machine. But the credential
-- that fetched it is the student's, and the boundary is then a Python function
-- rather than the database. That is a weaker guarantee than everything else in
-- this file.
--
-- The fix is to move grading behind a Supabase Edge Function holding the
-- service role: the student's session posts a submission id, the function reads
-- the model answer, grades, and writes back a GradingResult - and the student's
-- credential is never able to read the answer at all. That is the next piece of
-- work after the repository port, and until it lands, this is the one rule
-- enforced by convention rather than by Postgres.
