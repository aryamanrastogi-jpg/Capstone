<p align="center"><img src="assets/logo_full.svg" width="320" alt="Camp Prep AI - Persistent Diagnostics &amp; Intensive Mastery"></p>

# Camp Prep AI

**AI-assisted study support for Cambridge IGCSE students, with teacher oversight.**

Students upload the work they have already done — homework, class exercises, mock
exams — and Camp Prep AI shows them where they are actually weak across the whole term,
then builds a short study camp to fix it. Teachers get an oversight view of their
class and a second pair of eyes on their marking.

> **AI output is a recommendation, never a grade.** A student's own uploads produce
> a clearly-labelled *estimate*. A score becomes real only when a teacher reviews
> and approves it. Nothing is ever auto-published.

The initial subject is mathematics, but the models and services are structured so
further subjects can be added without a rewrite.

---

## Why this exists

A student can already paste one question into a chatbot and get feedback. What they
cannot do is ask *"across five months of my homework, what am I actually bad at, and
what should I do about it before the exam?"*

That is the product:

```
upload past work  →  weakness dashboard  →  study camp  →  measured improvement
```

And a design constraint that runs through the whole thing: **pointers, not answers**.
Camp Prep AI tells a student where they went wrong and what to practise. It does not do
their homework for them: a practice question's answer appears only after they try it.

---

## Who it is for

**85% of the product is for students.** Teachers get oversight, not the main journey.

| | Students | Teachers |
|---|---|---|
| **Main job** | See where I'm weak, fix it before the exam | Keep an eye on the class, sign off marks |
| **Pages** | My Work, My Questions, Study Camp, Mock Exam | Class Overview, Create Assessment, Upload Responses, Review Grading, Class Analytics |
| **Sees model answers?** | Never | Always |
| **Scores are** | AI estimates until a teacher confirms | Official once approved |

---

## Features

### Student

| Page | What it does |
|---|---|
| **My Work** | Upload past work (typed, `.txt`, Word `.docx` or digital PDF) and get an instant estimate: score, what went well, which *categories* of mistake, and next steps. Optionally record the mark your teacher gave. |
| **The attempt loop** | Work a set, and the questions you get right — 80% of the marks or better — *settle* and drop out. The next attempt covers only what is left, so your time goes where it is still needed. Capped at 10 attempts — past that, another guess is not what helps, and the app says so. |
| **Compare your attempts** | Every go at a question side by side: what you wrote each time, what it scored, and the change. What you altered between two attempts is the actual learning. |
| **Shared library** | Share a question set and any student can take a copy. A copy is a copy — their own attempts, their own progress, and nothing they do reaches your set. Your answers and scores are never shared. |
| **Guidance** | On any set, *Show me how to approach these* gives the method for each question — how to go at it, what a full answer contains, and the easy marks to lose. Built from the question text alone, so it cannot contain the answer. A set with no answers saved gets this instead of a score. |
| **My Questions** | Type up the questions you have actually been set — a worksheet, a past paper, the end-of-chapter problems — and they become something to work through and track. Answers are optional: most students have the questions and nothing else. Or start from a file: upload the worksheet (PDF, Word or text - a Google Doc downloads as either) and its numbered questions, marks and any answer key fill the table, ready to check and save. Every saved set can be opened, edited (wording, answers, marks, adding or removing a question) or deleted. |
| **Study Camp** | A 3–14 day programme built from your weakest topics. One session a day, difficulty matched to where you actually are, with a fixed baseline so improvement is measured honestly. |
| **Mock Exam** | A timed paper on chosen topics (defaulting to the camp's weak ones), with time set by difficulty: 2 minutes for an easy question (up to 2 marks), 3 for medium, 4 for hard (4 marks or more). Marked on submit and compared topic by topic against where you started. Late papers are marked but labelled as over time. The result is saved to your work as a mock exam, so it counts in Study Camp and the teacher's Class Analytics without using any attempts on the sets its questions came from. |
| **Practice Generator** | Practice picked from your own results: weakest topics first, the error types that keep recurring, at a matching difficulty — and each question says why it was chosen. Method pointers, never worked solutions; type an answer and check it to see the correct one. |
| **Profile** | Name, year group, school and profile photo; change your password; redeem a teacher invite code; delete your account. |
| **My Class** | Join your teacher's class with the code they give you, see which class you are in and who teaches it, or leave it. |

Signing up asks for a name, and optionally your school (pick it from the schools already on the app, or type it) and year group. The public **Schools** page lists the schools that have a teacher on the app.

### Teacher

| Page | What it does |
|---|---|
| **Class Overview** | Roster of your students with averages, weakest topics and last activity, **who has not handed in** each of your assessments yet, and the **mark mismatch panel**. |
| **My Class** | Run several named classes (Year 9 Maths, Year 10 Maths), each with its own join code; issue a new code to stop an old one working; see every student with their class, year group, school and amount of work; filter by class; remove a student. |
| **Create Assessment** | Author questions, model answers, marking criteria and marks - typed, or imported from a question paper file (PDF, Word or text) instead of one cell at a time. Tag the work as homework, exercise, mock exam or exam. Your own assessments can be opened, edited or deleted afterwards; work already handed in stays attached to every question you keep. |
| **Upload Responses** | Add a response on a student's behalf and link it to their account. Uploaded answers are split per question (`Q1`, `1.`, `Question 1`…) with an editable preview; when the split is not confident, the whole text is graded as before and the page says why. |
| **Review Grading** | Accept, edit or flag every AI recommendation. Nothing counts until you act. |
| **Class Analytics** | Score distribution, hardest questions, error categories, revision priorities, and how often you accept the AI unedited. |
| **Reports** | CSV and PDF download of approved and edited results, per student plus a class summary, on Class Analytics and Review Grading. Awaiting-review and flagged results are never included as scores. |

### The mark mismatch panel

When a student records the mark their teacher gave alongside their work, Camp Prep AI
compares it against its own reading. A gap of more than 15 percentage points
(either way) is surfaced to the teacher.

It does **not** claim the teacher was wrong. It says the two readings disagree
enough to be worth a second look — in either direction.

### Review states

| Badge | Meaning |
|---|---|
| ⏳ Awaiting review | AI has suggested a score. It counts for nothing yet. |
| ✓ Approved | Teacher accepted the recommendation unchanged. |
| ✎ Edited by teacher | Teacher changed the score and/or wording. |
| ⚑ Flagged | Parked for a second look. **Excluded from analytics; never yields a score.** |

---

## Technology stack

Python 3.11+ · Streamlit · Pydantic · Pandas · Plotly · PyMuPDF · python-docx · python-dotenv ·
Supabase Python client · Pytest

The whole application runs as a single Streamlit project. No separate frontend,
backend or API server.

**A note on Streamlit:** it is an excellent choice for getting this MVP working
quickly, and a limiting one for a production deployment. The architecture accounts
for that — all logic lives in `services/`, and `views/` only draws. If this ever
moves to a different framework, the services come across unchanged.

---

## Folder structure

```text
.
├── app.py                      # entry point: page config, state init, navigation
├── views/
│   ├── student_home.py         # My Work        (student)
│   ├── my_questions.py         # My Questions   (student)
│   ├── study_camp.py           # Study Camp     (student)
│   ├── dashboard.py            # Class Overview (teacher)
│   ├── create_assessment.py    # (teacher)
│   ├── upload_responses.py     # (teacher)
│   ├── review_grading.py       # (teacher)
│   ├── analytics.py            # (teacher)
│   ├── mock_exam.py            # Mock Exam      (student)
│   ├── practice_generator.py   # (both)
│   ├── my_class.py             # My Class       (both)
│   ├── landing.py              # welcome page with sign-in / sign-up
│   ├── sign_in.py              # (signed out)
│   ├── profile.py              # (signed in)
│   ├── change_password.py      # Choose your password (an admin-made teacher's first sign-in)
│   ├── privacy.py              # Privacy        (both, also signed out)
│   ├── schools.py              # Schools        (public)
│   └── admin.py                # Admin          (at /admin with the passkey, not in the menu)
├── components/
│   ├── answer_split.py         # per-question split preview and editor
│   ├── attempts.py             # renders attempt progress and comparisons
│   ├── auth_forms.py           # sign-in and create-account forms
│   ├── school_picker.py        # the school box on sign-up and Profile
│   ├── report_downloads.py     # CSV / PDF download buttons
│   ├── guidance.py             # renders Guidance
│   ├── layout.py               # page header, sidebar, metrics, empty states
│   ├── charts.py               # one look for every chart in the app
│   ├── feedback.py             # the survey dialog behind the sidebar's Feedback button
│   ├── question_set_editor.py  # see, edit and delete a saved question set
│   ├── question_import.py      # start a question set from an uploaded file
│   ├── navigation.py           # role-aware st.Page / st.navigation
│   └── status_badges.py        # review, submission and confidence badges
├── models/
│   ├── assessment.py           # Assessment, Question, AssessmentType, Subject
│   ├── submission.py           # Submission, SubmissionStatus
│   ├── grading.py              # GradingResult, ErrorItem, ErrorType, ReviewStatus
│   ├── ai_grading.py           # the structured output an AI grader must return
│   ├── attempt.py              # AttemptState, QuestionStanding
│   ├── guidance.py             # Guidance - how to approach a question
│   ├── mock_exam.py            # mock exam models: a timed, in-app sitting
│   ├── study_plan.py           # StudyCamp, StudySession
│   └── user.py                 # User, Role
├── services/
│   ├── grading_service.py      # rule-based grader, teacher decisions, student-safe view
│   ├── grading_prompt.py       # versioned AI grading prompt
│   ├── ai_grading_service.py   # AI provider slot, output validation, fallback
│   ├── ai_usage_service.py     # daily AI limit per account: books every call first
│   ├── gemini_provider.py      # Google Gemini as a GradingModel for AI grading
│   ├── llm_service.py          # shared plumbing for the AI hints and practice
│   ├── grading_evaluation.py   # accuracy metrics against teacher marks
│   ├── answer_splitter.py      # splits uploaded text into per-question answers
│   ├── question_import.py      # reads the questions, marks and answers out of a paper
│   ├── targeted_practice_service.py  # practice from a student's error history
│   ├── mock_exam_service.py    # builds, times and marks mock exams
│   ├── report_service.py       # CSV / PDF reports of approved results
│   ├── auth_service.py         # sign-in, profile, photo, invite codes
│   ├── admin_service.py        # admin actions: teacher accounts, invite codes, teachers
│   ├── roster_service.py       # class rosters: who is in a teacher's class
│   ├── school_service.py       # the school on a profile, and the list of schools
│   ├── feedback_service.py     # the in-app survey; signed-in answers go to app_feedback
│   ├── repository.py           # session-state and Supabase storage behind one API
│   ├── mappers.py              # translation between the domain models and Supabase rows
│   ├── analytics_service.py    # all Pandas maths, including the trend analysis
│   ├── study_camp_service.py   # builds camps from weak topics
│   ├── assessment_service.py   # storage for everything
│   ├── document_service.py     # TXT / Word / digital-PDF text extraction
│   ├── attempt_service.py      # the attempt loop: what is settled, what is left
│   ├── hint_service.py         # guidance + the escalating hint ladder
│   ├── ai_hint_service.py      # AI-written hints: approach guidance and the hint ladder
│   ├── practice_service.py     # template practice generator
│   ├── ai_practice_service.py  # AI-written practice, aimed at what a student got wrong
│   ├── state.py                # central session-state initialisation
│   └── supabase_client.py      # optional Supabase client, demo-mode fallback
├── data/
│   ├── sample_data.py          # anonymised term of seed history
│   ├── grading_eval.json       # teacher-labelled answers for grading accuracy
│   └── samples/                # synthetic assessments and student responses
├── db/                         # schema, RLS policies, numbered migrations
├── docs/                       # deployment, metrics, testing plan, presentation
├── scripts/evaluate_grading.py # grading accuracy report
├── utils/                      # config and validation
├── tests/                      # 1170 pytest tests
├── CODE_WALKTHROUGH.md         # guided tour of the codebase
└── README.md
```

`views/` holds the page scripts, but the menu is defined entirely in
`components/navigation.py`. Because `app.py` calls `st.navigation`, there is
exactly one source of truth for routing, and each role is only ever given its own
pages. The folder is called `views/` on purpose: a folder named `pages/` beside
`app.py` makes Streamlit run those files directly after every server start, until
somebody opens `/`, and lists them all in a raw menu.

---

## Local setup

### 1. Requirements

Python 3.11 or newer:

```bash
python --version
```

### 2. Create and activate a virtual environment

**Windows (PowerShell):**

```bash
py -3 -m venv .venv
```

```bash
.\.venv\Scripts\Activate.ps1
```

**macOS / Linux:**

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Run the app

```bash
streamlit run app.py
```

Opens at <http://localhost:8501>. No credentials needed — it starts in demo mode
with a term of sample data already loaded.

---

## Demo mode

Without `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY`, the app runs in **demo mode**:

- The sidebar shows the label **Demo · sample data, not saved**.
- A synthetic dataset is seeded: 1 teacher, 4 anonymous students, 6 assessments
  across 4 topics, and ~12 weeks of submissions.
- The **"Viewing as" dropdown** in the sidebar switches between students and the
  teacher. This is a demo convenience, **not authentication** — and it is labelled
  as such in the UI. Real sign-in belongs in Supabase Auth, where the role is
  stored server-side and cannot be self-declared.

Demo mode is never silent. The sidebar always states which backend is in use, and
if credentials are present but the connection fails, that is reported as an error
rather than swallowed.

**On persistence:** a full browser reload starts a new Streamlit session and
reseeds the sample data. Data persists while you move between pages using the
sidebar navigation. This goes away when Supabase is connected.

---

## Environment variables

```bash
cp .env.example .env
```

```text
SUPABASE_URL=
SUPABASE_PUBLISHABLE_KEY=
LLM_API_KEY=
LLM_MODEL=gemini:gemini-3.8-flash
```

- All four are **optional**. The app runs fully without any of them.
- Supabase uses only `SUPABASE_PUBLISHABLE_KEY` for its client key.
- `LLM_API_KEY` and `LLM_MODEL` (`provider:model`) switch grading to an AI model.
  Google Gemini is built in: get a free key at https://aistudio.google.com/apikey
  and set `LLM_MODEL=gemini:gemini-3.8-flash` (any Gemini model id works after
  the colon; the 2.5 models are now served only to projects that used them
  before). If a call fails, is rate-limited or returns output that breaks the
  rules, that answer is marked by the rule-based grader instead, and the page
  says the AI was busy.
- AI calls are counted per account per day in the database (migration 016;
  the limits are in the table `ai_daily_limits`). Over the limit, or if the
  count cannot be reached, the built-in marker and templates take over.
- The same key also has Gemini write the hints (approach guidance and the
  step-by-step hint ladder) and the practice questions, aimed at the questions
  a student lost marks on. Each falls back to its built-in templates in the
  same way, and a hint that would reveal an answer is thrown away.
- Deploying? See **[docs/deployment.md](docs/deployment.md)** for the Supabase
  migrations and Streamlit Community Cloud secrets.
- `.env` is git-ignored. Never commit real credentials.

---

## Running the tests

```bash
python -m pytest
```

```bash
python -m pytest -v
```

1170 tests, covering:

- **Score integrity** — negative scores and scores above the maximum are rejected;
  confidence stays within 0–1; assessment totals derive from the questions
- **The review gate** — AI output is never auto-approved; flagged results never
  yield a final score; an edit identical to the suggestion counts as an approval
- **Student privacy** — one student's history can never include another's work, and
  a question set a student typed up is never offered to anyone else
- **Ungradable sets** — a question with no model answer is refused by the grader
  rather than being awarded an invented score, and gets guidance instead
- **Guidance cannot leak** — it is built from the question text alone and contains
  no digits at all, so it cannot restate a value from the model answer
- **The hint ladder** — hints get more pointed with each attempt and never more
  revealing; no rung contains a digit
- **The attempt loop** — 80% of the marks settles a question and less does not, a
  settled question never reopens after a worse later attempt, the cap stops the
  loop, and finishing is distinguished from running out of attempts
- **The library** — a set is private until shared, a copy gets fresh question ids,
  and editing a copy never touches the original
- **Importing a paper** — numbered questions split in order (a numbered list of
  working steps inside a question is not split), marks and answer keys are read,
  nothing is invented, Word list numbers are kept, and anything the AI reading
  returns must be found in the file's own text
- **Editing a set** — a kept question keeps its id, and so its answers and marks; a
  form opened before another save cannot delete questions it never saw; questions
  with reviewed work cannot be removed by the student; a re-marked question scales
  its old scores; deleting a set removes its work, in demo mode too
- **Academic integrity** — student-facing feedback never contains the model answer,
  the marking criteria, or the expected values
- **Longitudinal analysis** — trends group correctly by topic and period; weakest
  topics rank worst-first; every helper survives an empty history
- **Study camps** — the baseline is fixed at creation; progress tracks completion;
  impossible scores are rejected
- **Mark mismatches** — real divergence is flagged, agreement is not
- **Per-question answers** — each question is graded against its own answer; a
  question left out of the answers is graded as blank rather than borrowing
  another question's response; grading can be restricted to a subset of questions
- **Uploads** — unsupported formats rejected, including files whose *contents*
  contradict their extension; filenames sanitised; image-only PDFs reported clearly
- **AI grading** — model output outside 0..max marks, unknown error categories,
  missing fields or feedback that leaks the answer are rejected, and grading falls
  back to the rules
- **Accounts** — no role is ever sent at sign-up; password rules; sign-in lockout
  after repeated failures; invite codes fail identically whether unknown, used or
  expired; profile updates write only name and year group
- **Reports** — only approved and edited results appear as scores
- **The complete workflow** — create, upload, grade, approve, analyse, download
- **Every page renders** in both roles, and neither role is routed to the other's pages

---

## Security and privacy

A prototype. A privacy notice on every page says what is stored and who can see it.

- Accounts store a name and email, and a school and year group if given; only the
  user and their own teacher see them (never the email). Demo students use
  anonymous codes (`S-1101`)
- Joining a class always takes the code the teacher issued, never a pick from a
  list, so nobody can attach themselves to a class or a teacher. A student learns
  their class and teacher's name through `my_class()` (migration 013); they still
  cannot read their teacher's profile
- The public Schools page lists only schools that have a teacher on the app,
  names only, shown as plain text (a typed link never becomes a link)
- Roles are never self-declared: sign-up always creates a student, and the teacher
  role comes only from a hashed, expiring invite code (migration 005), an account
  created on the passkey-locked Admin page (migration 012), or an operator
- Row Level Security on every table; users can update only their name, year group,
  school and photo
- Passwords need 8+ characters with a letter and a number; sign-in locks for 60
  seconds after 5 failures in a session
- Anyone signed in can change their password on Profile (the current one is asked
  for first). A teacher account made on the Admin page starts with a temporary
  password and cannot use the app until its owner has chosen their own. There is
  no emailed "forgot password" route yet: it needs an email provider and Supabase
  Auth settings (see the handover notes for this round)
- The Admin page (`/admin`) is not linked from anywhere, and a wrong passkey is
  counted per visitor, never for the whole server, so one person guessing cannot
  lock the owner out
- Users can delete their own account from Profile
- Data is scoped by student ID in the **service layer**, not in the pages
- Environment variables are never rendered in the UI or written to logs
- Uploads restricted to `.txt`, `.docx` and `.pdf`, capped at 5 MB (a Word file is
  also refused if it would unpack to more than 40 MB)
- File **contents** are checked against the claimed extension
- Uploaded filenames are sanitised before use

---

## Current limitations

- **AI grading needs a Gemini key.** With `LLM_API_KEY` and `LLM_MODEL` set,
  Gemini grades answers and writes hints and practice questions. Without them -
  or whenever a call fails, is rate-limited or breaks the output rules - the
  rule-based keyword and numeric grader is used instead. On
  `data/grading_eval.json` that fallback is within half a mark of the teacher
  76% of the time (`python scripts/evaluate_grading.py`). Every AI mark is still
  a suggestion until a teacher approves it.
- **Demo mode has no real authentication.** The sidebar role switch is a demo
  convenience; real accounts need Supabase and the migrations in
  [docs/deployment.md](docs/deployment.md).
- **Demo mode does not persist.** Signed-in users are stored in Supabase.
- **No handwriting or image support.** Scanned pages are detected and rejected with
  an explanation, not guessed at.
- **Only uploaded files are split per question.** Pasted blocks of text are still
  graded as one block.
- **A student's own set still cannot be *scored* without answers.** The grader
  marks by comparing against a model answer; with none it would invent a number,
  so it gives guidance instead. Real scoring of answer-less work needs the LLM
  grader, not a rule.
- **The settle threshold is a workaround for the grader, not a judgement about
  learning.** A question settles at 80% of its marks (`SETTLE_FRACTION` in
  `models/attempt.py`) because the rule-based grader gives 2.5/3 for a fully
  correct answer — it weighs wording against the marking criteria as well as the
  numbers. Once the LLM grader scores accurately, this should go back up.
  Note half-mark rounding: on a 2-mark question 80% still means full marks.
- **Guidance is shape-matched, not understood.** Eight recognised question shapes
  plus a generic fallback. It reads "find the area" and gives the area method; it
  does not know what the question is actually about.
- **Practice questions are limited to six topics.** Gemini writes them when a
  key is set, targeted by each student's results; otherwise they come from
  templates. Study camps stay on the six template topics so the templates can
  always stand in.

---

## Planned next steps

1. **Measure the Gemini grader** against the rule-based baseline on
   `scripts/evaluate_grading.py`, then raise the settle threshold.
2. **Apply the Supabase migrations and deploy** — step by step in
   [docs/deployment.md](docs/deployment.md).
3. **Teacher user testing** — plan in [docs/user-testing-plan.md](docs/user-testing-plan.md),
   results recorded in [docs/results-template.md](docs/results-template.md).
4. **Assessments per class** — today a teacher's assessments reach every student
   on their roster, whichever class they are in. Setting work for one class is
   the next step for named classes (migration 013 added the classes).
5. **Community and peer tutoring** — post a question you are stuck on, and let
   strong students tutor in the app.

---

## Working on this project

Fortnightly sessions. Aryaman owns the code — AI assistance is fine, but the
expectation is understanding what it does and being able to debug it.

Start with **[CODE_WALKTHROUGH.md](CODE_WALKTHROUGH.md)**: a guided tour that
follows one upload end to end, explains why the tricky bits are the way they are,
and suggests things to try changing.
