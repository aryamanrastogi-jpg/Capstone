-- 015 - harden handed-in work (bug hunt 10 Dec 2026)
--
-- THE PROBLEM THIS SOLVES
--   014 let students hand in work their teacher set. A student sending their
--   own database requests could then:
--   * BUG-Aryaman-01: insert a grading row (full marks, their own feedback) on
--     the handed-in work, which the teacher's Review queue showed as the AI's
--     suggestion, and which also stopped further answers being added;
--   * BUG-Aryaman-02: read the teacher's unchecked AI mark, withdraw the work
--     and hand it in again with better answers;
--   * BUG-Aryaman-03: hand the same set in again and again, and choose the
--     attempt number, the date and a "teacher awarded" mark;
--   * BUG-Aryaman-04: attach answers to questions of another set.
--
-- THE SHAPE
--   * grading_results_insert: the student branch now needs is_self_study.
--     Teachers write the rows on handed-in work, as before.
--   * submissions_delete_own: handed-in work can't be withdrawn once any
--     grading row exists for it. Self-study work is unchanged.
--   * submissions_guard_student_write: one open (not yet reviewed) hand-in per
--     student and set; the server sets attempt_number (1 + earlier hand-ins
--     of that set), submitted_at (now) and teacher_awarded_score (null).
--   * submission_answers_guard_student_write: a student's answer must be for a
--     question of the submission's own set (app_question_in_set).
--   NOT changed: student_grading_results still returns a handed-in row's AI
--   suggestion before the teacher decides (the app hides it). Hiding it in the
--   view also needs app changes; held for Herdy.
--
-- Run after 014_hand_in_teacher_work.sql, on its own. Safe to re-run.
-- If a student already has two open hand-ins of one set, both stay; only new
-- ones are refused. db/policies.sql carries the same definitions.

begin;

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

-- Students write grading rows only for their own self-study work (BUG-Aryaman-01).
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

-- BUG-Aryaman-02 (in part): no withdrawing handed-in work once marking has started.
drop policy if exists submissions_delete_own on public.submissions;
create policy submissions_delete_own on public.submissions
    for delete to authenticated
    using (student_id = public.app_profile_id()
        and not public.app_submission_finalised(id)
        -- 015: handed-in work can't be withdrawn once anything is marked on it.
        and (is_self_study
             or not exists (select 1 from public.grading_results g
                             where g.submission_id = submissions.id)));

-- BUG-Aryaman-03 and -04: the student write guards, as in db/policies.sql.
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

commit;

notify pgrst, 'reload schema';
