# AGENTS.md

## Working with the user

Whenever the user says they want to add or change something (a feature, behavior, model, template, UI, etc.), **interview them before implementing**. Use the available user-question tool.

Make the interview dynamic and specific to the change, not a fixed checklist:

- First read the relevant code so questions are grounded in how things actually work today (e.g. "Right now `save` drops a bullet whose parent component is unchecked — should the new X follow that rule?").
- Ask about the real decisions and trade-offs _this_ change raises, with concrete options drawn from the codebase, rather than generic questions.
- Let each answer shape the next round: follow up on anything an answer opens up, and skip questions whose answers are already obvious from the request or the code.
- Stop once the request is unambiguous, then summarize the agreed plan and proceed.

## What this is

ResumeBank is a single-user, local Django app. It stores reusable resume pieces in SQLite, lets the user select and order them in a **preset**, and compiles the preset to PDF by rendering a Jinja2 LaTeX template and running `pdflatex`. Local design notes live in the gitignored `docs/` directory (`datamodel.md`, `features.md`, `techstack.md`).

## Commands

Use the project virtual environment at `.venv/`. On Windows, VS Code uses `.venv\Scripts\python.exe`. For a fresh setup, create the environment with `python -m venv .venv`, copy `.env.example` to `.env`, and set `DJANGO_SECRET_KEY` before running Django commands.

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
python manage.py check
python manage.py test
python manage.py test bank
python manage.py test compiler.tests.SpacingTests
```

Run `python manage.py makemigrations` after model changes, then `python manage.py migrate`. Use `python manage.py createsuperuser` for optional access to `/admin/`. The Component Manager at `/` and its editors handle normal data entry. `launch.bat` starts or reuses the local dev server and opens ResumeBank in an Edge app window.

PDF compilation requires `pdflatex` on PATH from a TeX distribution such as MiKTeX or TeX Live. Compiler tests that run `pdflatex` skip when the executable is missing. `python manage.py seed` deletes the existing bank data, presets, and compile history rows before loading sample bank data and presets.

## Architecture

Three Django apps, one project package (`ResumeBank/`), project-level `templates/base.html` and `static/css/site.css`.

| App        | URL prefix  | Role                                                                                                                                                                                                         |
| ---------- | ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `bank`     | `/`         | `Profile` + `Link`, `Education` + `Coursework`, `Component` + `Bullet`, and `Skill`. Component Manager editors use ModelForms and one-level inline formsets. Skills use a separate HTMX board at `/skills/`. |
| `presets`  | `/presets/` | `ResumePreset` and its join tables `PresetComponent` / `PresetBullet` / `PresetSkill` / `PresetEducation` / `PresetCoursework` / `PresetLink`. Preset list and the **workspace** page.                       |
| `compiler` | `/compile/` | `Resume` — immutable compile-history rows. `compiler/services.py` owns the Jinja2 → pdflatex → pypdf pipeline; views are the preview / save-to-history endpoints the workspace calls, plus the history page. |

### Page model

The workspace (`/presets/<id>/`, `presets/templates/presets/workspace.html`) is Overleaf-style: the structure form on the left auto-saves, the real PDF on the right recompiles. Wiring, all HTMX (vendored at `static/js/htmx.min.js`):

1. An `input` event in `#structure` triggers `POST /presets/<id>/save/` after a 500 ms debounce. `presets.views.save` saves preset settings and rewrites the joins in one transaction. The HTMX response updates `#save-status` and sends `HX-Trigger: preset-saved`.
2. `#preview` requests `GET /compile/<id>/preview/` on `load` and `preset-saved from:body`. The Recompile button calls the same endpoint. `services.compile_preview` writes `media/previews/<id>/resume.tex` on each attempt and replaces `resume.pdf` on success. `compiler/_preview.html` shows the page count or error log tail, with a cache-busted `<iframe>` for the latest successful PDF. The preview creates no history row.
3. "Save to history" sends `POST /compile/<id>/`. `services.compile_to_history` creates the `Resume` row after compilation succeeds. A failed compile raises `CompileError` before creating a row. History and PDF/TeX downloads are available at `/compile/history/`.

Preview and history use the same `render_tex` and `compile_tex` functions. Each preview request runs a fresh compile.

### Data model decisions (read these before touching models)

- **`Component` is one table** for Experience / Project / Leadership / Honor / Certification, distinguished by `category`. Do not add per-category models. Honor/Certification store their single date in `start_date` (`save()` clears `end_date`, see `Component.SINGLE_DATE`). A Project shows `start_date` alone unless it has an `end_date`, then a range (`services.date_or_range`). For Experience/Leadership a null `end_date` means "Present". `tech_stack` is projects-only: `save()` clears it for every other category. `in_progress` is certifications-only (likewise cleared by `save()`): the PDF shows "In Progress" in place of the date, and the date is kept for when the cert is finished. The editor hides End date for honor/cert, tucks it behind "+ add end date" for projects, and shows Tech stack only for projects and In progress only for certs (hiding the date while ticked) (`component_preview.js` `syncFields`).
- **`Profile` is a singleton.** `save()` forces `pk=1`, `Profile.load()` fetches or creates it, and `ProfileAdmin.has_add_permission` prevents a second row in admin. `ProfileForm.clean_phone` normalizes ten-digit US numbers with an optional leading `1` to `(555) 123-4567` and allows a blank value. The compiler reads the stored phone number as-is. `LinkForm` accepts a URL without a scheme and assumes `https`.
- **Presets reference bank rows.** Editing a bank row affects every preset that uses it. Each join table has an `order` field and a uniqueness constraint on its pair of foreign keys. `PresetBullet` belongs to a `PresetComponent`. `PresetEducation` selects and orders degrees, while `PresetCoursework` belongs directly to the preset and selects the courses for each chosen degree's "Relevant Coursework" line. The workspace saves courses and bullets only under selected parents. A degree gets a coursework line when it has picked courses and displays GPA when `include_gpa` is enabled and a GPA is present. `Education.display_degree` combines the optional `degree_title` with the field of study stored in `degree`.
- **The header uses the shared profile.** Each preset controls `show_phone`, `show_email`, and `show_location` and selects its links through `PresetLink`. The line renders in phone, email, links, location order. New degrees, courses, and links are opt-in per preset.
- **Ordering applies within a section or group.** Rows may share an `order` value. Jake's template renders Education first, component sections in `Component.Category` order, and Technical Skills last. Honors render within Education even when no degree is picked. `Skill.Group` controls skill group order.
- **Preset usage comes from the join tables.** Bank-side relations use the default reverse accessors. Component deletion counts `presetcomponent_set`, the component editor shows `presetbullet_set` counts for bullets, and the skills board annotates `Count('presetskill')`. Education deletion uses the shared confirmation page with a zero usage count. Coursework and link editors currently omit preset usage counts.
- **`Resume` rows are history.** `preset` is `SET_NULL` with `preset_name` snapshotted; `page_count`/`over_limit` are computed at compile time. Files go to `media/resumes/<resume_id>/` via `resume_upload_path`, so the row must be saved (pk assigned) before files are attached.

### Implementation conventions

- **Workspace form** (`presets/templates/presets/_structure_form.html`) uses one plain HTML form. It posts the preset name, page limit, GPA and header toggles, and checked `comp_<id>`, `bullet_<id>`, `skill_<id>`, `edu_<id>`, `course_<id>`, and `link_<id>` inputs with hidden `_order` siblings. Each `.sortable` groups picked `.sort-item` rows first in preset order, then unpicked rows in bank order (`presets.views._picked_first`). `base.html` keeps checked rows first and renumbers `input.pos` fields after a reorder before firing `input` to auto-save. Arrow buttons reorder picked rows among picked neighbors. Picked skill pills use drag and drop, and each skill group has `all` and `none` controls. Unchecking a component or education row disables its child inputs. `presets.views._rewrite_joins` also enforces the parent selections on save. The Component Manager uses one-level inline formsets for Component → Bullet, Education → Coursework, and Profile → Link.
- **Skills board** (`/skills/`): no formset. `bank/_skill_board.html` shows one card per `Skill.Group` holding a list of rows (an always-editable name input, ⠿ drag handle, use count, ×) with a blank add row last (enum order, empty groups included). Each action is its own `@require_POST` endpoint (`skill_add` / `skill_rename` / `skill_delete` / `skill_move`) that returns the whole board fragment (`hx-target="#skill-board"`, outerHTML). Add splits on commas/newlines and skips case-insensitive duplicates within the group; move takes the target group's full `ids` list and renumbers `order` by index. Rename-on-change, Enter/↑/↓ row navigation and handle drag live in `static/js/skill_board.js`, delegated on `document` so they survive swaps; it records the focused row on `htmx:beforeSwap` and restores it after settle so a blur-save never steals focus. Delete confirms (`hx-confirm`) only when `presetskill` uses exist.
- **LaTeX rendering.** `compiler.services.jinja_env()` uses `\BLOCK{...}`, `\VAR{...}`, and `\#{...}` delimiters. A Jinja comment ends at the first `}`. `render_tex` loads `templates/latex/<preset.template>.tex.j2`. Jake's Resume is the current template choice. Apply `latex` to plain user text and `bullet` to bullet text so escaping happens before `**bold**` becomes `\textbf{}`. `services.SECTION_TITLES` supplies the component headings. Jake's template skips empty sections and controls entry and bullet spacing through its list macros, with a tighter list for honors. Avoid `items` as a template dict key because Jinja can resolve it to `dict.items`.
- **Editor preview.** Component and education new/edit pages (`_edit(..., preview=True)`) draw an HTML preview from the unsaved form via `static/js/component_preview.js`. The preview uses vendored Latin Modern fonts (`static/fonts/`) at Jake's text width. Keep its date formatting, bold markup, headings, and `static/css/site.css` bullet spacing aligned with `compiler/services.py` and the LaTeX template. The education preview shows any entered GPA and all entered coursework because preset selections only apply when compiling a preset.
- **Compile.** `services.compile_tex` runs `pdflatex -interaction=nonstopmode -halt-on-error` in a temporary directory with a 60-second timeout. It returns a `CompileResult` with `ok=False` for LaTeX failures, using the first `!` log line when available. Views compile synchronously and use `pypdf` to count pages. Keep Jake's template compatible with the local TinyTeX setup by avoiding unused package dependencies such as `babel`, `fontawesome5`, and `marvosym`. `compiler.tests.SpacingTests` inspects compiled PDF positions for entry gaps, honors spacing, and page breaks.
- **HTMX conventions**: CSRF via `hx-headers` on `<body>` in `base.html`; fragments live in `_*.html` templates; the top-bar history slot only shows flash messages when rendered as the HTMX response (`show_messages`), because `base.html` already renders them on full pages.
