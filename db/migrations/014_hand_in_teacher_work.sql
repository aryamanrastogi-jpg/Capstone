-- 014 - students hand in work their teacher set
--
-- THE PROBLEM THIS SOLVES
--   A student never sees the model answers of a teacher's set (BUG-001), so the
--   app cannot score that work in the student's session, and My Work showed
--   only hints with no way to answer. The 007 guard also refused every
--   student insert that was not self-study, so there was no way to hand the
--   work in either: "Not handed in yet" on Class Overview listed everybody.
--
-- THE SHAPE
--   * A student may now insert a submission with is_self_study = false, as
--     'pending', for a set owned by their CURRENT teacher that is not
--     archived. It then goes to the teacher's Review queue, and the teacher
--     marks it there with their own answers.
--   * The answers go in with it, once: a student may add answer rows to a
--     handed-in submission only while nothing has been marked on it. They can
--     never update the submission itself (007 already made teacher-side work
--     read-only to the student), so handed-in work is frozen from the start.
--   * A student may still withdraw (delete) it until the teacher acts on it,
--     as with all their own work (submissions_delete_own, 008).
--   * Everything else in the 007 guards is unchanged.
--
-- Run after 013_classes_and_schools.sql, on its own. Safe to re-run.
-- db/policies.sql carries the same definitions, so re-running it keeps them.

begin;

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

commit;

notify pgrst, 'reload schema';
