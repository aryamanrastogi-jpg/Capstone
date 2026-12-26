-- Camp Prep AI: all-in-one Supabase setup and repair.
-- Run the ENTIRE file in the Supabase SQL Editor for this app's project.
-- Includes schema, migrations 001-016, final policies and API cache reload.
-- Generated from the current repository SQL files on 2026-10-09.
-- Existing app rows and account roles are preserved; repeat runs are supported.
-- One transaction: any failing statement prevents the setup from committing.
-- Do not add API keys or passwords to this script.

begin;

-- Upgrade the library column before schema.sql creates its index on older databases.
alter table if exists public.assessments
    add column if not exists is_shared boolean not null default false;

-- Source: db/schema.sql
create table if not exists public.profiles (
    id            text primary key,
    auth_user_id  uuid unique references auth.users (id) on delete cascade,
    display_name  text not null check (length(trim(display_name)) between 1 and 60),
    role          text not null default 'student' check (role in ('student', 'teacher')),
    teacher_id    text references public.profiles (id) on delete set null,
    year_group    integer check (year_group between 7 and 11),
    avatar_url    text,
    school        text constraint profiles_school_length
                       check (school is null or length(trim(school)) between 1 and 80),
    created_at    timestamptz not null default now(),

    constraint teacher_has_no_roster check (role = 'student' or teacher_id is null)
);

create index if not exists profiles_teacher_id_idx on public.profiles (teacher_id);
create index if not exists profiles_auth_user_id_idx on public.profiles (auth_user_id);

create table if not exists public.assessments (
    id              text primary key,
    title           text not null check (length(trim(title)) > 0),
    subject         text not null default 'Mathematics',
    curriculum      text not null default 'Cambridge IGCSE',
    grade_level     integer not null check (grade_level between 7 and 11),
    topic           text not null check (length(trim(topic)) > 0),
    assessment_type text not null default 'homework'
                    check (assessment_type in ('homework', 'exercise', 'mock_exam', 'exam')),
    max_marks       numeric(6, 2) not null default 0 check (max_marks >= 0),
    created_at      timestamptz not null default now(),

    owner_id        text references public.profiles (id) on delete set null,
    student_created boolean not null default false,

    is_shared       boolean not null default false,
    is_archived     boolean not null default false,

    copied_from_id  text references public.assessments (id) on delete set null
);

create index if not exists assessments_owner_id_idx on public.assessments (owner_id);
create index if not exists assessments_topic_idx on public.assessments (topic);
create index if not exists assessments_shared_idx
    on public.assessments (is_shared, student_created);

create table if not exists public.questions (
    id               text primary key,
    assessment_id    text not null references public.assessments (id) on delete cascade,
    position         integer not null check (position >= 0),
    question_text    text not null check (length(trim(question_text)) > 0),
    model_answer     text not null default '',
    marking_criteria text not null default '',
    max_marks        numeric(6, 2) not null check (max_marks > 0 and max_marks <= 100),

    unique (assessment_id, position)
);

create index if not exists questions_assessment_id_idx on public.questions (assessment_id);

create table if not exists public.submissions (
    id                    text primary key,
    assessment_id         text not null references public.assessments (id) on delete cascade,
    student_identifier    text not null check (length(trim(student_identifier)) between 1 and 40),
    submission_text       text not null check (length(trim(submission_text)) > 0),
    uploaded_filename     text,
    submitted_at          timestamptz not null default now(),
    status                text not null default 'pending'
                          check (status in ('pending', 'graded', 'reviewed')),
    student_id            text references public.profiles (id) on delete cascade,
    is_self_study         boolean not null default false,
    teacher_awarded_score numeric(6, 2) check (teacher_awarded_score >= 0),
    attempt_number        integer not null default 1 check (attempt_number >= 1)
);

create index if not exists submissions_assessment_id_idx on public.submissions (assessment_id);
create index if not exists submissions_student_id_idx on public.submissions (student_id);

create table if not exists public.submission_answers (
    submission_id text not null references public.submissions (id) on delete cascade,
    question_id   text not null references public.questions (id) on delete cascade,
    answer_text   text not null default '',

    primary key (submission_id, question_id)
);

create table if not exists public.grading_results (
    submission_id             text not null references public.submissions (id) on delete cascade,
    question_id               text not null references public.questions (id) on delete cascade,
    max_marks                 numeric(6, 2) not null check (max_marks > 0),
    suggested_score           numeric(6, 2) not null check (suggested_score >= 0),
    confidence                numeric(4, 3) not null check (confidence between 0 and 1),
    correct_elements          text[] not null default '{}',
    errors                    jsonb not null default '[]'::jsonb,
    student_feedback          text not null default '',
    teacher_note              text not null default '',
    review_status             text not null default 'awaiting_review'
                              check (review_status in ('awaiting_review', 'approved', 'edited', 'flagged')),
    teacher_approved_score    numeric(6, 2) check (teacher_approved_score >= 0),
    teacher_approved_feedback text,
    graded_at                 timestamptz not null default now(),

    primary key (submission_id, question_id),

    constraint suggested_within_max check (suggested_score <= max_marks),
    constraint approved_within_max
        check (teacher_approved_score is null or teacher_approved_score <= max_marks)
);

create index if not exists grading_results_review_status_idx
    on public.grading_results (review_status);

create table if not exists public.study_camps (
    id                  text primary key,
    student_id          text not null references public.profiles (id) on delete cascade,
    topics              text[] not null default '{}',
    started_on          date not null default current_date,
    duration_days       integer not null check (duration_days between 1 and 14),
    baseline_percentage numeric(5, 2) check (baseline_percentage between 0 and 100),
    created_at          timestamptz not null default now()
);

create index if not exists study_camps_student_id_idx on public.study_camps (student_id);

create table if not exists public.study_sessions (
    camp_id      text not null references public.study_camps (id) on delete cascade,
    day          integer not null check (day >= 1),
    topic        text not null,
    questions    text[] not null default '{}',
    method_hints text[] not null default '{}',
    skill_focus  text not null default '',
    completed    boolean not null default false,
    score        integer check (score >= 0),

    primary key (camp_id, day),

    constraint score_within_question_count
        check (score is null or score <= cardinality(questions))
);

create or replace function public.sync_assessment_max_marks()
returns trigger
language plpgsql
security definer
set search_path = public
as $fn$
declare
    target_id text := coalesce(new.assessment_id, old.assessment_id);
begin
    update public.assessments a
       set max_marks = coalesce(
               (select round(sum(q.max_marks), 2)
                  from public.questions q
                 where q.assessment_id = target_id),
               0)
     where a.id = target_id;
    return null;
end;
$fn$;
revoke all on function public.sync_assessment_max_marks() from public, anon;

drop trigger if exists questions_sync_max_marks on public.questions;
create trigger questions_sync_max_marks
    after insert or update of max_marks, assessment_id or delete
    on public.questions
    for each row
    execute function public.sync_assessment_max_marks();

-- Source: db/migrations/001_shared_library.sql
alter table public.assessments
    add column if not exists is_shared boolean not null default false;

alter table public.assessments
    add column if not exists copied_from_id text
        references public.assessments (id) on delete set null;

create index if not exists assessments_shared_idx
    on public.assessments (is_shared, student_created);

-- Source: db/migrations/002_auth_profiles.sql
create or replace function public.handle_new_auth_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $fn$
declare
    new_profile_id text := 'usr_' || substr(replace(new.id::text, '-', ''), 1, 12);
    anonymous_code text := 'S-' || lpad(
        (abs(hashtext(new.id::text)) % 9000 + 1000)::text, 4, '0');
begin
    insert into public.profiles (id, auth_user_id, display_name, role)
    values (new_profile_id, new.id, anonymous_code, 'student')
    on conflict (auth_user_id) do nothing;

    return new;
end;
$fn$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
    after insert on auth.users
    for each row
    execute function public.handle_new_auth_user();

-- Install policy helpers before the roster and review migrations use them.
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

-- Source: db/migrations/003_roster.sql
create table if not exists public.class_invites (
    code       text primary key check (code ~ '^[A-HJ-NP-Z2-9]{6}$'),
    teacher_id text not null references public.profiles (id) on delete cascade,
    created_at timestamptz not null default now(),
    revoked    boolean not null default false
);

create index if not exists class_invites_teacher_idx
    on public.class_invites (teacher_id, revoked);

alter table public.class_invites enable row level security;

drop policy if exists class_invites_own on public.class_invites;
create policy class_invites_own on public.class_invites
    for all to authenticated
    using (teacher_id = public.app_profile_id() and public.app_is_teacher())
    with check (teacher_id = public.app_profile_id() and public.app_is_teacher());

create or replace function public.generate_class_code()
returns text
language plpgsql
security definer
set search_path = public
as $fn$
declare
    alphabet constant text := 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
    candidate text;
    attempts  integer := 0;
begin
    loop
        candidate := '';
        for _i in 1..6 loop
            candidate := candidate ||
                substr(alphabet, floor(random() * length(alphabet))::int + 1, 1);
        end loop;

        exit when not exists (
            select 1 from public.class_invites where code = candidate
        );

        attempts := attempts + 1;
        if attempts > 20 then
            raise exception 'Could not generate an unused class code.';
        end if;
    end loop;

    return candidate;
end;
$fn$;

create or replace function public.rotate_class_code()
returns text
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me   text := public.app_profile_id();
    code text;
begin
    if me is null or not public.app_is_teacher() then
        raise exception 'Only a teacher can issue a class code.';
    end if;

    update public.class_invites
       set revoked = true
     where teacher_id = me and not revoked;

    code := public.generate_class_code();
    insert into public.class_invites (code, teacher_id) values (code, me);
    return code;
end;
$fn$;

create or replace function public.join_class(p_code text)
returns text
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me      text := public.app_profile_id();
    my_role text;
    found   text;
begin
    if me is null then
        raise exception 'Not signed in.';
    end if;

    select role into my_role from public.profiles where id = me;
    if my_role <> 'student' then
        raise exception 'Only a student can join a class.';
    end if;

    select teacher_id into found
      from public.class_invites
     where code = upper(trim(p_code)) and not revoked;

    if found is null then
        raise exception 'That class code is not valid.';
    end if;

    update public.profiles set teacher_id = found where id = me;
    return found;
end;
$fn$;

create or replace function public.leave_class()
returns void
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me text := public.app_profile_id();
begin
    if me is null then
        raise exception 'Not signed in.';
    end if;
    update public.profiles set teacher_id = null where id = me;
end;
$fn$;

create or replace function public.remove_from_roster(p_student_id text)
returns boolean
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me text := public.app_profile_id();
begin
    if me is null or not public.app_is_teacher() then
        raise exception 'Only a teacher can change a roster.';
    end if;

    update public.profiles
       set teacher_id = null
     where id = p_student_id and teacher_id = me;

    return found;
end;
$fn$;

revoke execute on function public.generate_class_code() from public, anon;
revoke execute on function public.rotate_class_code() from public, anon;
revoke execute on function public.join_class(text) from public, anon;
revoke execute on function public.leave_class() from public, anon;
revoke execute on function public.remove_from_roster(text) from public, anon;

grant execute on function public.rotate_class_code() to authenticated;
grant execute on function public.join_class(text) to authenticated;
grant execute on function public.leave_class() to authenticated;
grant execute on function public.remove_from_roster(text) to authenticated;

-- Source: db/migrations/004_profile_details.sql
alter table public.profiles add column if not exists avatar_url text;

create or replace function public.handle_new_auth_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $fn$
declare
    new_profile_id text := 'usr_' || substr(replace(new.id::text, '-', ''), 1, 12);
    anonymous_code text := 'S-' || lpad(
        (abs(hashtext(new.id::text)) % 9000 + 1000)::text, 4, '0');
    given_name text := left(trim(coalesce(new.raw_user_meta_data ->> 'full_name', '')), 60);
begin
    insert into public.profiles (id, auth_user_id, display_name, role)
    values (
        new_profile_id,
        new.id,
        case when given_name = '' then anonymous_code else given_name end,
        'student'
    )
    on conflict (auth_user_id) do nothing;

    return new;
end;
$fn$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
    after insert on auth.users
    for each row
    execute function public.handle_new_auth_user();

revoke update on public.profiles from authenticated;
grant update (display_name, year_group, avatar_url) on public.profiles to authenticated;

create or replace function public.delete_my_account()
returns void
language plpgsql
security definer
set search_path = public
as $fn$
begin
    if auth.uid() is null then
        raise exception 'Not signed in';
    end if;
    delete from auth.users where id = auth.uid();
end;
$fn$;

revoke all on function public.delete_my_account() from public, anon;
grant execute on function public.delete_my_account() to authenticated;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('avatars', 'avatars', true, 2097152,
        array['image/png', 'image/jpeg', 'image/webp'])
on conflict (id) do update
    set public = excluded.public,
        file_size_limit = excluded.file_size_limit,
        allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists avatars_insert_own on storage.objects;
create policy avatars_insert_own on storage.objects
    for insert to authenticated
    with check (bucket_id = 'avatars'
                and (storage.foldername(name))[1] = auth.uid()::text);

drop policy if exists avatars_update_own on storage.objects;
create policy avatars_update_own on storage.objects
    for update to authenticated
    using (bucket_id = 'avatars'
           and (storage.foldername(name))[1] = auth.uid()::text);

drop policy if exists avatars_delete_own on storage.objects;
create policy avatars_delete_own on storage.objects
    for delete to authenticated
    using (bucket_id = 'avatars'
           and (storage.foldername(name))[1] = auth.uid()::text);

drop policy if exists avatars_select_own on storage.objects;
create policy avatars_select_own on storage.objects
    for select to authenticated
    using (bucket_id = 'avatars'
           and (storage.foldername(name))[1] = auth.uid()::text);

-- Source: db/migrations/005_teacher_invites.sql
create extension if not exists pgcrypto with schema extensions;

create table if not exists public.teacher_invites (
    id          bigint generated always as identity primary key,
    code_hash   text not null unique,
    note        text,                                  -- who it was for, for the operator
    max_uses    integer not null default 1 check (max_uses >= 1),
    use_count   integer not null default 0 check (use_count >= 0),
    expires_at  timestamptz not null default now() + interval '7 days',
    created_at  timestamptz not null default now(),
    last_used_by text references public.profiles (id) on delete set null,
    last_used_at timestamptz,
    constraint uses_within_limit check (use_count <= max_uses)
);

alter table public.teacher_invites enable row level security;
revoke all on public.teacher_invites from public, anon, authenticated;

create or replace function public.redeem_teacher_invite(code text)
returns void
language plpgsql
security definer
set search_path = public, extensions
as $fn$
declare
    me        text := public.app_profile_id();
    hashed    text;
    invite_id bigint;
begin
    if me is null then
        raise exception 'Not signed in.';
    end if;

    hashed := encode(
        digest(upper(regexp_replace(coalesce(code, ''), '\s', '', 'g')), 'sha256'),
        'hex');

    select id into invite_id
      from public.teacher_invites
     where code_hash = hashed
       and use_count < max_uses
       and expires_at > now()
     for update;

    if invite_id is null then
        raise exception 'That invite code is not valid.';
    end if;

    update public.teacher_invites
       set use_count = use_count + 1,
           last_used_by = me,
           last_used_at = now()
     where id = invite_id;

    update public.profiles
       set role = 'teacher', teacher_id = null
     where id = me;
end;
$fn$;

revoke all on function public.redeem_teacher_invite(text) from public, anon;
grant execute on function public.redeem_teacher_invite(text) to authenticated;

-- Source: db/migrations/006_submission_attempts.sql
alter table public.submissions
    add column if not exists attempt_number integer not null default 1
    check (attempt_number >= 1);

-- Source: db/migrations/007_bug_fixes.sql
drop policy if exists questions_select on public.questions;
create policy questions_select on public.questions
    for select to authenticated
    using (
        exists (
            select 1 from public.assessments a
             where a.id = questions.assessment_id
               and (a.owner_id = public.app_profile_id()
                    or public.app_teaches(a.owner_id)
                    or (a.owner_id is null
                        and not a.student_created
                        and public.app_is_teacher()))
        )
    );

create or replace view public.student_questions as
    select q.id,
           q.assessment_id,
           q.position,
           q.question_text,
           q.max_marks
      from public.questions q
      join public.assessments a on a.id = q.assessment_id
     where a.owner_id = public.app_profile_id()
        or (not a.student_created and a.owner_id is null)
        or (not a.student_created and a.owner_id = public.app_my_teacher_id())
        or public.app_teaches(a.owner_id)
        or (a.is_shared and a.student_created);

grant select on public.student_questions to authenticated;

comment on view public.student_questions is
    'Questions without model answers or marking criteria. The student-facing read path.';

create or replace function public.app_submission_finalised(p_submission_id text)
returns boolean
language sql
stable
security definer
set search_path = public
as $fn$
    select exists (
        select 1 from public.grading_results g
         where g.submission_id = p_submission_id
           and g.review_status in ('approved', 'edited')
    );
$fn$;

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

    if v_me is null
       or v_student_id is distinct from v_me
       or public.app_is_teacher() then
        return new;
    end if;

    if tg_op = 'INSERT' then
        if not new.is_self_study or new.status = 'reviewed' then
            raise exception 'Students can only add their own self-study work.'
                using errcode = '42501';
        end if;
        return new;
    end if;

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

    if found
       and v_me is not null
       and v_sub.student_id = v_me
       and not public.app_is_teacher()
       and (not v_sub.is_self_study or public.app_submission_finalised(v_sub.id)) then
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

alter table public.study_camps alter column baseline_percentage drop not null;

-- Source: db/migrations/008_qa_hardening.sql
alter table public.assessments
    add column if not exists is_archived boolean not null default false;
alter table public.assessments
    drop constraint if exists assessments_owner_id_fkey;
alter table public.assessments
    add constraint assessments_owner_id_fkey
    foreign key (owner_id) references public.profiles(id) on delete set null;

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

drop policy if exists questions_select on public.questions;
create policy questions_select on public.questions
    for select to authenticated
    using (
        exists (
            select 1 from public.assessments a
             where a.id = questions.assessment_id
               and (not a.is_archived
                    and (a.owner_id = public.app_profile_id()
                    or public.app_teaches(a.owner_id)
                    or (a.owner_id is null and not a.student_created
                        and public.app_is_teacher())))
        )
    );

-- grading_results_insert reads this view, so Postgres refuses to drop the view
-- while the policy exists. Drop it first; it is recreated further down.
drop policy if exists grading_results_insert on public.grading_results;
drop view if exists public.student_questions;
create view public.student_questions as
    select q.id, q.assessment_id, q.position, q.question_text, q.max_marks
      from public.questions q
      join public.assessments a on a.id = q.assessment_id
     where (not a.is_archived and a.owner_id = public.app_profile_id())
        or (not a.is_archived and not a.student_created and a.owner_id is null)
        or (not a.is_archived and not a.student_created
            and a.owner_id = public.app_my_teacher_id())
        or (not a.is_archived and public.app_teaches(a.owner_id))
        or (a.is_shared and a.student_created and not a.is_archived)
        or (a.is_archived and exists (
            select 1 from public.submissions s
             where s.assessment_id = a.id
               and s.student_id = public.app_profile_id()
        ));
grant select on public.student_questions to authenticated;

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

create or replace function public.delete_my_account()
returns void
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me text := public.app_profile_id();
    my_role text;
begin
    if auth.uid() is null or me is null then
        raise exception 'Not signed in';
    end if;
    select role into my_role from public.profiles where id = me;
    if my_role = 'teacher' then
        update public.assessments a
           set is_archived = true, owner_id = null
         where a.owner_id = me
           and exists (select 1 from public.submissions s
                        where s.assessment_id = a.id and s.student_id is not null);
    else
        update public.assessments a
           set is_archived = true, owner_id = null
         where a.owner_id = me
           and exists (select 1 from public.submissions s
                        where s.assessment_id = a.id and s.student_id <> me);
    end if;
    delete from public.assessments where owner_id = me;
    delete from auth.users where id = auth.uid();
end;
$fn$;
revoke all on function public.delete_my_account() from public, anon;
grant execute on function public.delete_my_account() to authenticated;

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
            or (review_status = 'awaiting_review'
                and teacher_approved_score is null
                and teacher_approved_feedback is null
                and exists (
                    select 1 from public.submissions s
                    join public.student_questions q on q.assessment_id = s.assessment_id
                     where s.id = grading_results.submission_id
                       and s.student_id = public.app_profile_id()
                       and q.id = grading_results.question_id
                       and q.max_marks = grading_results.max_marks
                ))
        )
    );

create or replace function public.app_submission_finalised(p_submission_id text)
returns boolean
language sql
stable
security definer
set search_path = public
as $fn$
    select exists (
        select 1 from public.grading_results g
        join public.submissions s on s.id = g.submission_id
         where g.submission_id = p_submission_id
           and s.student_id = public.app_profile_id()
           and g.review_status in ('approved', 'edited', 'flagged')
    );
$fn$;
revoke all on function public.app_submission_finalised(text) from public, anon;
grant execute on function public.app_submission_finalised(text) to authenticated;

drop policy if exists submissions_delete_own on public.submissions;
create policy submissions_delete_own on public.submissions
    for delete to authenticated
    using (student_id = public.app_profile_id()
       and not public.app_submission_finalised(id));

revoke select on public.grading_results from public, anon, authenticated;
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

create table if not exists public.class_join_attempt_windows (
    auth_user_id uuid primary key references auth.users(id) on delete cascade,
    window_started_at timestamptz not null,
    attempts integer not null check (attempts >= 1)
);
alter table public.class_join_attempt_windows enable row level security;
revoke all on public.class_join_attempt_windows from public, anon, authenticated;

create or replace function public.join_class(p_code text)
returns text
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me text := public.app_profile_id();
    my_role text;
    found text;
    attempt_count integer;
begin
    if me is null or auth.uid() is null then
        raise exception 'Not signed in.';
    end if;
    insert into public.class_join_attempt_windows(auth_user_id, window_started_at, attempts)
    values (auth.uid(), now(), 1)
    on conflict (auth_user_id) do update
       set window_started_at = case
               when public.class_join_attempt_windows.window_started_at < now() - interval '15 minutes'
               then now() else public.class_join_attempt_windows.window_started_at end,
           attempts = case
               when public.class_join_attempt_windows.window_started_at < now() - interval '15 minutes'
               then 1 else public.class_join_attempt_windows.attempts + 1 end
    returning attempts into attempt_count;
    if attempt_count > 10 then
        return null;
    end if;
    select role into my_role from public.profiles where id = me;
    if my_role <> 'student' then
        raise exception 'Only a student can join a class.';
    end if;
    select teacher_id into found from public.class_invites
     where code = upper(trim(p_code)) and not revoked;
    if found is null then
        return null;
    end if;
    update public.profiles set teacher_id = found where id = me;
    return found;
end;
$fn$;
revoke all on function public.join_class(text) from public, anon;
grant execute on function public.join_class(text) to authenticated;

revoke all on function public.app_profile_id() from public, anon;
revoke all on function public.app_is_teacher() from public, anon;
revoke all on function public.app_my_teacher_id() from public, anon;
revoke all on function public.app_teaches(text) from public, anon;
grant execute on function public.app_profile_id() to authenticated;
grant execute on function public.app_is_teacher() to authenticated;
grant execute on function public.app_my_teacher_id() to authenticated;
grant execute on function public.app_teaches(text) to authenticated;
revoke all on function public.handle_new_auth_user() from public, anon, authenticated;
revoke all on function public.sync_assessment_max_marks() from public, anon;
revoke all on function public.generate_class_code() from public, anon, authenticated;
revoke all on function public.rotate_class_code() from public, anon;
revoke all on function public.leave_class() from public, anon;
revoke all on function public.remove_from_roster(text) from public, anon;
revoke all on function public.redeem_teacher_invite(text) from public, anon;

-- Source: db/migrations/009_app_feedback.sql
-- One row per survey sent. The author is filled in by the database from the
-- signed-in account, so a client cannot file feedback as somebody else, and
-- the row goes when the account does (Profile > Delete account).
create table if not exists public.app_feedback (
    id          uuid primary key default gen_random_uuid(),
    profile_id  text not null default public.app_profile_id()
                references public.profiles (id) on delete cascade,
    role        text check (role in ('student', 'teacher')),
    rating      smallint not null check (rating between 1 and 5),
    suggestion  text check (length(suggestion) <= 1000),
    comments    text check (length(comments) <= 1000),
    created_at  timestamptz not null default now()
);

create index if not exists app_feedback_created_at_idx
    on public.app_feedback (created_at desc);

-- Write-only from the app: a signed-in user may add their own rows and
-- nothing else. No select, update or delete policy exists, so no client role
-- can read feedback back - the team reads it in the Supabase dashboard.
alter table public.app_feedback enable row level security;

revoke all on public.app_feedback from anon, authenticated;
grant insert (role, rating, suggestion, comments) on public.app_feedback to authenticated;

drop policy if exists app_feedback_insert on public.app_feedback;
create policy app_feedback_insert on public.app_feedback
    for insert to authenticated
    with check (profile_id = public.app_profile_id());

-- Source: db/migrations/010_admin.sql
create extension if not exists pgcrypto with schema extensions;

create table if not exists public.app_admins (
    profile_id  text primary key references public.profiles (id) on delete cascade,
    note        text,                                  -- who and why, for the operator
    created_at  timestamptz not null default now()
);

-- RLS on, no policies: invisible to every client role.
alter table public.app_admins enable row level security;
revoke all on public.app_admins from public, anon, authenticated;

-- ---------------------------------------------------------------------------
-- Who is an admin
-- ---------------------------------------------------------------------------
-- Answers for the caller only, so the app can show or hide the Admin page.
-- It says nothing about anybody else.
create or replace function public.is_app_admin()
returns boolean
language sql
stable
security definer
set search_path = public
as $fn$
    select exists (
        select 1 from public.app_admins a
         where a.profile_id = public.app_profile_id());
$fn$;

revoke all on function public.is_app_admin() from public, anon;
grant execute on function public.is_app_admin() to authenticated;

-- The guard every admin function opens with. Returns the caller's profile id.
-- Not callable by any client role: it only runs inside the definer functions.
create or replace function public.app_require_admin()
returns text
language plpgsql
stable
security definer
set search_path = public
as $fn$
declare
    me text := public.app_profile_id();
begin
    if me is null or not exists (
        select 1 from public.app_admins a where a.profile_id = me
    ) then
        raise exception 'Admin access required.' using errcode = '42501';
    end if;
    return me;
end;
$fn$;

revoke all on function public.app_require_admin() from public, anon, authenticated;

-- ---------------------------------------------------------------------------
-- Invite codes
-- ---------------------------------------------------------------------------
-- Mint a code. The plain code is returned once and never stored.
create or replace function public.admin_create_teacher_invite(
    p_note text,
    p_max_uses integer,
    p_valid_days integer
)
returns text
language plpgsql
volatile
security definer
set search_path = public, extensions
as $fn$
declare
    new_code text;
begin
    perform public.app_require_admin();

    if p_max_uses is null or p_max_uses not between 1 and 20 then
        raise exception 'Uses must be between 1 and 20.';
    end if;
    if p_valid_days is null or p_valid_days not between 1 and 30 then
        raise exception 'Days valid must be between 1 and 30.';
    end if;
    if length(coalesce(p_note, '')) > 120 then
        raise exception 'Keep the note under 120 characters.';
    end if;

    -- Same shape as the operator snippet in 005: 18 upper-case hex characters,
    -- which redeem_teacher_invite normalises and hashes identically.
    new_code := upper(encode(extensions.gen_random_bytes(9), 'hex'));

    insert into public.teacher_invites (code_hash, note, max_uses, expires_at)
    values (
        encode(extensions.digest(new_code, 'sha256'), 'hex'),
        nullif(trim(p_note), ''),
        p_max_uses,
        now() + make_interval(days => p_valid_days)
    );

    return new_code;
end;
$fn$;

revoke all on function public.admin_create_teacher_invite(text, integer, integer) from public, anon;
grant execute on function public.admin_create_teacher_invite(text, integer, integer) to authenticated;

-- Every code, newest first. Hashes are never returned.
create or replace function public.admin_list_teacher_invites()
returns table (
    id            bigint,
    note          text,
    max_uses      integer,
    use_count     integer,
    expires_at    timestamptz,
    created_at    timestamptz,
    last_used_by  text,
    last_used_at  timestamptz
)
language plpgsql
stable
security definer
set search_path = public
as $fn$
begin
    perform public.app_require_admin();

    return query
        select i.id, i.note, i.max_uses, i.use_count, i.expires_at, i.created_at,
               p.display_name, i.last_used_at
          from public.teacher_invites i
          left join public.profiles p on p.id = i.last_used_by
         order by i.created_at desc
         limit 200;
end;
$fn$;

revoke all on function public.admin_list_teacher_invites() from public, anon;
grant execute on function public.admin_list_teacher_invites() to authenticated;

-- Cancel a code now. Already-expired codes are left as they are.
create or replace function public.admin_cancel_teacher_invite(p_invite_id bigint)
returns void
language plpgsql
volatile
security definer
set search_path = public
as $fn$
begin
    perform public.app_require_admin();

    update public.teacher_invites i
       set expires_at = least(i.expires_at, now())
     where i.id = p_invite_id;

    if not found then
        raise exception 'No such invite code.';
    end if;
end;
$fn$;

revoke all on function public.admin_cancel_teacher_invite(bigint) from public, anon;
grant execute on function public.admin_cancel_teacher_invite(bigint) to authenticated;

-- ---------------------------------------------------------------------------
-- Teachers
-- ---------------------------------------------------------------------------
create or replace function public.admin_list_teachers()
returns table (
    profile_id     text,
    display_name   text,
    student_count  bigint,
    is_admin       boolean,
    created_at     timestamptz
)
language plpgsql
stable
security definer
set search_path = public
as $fn$
begin
    perform public.app_require_admin();

    return query
        select t.id, t.display_name,
               (select count(*) from public.profiles s
                 where s.teacher_id = t.id and s.role = 'student'),
               exists (select 1 from public.app_admins a where a.profile_id = t.id),
               t.created_at
          from public.profiles t
         where t.role = 'teacher'
         order by t.display_name;
end;
$fn$;

revoke all on function public.admin_list_teachers() from public, anon;
grant execute on function public.admin_list_teachers() to authenticated;

-- Turn a teacher back into a student. With p_release_students the class goes
-- too: their students' teacher_id is cleared so the roster does not follow a
-- non-teacher. Their assessments and the work handed in against them stay.
create or replace function public.admin_demote_teacher(
    p_profile_id text,
    p_release_students boolean
)
returns void
language plpgsql
volatile
security definer
set search_path = public
as $fn$
declare
    me text := public.app_require_admin();
begin
    if p_profile_id = me then
        raise exception 'You cannot demote yourself.';
    end if;
    if exists (select 1 from public.app_admins a where a.profile_id = p_profile_id) then
        raise exception 'That teacher is an admin. Remove their admin access first.';
    end if;
    if not exists (
        select 1 from public.profiles p
         where p.id = p_profile_id and p.role = 'teacher'
    ) then
        raise exception 'That account is not a teacher.';
    end if;

    if coalesce(p_release_students, false) then
        update public.profiles s
           set teacher_id = null
         where s.teacher_id = p_profile_id;
    end if;

    update public.profiles p
       set role = 'student'
     where p.id = p_profile_id;
end;
$fn$;

revoke all on function public.admin_demote_teacher(text, boolean) from public, anon;
grant execute on function public.admin_demote_teacher(text, boolean) to authenticated;

-- Source: db/migrations/011_admin_passkey.sql

-- 010 kept admins in a table and checked the signed-in account. Gone: the
-- Admin page no longer has an account behind it. Any rows in app_admins
-- are dropped with the table.
drop function if exists public.is_app_admin();
drop function if exists public.admin_list_teachers();
drop function if exists public.app_require_admin();
drop table if exists public.app_admins;

-- ---------------------------------------------------------------------------
-- The guard
-- ---------------------------------------------------------------------------
-- Raises unless the request was made with the service-role key. PostgREST puts
-- the JWT claims in `request.jwt.claims`; the role claim is `service_role`
-- only for that key. Not callable by any client role.
create or replace function public.app_require_admin()
returns void
language plpgsql
stable
security definer
set search_path = public
as $fn$
begin
    if coalesce(
        nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'role',
        ''
    ) <> 'service_role' then
        raise exception 'Admin access required.' using errcode = '42501';
    end if;
end;
$fn$;

revoke all on function public.app_require_admin() from public, anon, authenticated;

-- ---------------------------------------------------------------------------
-- Invite codes
-- ---------------------------------------------------------------------------
-- Mint a code. The plain code is returned once and never stored.
create or replace function public.admin_create_teacher_invite(
    p_note text,
    p_max_uses integer,
    p_valid_days integer
)
returns text
language plpgsql
volatile
security definer
set search_path = public, extensions
as $fn$
declare
    new_code text;
begin
    perform public.app_require_admin();

    if p_max_uses is null or p_max_uses not between 1 and 20 then
        raise exception 'Uses must be between 1 and 20.';
    end if;
    if p_valid_days is null or p_valid_days not between 1 and 30 then
        raise exception 'Days valid must be between 1 and 30.';
    end if;
    if length(coalesce(p_note, '')) > 120 then
        raise exception 'Keep the note under 120 characters.';
    end if;

    -- Same shape as the operator snippet in 005: 18 upper-case hex characters,
    -- which redeem_teacher_invite normalises and hashes identically.
    new_code := upper(encode(extensions.gen_random_bytes(9), 'hex'));

    insert into public.teacher_invites (code_hash, note, max_uses, expires_at)
    values (
        encode(extensions.digest(new_code, 'sha256'), 'hex'),
        nullif(trim(p_note), ''),
        p_max_uses,
        now() + make_interval(days => p_valid_days)
    );

    return new_code;
end;
$fn$;

revoke all on function public.admin_create_teacher_invite(text, integer, integer) from public, anon, authenticated;
grant execute on function public.admin_create_teacher_invite(text, integer, integer) to service_role;

-- Every code, newest first. Hashes are never returned.
create or replace function public.admin_list_teacher_invites()
returns table (
    id            bigint,
    note          text,
    max_uses      integer,
    use_count     integer,
    expires_at    timestamptz,
    created_at    timestamptz,
    last_used_by  text,
    last_used_at  timestamptz
)
language plpgsql
stable
security definer
set search_path = public
as $fn$
begin
    perform public.app_require_admin();

    return query
        select i.id, i.note, i.max_uses, i.use_count, i.expires_at, i.created_at,
               p.display_name, i.last_used_at
          from public.teacher_invites i
          left join public.profiles p on p.id = i.last_used_by
         order by i.created_at desc
         limit 200;
end;
$fn$;

revoke all on function public.admin_list_teacher_invites() from public, anon, authenticated;
grant execute on function public.admin_list_teacher_invites() to service_role;

-- Cancel a code now. Already-expired codes are left as they are.
create or replace function public.admin_cancel_teacher_invite(p_invite_id bigint)
returns void
language plpgsql
volatile
security definer
set search_path = public
as $fn$
begin
    perform public.app_require_admin();

    update public.teacher_invites i
       set expires_at = least(i.expires_at, now())
     where i.id = p_invite_id;

    if not found then
        raise exception 'No such invite code.';
    end if;
end;
$fn$;

revoke all on function public.admin_cancel_teacher_invite(bigint) from public, anon, authenticated;
grant execute on function public.admin_cancel_teacher_invite(bigint) to service_role;

-- ---------------------------------------------------------------------------
-- Teachers
-- ---------------------------------------------------------------------------
create or replace function public.admin_list_teachers()
returns table (
    profile_id     text,
    display_name   text,
    student_count  bigint,
    created_at     timestamptz
)
language plpgsql
stable
security definer
set search_path = public
as $fn$
begin
    perform public.app_require_admin();

    return query
        select t.id, t.display_name,
               (select count(*) from public.profiles s
                 where s.teacher_id = t.id and s.role = 'student'),
               t.created_at
          from public.profiles t
         where t.role = 'teacher'
         order by t.display_name;
end;
$fn$;

revoke all on function public.admin_list_teachers() from public, anon, authenticated;
grant execute on function public.admin_list_teachers() to service_role;

-- Turn a teacher back into a student. With p_release_students the class goes
-- too: their students' teacher_id is cleared so the roster does not follow a
-- non-teacher. Their assessments and the work handed in against them stay.
create or replace function public.admin_demote_teacher(
    p_profile_id text,
    p_release_students boolean
)
returns void
language plpgsql
volatile
security definer
set search_path = public
as $fn$
begin
    perform public.app_require_admin();

    if not exists (
        select 1 from public.profiles p
         where p.id = p_profile_id and p.role = 'teacher'
    ) then
        raise exception 'That account is not a teacher.';
    end if;

    if coalesce(p_release_students, false) then
        update public.profiles s
           set teacher_id = null
         where s.teacher_id = p_profile_id;
    end if;

    update public.profiles p
       set role = 'student'
     where p.id = p_profile_id;
end;
$fn$;

revoke all on function public.admin_demote_teacher(text, boolean) from public, anon, authenticated;
grant execute on function public.admin_demote_teacher(text, boolean) to service_role;

-- Source: db/migrations/012_admin_create_teacher.sql

create or replace function public.admin_make_teacher(p_auth_user_id uuid)
returns text
language plpgsql
volatile
security definer
set search_path = public
as $fn$
declare
    v_profile_id text;
begin
    perform public.app_require_admin();

    update public.profiles p
       set role = 'teacher', teacher_id = null
     where p.auth_user_id = p_auth_user_id
     returning p.id into v_profile_id;

    if v_profile_id is null then
        raise exception 'No profile for that account.';
    end if;

    return v_profile_id;
end;
$fn$;

revoke all on function public.admin_make_teacher(uuid) from public, anon, authenticated;
grant execute on function public.admin_make_teacher(uuid) to service_role;

-- Source: db/migrations/013_classes_and_schools.sql

-- ---------------------------------------------------------------------------
-- classes
-- ---------------------------------------------------------------------------
create table if not exists public.classes (
    id          text primary key
                default ('cls_' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 12)),
    teacher_id  text not null references public.profiles (id) on delete cascade,
    name        text not null check (length(trim(name)) between 1 and 60),
    created_at  timestamptz not null default now()
);

create index if not exists classes_teacher_idx on public.classes (teacher_id);

alter table public.classes enable row level security;

-- A teacher sees and manages their own classes. There is no policy for anybody
-- else, so for a student this table does not exist: my_class() below is how a
-- student learns the name of theirs.
drop policy if exists classes_own on public.classes;
create policy classes_own on public.classes
    for all to authenticated
    using (teacher_id = public.app_profile_id() and public.app_is_teacher())
    with check (teacher_id = public.app_profile_id() and public.app_is_teacher());

-- Only the name can be changed after the fact, and a new row can only say whose
-- class it is and what it is called; the id and the date are the database's.
revoke all on public.classes from public, anon, authenticated;
grant select, delete on public.classes to authenticated;
grant insert (teacher_id, name) on public.classes to authenticated;
grant update (name) on public.classes to authenticated;

-- A code belongs to one class. Deleting a class deletes its codes.
alter table public.class_invites
    add column if not exists class_id text references public.classes (id) on delete cascade;
create index if not exists class_invites_class_idx
    on public.class_invites (class_id, revoked);

-- ---------------------------------------------------------------------------
-- profiles: class_id and school
-- ---------------------------------------------------------------------------
-- Deleting a class leaves anyone still in it on the teacher's roster, in no
-- class (the app only offers to delete an empty one).
alter table public.profiles
    add column if not exists class_id text references public.classes (id) on delete set null;
alter table public.profiles add column if not exists school text;
create index if not exists profiles_class_id_idx on public.profiles (class_id);

do $do$
begin
    if not exists (select 1 from pg_constraint
                    where conname = 'profiles_school_length'
                      and conrelid = 'public.profiles'::regclass) then
        alter table public.profiles add constraint profiles_school_length
            check (school is null or length(trim(school)) between 1 and 80);
    end if;
    -- Like teacher_has_no_roster (schema.sql): a teacher sits in no class.
    if not exists (select 1 from pg_constraint
                    where conname = 'teacher_has_no_class'
                      and conrelid = 'public.profiles'::regclass) then
        alter table public.profiles add constraint teacher_has_no_class
            check (role = 'student' or class_id is null);
    end if;
end
$do$;

-- The school is its owner's to change, like the name and year group. class_id
-- is not in the grant: only the functions below move a student.
grant update (school) on public.profiles to authenticated;

-- ---------------------------------------------------------------------------
-- Existing codes and students move into a "My class" per teacher
-- ---------------------------------------------------------------------------
-- The id is derived from the teacher's, so a re-run finds the same class.
insert into public.classes (id, teacher_id, name)
select 'cls_' || substr(md5(t.id), 1, 12), t.id, 'My class'
  from public.profiles t
 where t.role = 'teacher'
   and not exists (select 1 from public.classes c where c.teacher_id = t.id)
   and (exists (select 1 from public.class_invites i where i.teacher_id = t.id)
        or exists (select 1 from public.profiles s where s.teacher_id = t.id))
on conflict (id) do nothing;

update public.class_invites i
   set class_id = 'cls_' || substr(md5(i.teacher_id), 1, 12)
 where i.class_id is null
   and exists (select 1 from public.classes c
                where c.id = 'cls_' || substr(md5(i.teacher_id), 1, 12));

update public.profiles s
   set class_id = 'cls_' || substr(md5(s.teacher_id), 1, 12)
 where s.role = 'student'
   and s.teacher_id is not null
   and s.class_id is null
   and exists (select 1 from public.classes c
                where c.id = 'cls_' || substr(md5(s.teacher_id), 1, 12));

-- ---------------------------------------------------------------------------
-- Sign-up: name (since 004), and now school and year group, from the metadata
-- ---------------------------------------------------------------------------
-- The role is still never taken from the client: always 'student'.
create or replace function public.handle_new_auth_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $fn$
declare
    new_profile_id text := 'usr_' || substr(replace(new.id::text, '-', ''), 1, 12);
    anonymous_code text := 'S-' || lpad(
        (abs(hashtext(new.id::text)) % 9000 + 1000)::text, 4, '0');
    given_name   text := left(trim(coalesce(new.raw_user_meta_data ->> 'full_name', '')), 60);
    given_school text := trim(left(regexp_replace(
        trim(coalesce(new.raw_user_meta_data ->> 'school', '')), '\s+', ' ', 'g'), 80));
    given_year   text := trim(coalesce(new.raw_user_meta_data ->> 'year_group', ''));
begin
    insert into public.profiles (id, auth_user_id, display_name, role, school, year_group)
    values (
        new_profile_id,
        new.id,
        case when given_name = '' then anonymous_code else given_name end,
        'student',
        nullif(given_school, ''),
        case when given_year ~ '^(7|8|9|10|11)$' then given_year::integer end
    )
    on conflict (auth_user_id) do nothing;

    return new;
end;
$fn$;

-- ---------------------------------------------------------------------------
-- Issuing a code, now for one class
-- ---------------------------------------------------------------------------
create or replace function public.rotate_class_code(p_class_id text)
returns text
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me       text := public.app_profile_id();
    new_code text;
begin
    if me is null or not public.app_is_teacher() then
        raise exception 'Only a teacher can issue a class code.';
    end if;
    if not exists (select 1 from public.classes c
                    where c.id = p_class_id and c.teacher_id = me) then
        raise exception 'That class is not yours.';
    end if;

    -- Revoking is the point: a code that leaked must stop working.
    update public.class_invites
       set revoked = true
     where class_id = p_class_id and not revoked;

    new_code := public.generate_class_code();
    insert into public.class_invites (code, teacher_id, class_id)
    values (new_code, me, p_class_id);
    return new_code;
end;
$fn$;

-- The no-argument form the app called before this migration: the teacher's
-- first class, made as "My class" if they have none.
create or replace function public.rotate_class_code()
returns text
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me          text := public.app_profile_id();
    first_class text;
begin
    if me is null or not public.app_is_teacher() then
        raise exception 'Only a teacher can issue a class code.';
    end if;

    select c.id into first_class
      from public.classes c
     where c.teacher_id = me
     order by c.created_at, c.id
     limit 1;

    if first_class is null then
        first_class := 'cls_' || substr(md5(me), 1, 12);
        insert into public.classes (id, teacher_id, name)
        values (first_class, me, 'My class')
        on conflict (id) do nothing;
    end if;

    return public.rotate_class_code(first_class);
end;
$fn$;

-- ---------------------------------------------------------------------------
-- Joining, leaving, removing: class_id moves with teacher_id
-- ---------------------------------------------------------------------------
-- 008's version with class_id added. Its window is kept: at most 10 tries per
-- account per 15 minutes, and the same null for a throttled and an invalid
-- code, so this cannot become a class-code oracle.
create or replace function public.join_class(p_code text)
returns text
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me            text := public.app_profile_id();
    my_role       text;
    found_teacher text;
    found_class   text;
    attempt_count integer;
begin
    if me is null or auth.uid() is null then
        raise exception 'Not signed in.';
    end if;
    insert into public.class_join_attempt_windows(auth_user_id, window_started_at, attempts)
    values (auth.uid(), now(), 1)
    on conflict (auth_user_id) do update
       set window_started_at = case
               when public.class_join_attempt_windows.window_started_at < now() - interval '15 minutes'
               then now() else public.class_join_attempt_windows.window_started_at end,
           attempts = case
               when public.class_join_attempt_windows.window_started_at < now() - interval '15 minutes'
               then 1 else public.class_join_attempt_windows.attempts + 1 end
    returning attempts into attempt_count;
    if attempt_count > 10 then
        return null;
    end if;
    select role into my_role from public.profiles where id = me;
    if my_role <> 'student' then
        raise exception 'Only a student can join a class.';
    end if;
    select i.teacher_id, i.class_id into found_teacher, found_class
      from public.class_invites i
     where i.code = upper(trim(p_code)) and not i.revoked;
    if found_teacher is null then
        return null;
    end if;
    update public.profiles
       set teacher_id = found_teacher, class_id = found_class
     where id = me;
    return found_teacher;
end;
$fn$;

create or replace function public.leave_class()
returns void
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me text := public.app_profile_id();
begin
    if me is null then
        raise exception 'Not signed in.';
    end if;
    update public.profiles set teacher_id = null, class_id = null where id = me;
end;
$fn$;

create or replace function public.remove_from_roster(p_student_id text)
returns boolean
language plpgsql
security definer
set search_path = public
as $fn$
declare
    me text := public.app_profile_id();
begin
    if me is null or not public.app_is_teacher() then
        raise exception 'Only a teacher can change a roster.';
    end if;

    update public.profiles
       set teacher_id = null, class_id = null
     where id = p_student_id and teacher_id = me;

    return found;
end;
$fn$;

-- ---------------------------------------------------------------------------
-- What a student may know about their class
-- ---------------------------------------------------------------------------
create or replace function public.my_class()
returns table (class_id text, class_name text, teacher_name text, teacher_school text)
language sql
stable
security definer
set search_path = public
as $fn$
    select c.id, c.name, t.display_name, t.school
      from public.profiles me
      join public.profiles t on t.id = me.teacher_id
      left join public.classes c on c.id = me.class_id
     where me.auth_user_id = auth.uid();
$fn$;

-- ---------------------------------------------------------------------------
-- Schools on the app: teachers' schools, names only
-- ---------------------------------------------------------------------------
create or replace function public.list_schools()
returns table (school text)
language sql
stable
security definer
set search_path = public
as $fn$
    select min(trim(p.school))
      from public.profiles p
     where p.role = 'teacher'
       and p.school is not null
       and length(trim(p.school)) > 0
     group by lower(trim(p.school))
     order by 1;
$fn$;

-- ---------------------------------------------------------------------------
-- Becoming a teacher clears the class as well as the roster
-- ---------------------------------------------------------------------------
-- 005's function, with class_id cleared next to teacher_id: a teacher sits in
-- no class (teacher_has_no_class above).
create or replace function public.redeem_teacher_invite(code text)
returns void
language plpgsql
security definer
set search_path = public, extensions
as $fn$
declare
    me        text := public.app_profile_id();
    hashed    text;
    invite_id bigint;
begin
    if me is null then
        raise exception 'Not signed in.';
    end if;

    -- Normalise the way people type: stray spaces and lower case are forgiven.
    hashed := encode(
        digest(upper(regexp_replace(coalesce(code, ''), '\s', '', 'g')), 'sha256'),
        'hex');

    -- `for update` so two people racing for the last use of a code cannot both
    -- get it.
    select id into invite_id
      from public.teacher_invites
     where code_hash = hashed
       and use_count < max_uses
       and expires_at > now()
     for update;

    if invite_id is null then
        -- Identical for unknown, used and expired. Do not split this up.
        raise exception 'That invite code is not valid.';
    end if;

    update public.teacher_invites
       set use_count = use_count + 1,
           last_used_by = me,
           last_used_at = now()
     where id = invite_id;

    update public.profiles
       set role = 'teacher', teacher_id = null, class_id = null
     where id = me;
end;
$fn$;

-- 012's function, with class_id cleared too.
create or replace function public.admin_make_teacher(p_auth_user_id uuid)
returns text
language plpgsql
volatile
security definer
set search_path = public
as $fn$
declare
    v_profile_id text;
begin
    perform public.app_require_admin();

    update public.profiles p
       set role = 'teacher', teacher_id = null, class_id = null
     where p.auth_user_id = p_auth_user_id
     returning p.id into v_profile_id;

    if v_profile_id is null then
        raise exception 'No profile for that account.';
    end if;

    return v_profile_id;
end;
$fn$;

-- 011's function: releasing the students clears their class too.
create or replace function public.admin_demote_teacher(
    p_profile_id text,
    p_release_students boolean
)
returns void
language plpgsql
volatile
security definer
set search_path = public
as $fn$
begin
    perform public.app_require_admin();

    if not exists (
        select 1 from public.profiles p
         where p.id = p_profile_id and p.role = 'teacher'
    ) then
        raise exception 'That account is not a teacher.';
    end if;

    if coalesce(p_release_students, false) then
        update public.profiles s
           set teacher_id = null, class_id = null
         where s.teacher_id = p_profile_id;
    end if;

    update public.profiles p
       set role = 'student'
     where p.id = p_profile_id;
end;
$fn$;

-- 011's function plus the school. Its result type changes, so it is dropped
-- and made again (create or replace cannot change a result type).
drop function if exists public.admin_list_teachers();
create function public.admin_list_teachers()
returns table (
    profile_id     text,
    display_name   text,
    student_count  bigint,
    created_at     timestamptz,
    school         text
)
language plpgsql
stable
security definer
set search_path = public
as $fn$
begin
    perform public.app_require_admin();

    return query
        select t.id, t.display_name,
               (select count(*) from public.profiles s
                 where s.teacher_id = t.id and s.role = 'student'),
               t.created_at,
               t.school
          from public.profiles t
         where t.role = 'teacher'
         order by t.display_name;
end;
$fn$;

-- ---------------------------------------------------------------------------
-- Who may call what
-- ---------------------------------------------------------------------------
revoke all on function public.rotate_class_code(text) from public, anon;
grant execute on function public.rotate_class_code(text) to authenticated;
revoke all on function public.rotate_class_code() from public, anon;
grant execute on function public.rotate_class_code() to authenticated;
revoke all on function public.join_class(text) from public, anon;
grant execute on function public.join_class(text) to authenticated;
revoke all on function public.leave_class() from public, anon;
grant execute on function public.leave_class() to authenticated;
revoke all on function public.remove_from_roster(text) from public, anon;
grant execute on function public.remove_from_roster(text) to authenticated;
revoke all on function public.my_class() from public, anon;
grant execute on function public.my_class() to authenticated;
revoke all on function public.redeem_teacher_invite(text) from public, anon;
grant execute on function public.redeem_teacher_invite(text) to authenticated;
-- Anyone may see which schools are on the app, signed in or not.
revoke all on function public.list_schools() from public;
grant execute on function public.list_schools() to anon, authenticated;
-- Trigger handlers and the admin functions stay out of every client's reach.
revoke all on function public.handle_new_auth_user() from public, anon, authenticated;
revoke all on function public.admin_make_teacher(uuid) from public, anon, authenticated;
grant execute on function public.admin_make_teacher(uuid) to service_role;
revoke all on function public.admin_demote_teacher(text, boolean) from public, anon, authenticated;
grant execute on function public.admin_demote_teacher(text, boolean) to service_role;
revoke all on function public.admin_list_teachers() from public, anon, authenticated;
grant execute on function public.admin_list_teachers() to service_role;

-- Source: db/migrations/014_hand_in_teacher_work.sql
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

-- Source: db/migrations/015_hand_in_hardening.sql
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

-- Source: db/migrations/016_ai_daily_limits.sql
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

-- Source: db/policies.sql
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

alter table public.profiles           enable row level security;
alter table public.assessments        enable row level security;
alter table public.questions          enable row level security;
alter table public.submissions        enable row level security;
alter table public.submission_answers enable row level security;
alter table public.grading_results    enable row level security;
alter table public.study_camps        enable row level security;
alter table public.study_sessions     enable row level security;

drop policy if exists profiles_select_self on public.profiles;
create policy profiles_select_self on public.profiles
    for select to authenticated
    using (auth_user_id = auth.uid() or public.app_teaches(id));

drop policy if exists profiles_update_self on public.profiles;
create policy profiles_update_self on public.profiles
    for update to authenticated
    using (auth_user_id = auth.uid())
    with check (auth_user_id = auth.uid());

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
        or (a.is_shared and a.student_created and not a.is_archived)
        or (a.is_archived and exists (
            select 1 from public.submissions s
             where s.assessment_id = a.id
               and s.student_id = public.app_profile_id()
        ));

grant select on public.student_questions to authenticated;

comment on view public.student_questions is
    'Questions without model answers or marking criteria. The student-facing read path.';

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

revoke select on public.grading_results from public, anon, authenticated;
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

-- Check required read views and access grants before committing.
do $verify_setup$
declare
    missing_views text;
begin
    select string_agg(name, ', ' order by name)
      into missing_views
      from (values ('student_questions'), ('student_grading_results'),
                   ('teacher_grading_results')) as expected(name)
     where to_regclass('public.' || name) is null;
    if missing_views is not null then
        raise exception 'Setup incomplete: missing views %', missing_views;
    end if;
    if not has_table_privilege('authenticated', 'public.student_questions', 'SELECT')
       or not has_table_privilege('authenticated', 'public.student_grading_results', 'SELECT')
       or not has_table_privilege('authenticated', 'public.teacher_grading_results', 'SELECT') then
        raise exception 'Setup incomplete: authenticated read-view grants are missing';
    end if;
    if exists (
        select 1 from (values ('profiles'), ('assessments'), ('questions'),
                             ('submissions'), ('submission_answers'), ('grading_results'),
                             ('study_camps'), ('study_sessions'), ('class_invites'),
                             ('teacher_invites'), ('class_join_attempt_windows'),
                             ('ai_daily_limits'), ('ai_usage')) as expected(name)
        left join pg_class c on c.oid = to_regclass('public.' || expected.name)
        where c.oid is null or not c.relrowsecurity
    ) then
        raise exception 'Setup incomplete: an app table is missing or Row Level Security is disabled';
    end if;
end;
$verify_setup$;

-- Delivered after this transaction commits successfully.
notify pgrst, 'reload schema';
commit;

-- Expected: three rows, each marked OK. Then refresh Streamlit and sign in.
select name as component,
       case when to_regclass('public.' || name) is not null
                 and has_table_privilege('authenticated', 'public.' || name, 'SELECT')
            then 'OK' else 'MISSING' end as status
  from (values ('student_questions'), ('student_grading_results'),
               ('teacher_grading_results')) as expected(name)
 order by name;

