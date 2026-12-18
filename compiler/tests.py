import shutil
import tempfile
from datetime import date
from io import BytesIO
from types import SimpleNamespace
from unittest import skipUnless

from django.test import SimpleTestCase, TestCase, override_settings
from pypdf import PdfReader

from bank.models import Bullet, Component, Coursework, Education, Link, Profile, Skill
from presets.models import (
    PresetBullet, PresetComponent, PresetCoursework, PresetEducation, PresetLink, PresetSkill, ResumePreset,
)

from . import services
from .models import Resume

HAS_PDFLATEX = shutil.which('pdflatex') is not None


@skipUnless(HAS_PDFLATEX, 'pdflatex not on PATH')
class SpacingTests(SimpleTestCase):
    """Check rendered geometry: source-string checks cannot catch TeX glue bugs."""

    def entry(self, title, text=None, category=Component.Category.EXPERIENCE):
        return {
            'component': Component(
                category=category, title=title, organization='Organization',
                start_date=date(2024, 1, 1),
            ),
            'bullets': [Bullet(text=text)] if text else [],
        }

    def compile_entries(self, entries, category=Component.Category.EXPERIENCE, educations=None):
        tex = services.jinja_env().get_template('jakes.tex.j2').render(
            preset=SimpleNamespace(include_gpa=True), profile=Profile(name='Spacing Test'),
            header_parts=[], educations=educations or [], skill_groups=[],
            honors=entries if category == Component.Category.HONOR else [],
            sections=[] if category == Component.Category.HONOR else [
                {'category': category, 'label': services.SECTION_TITLES[category], 'entries': entries},
            ],
        )
        result = services.compile_tex(tex)
        self.assertTrue(result.ok, result.error)
        rows = []
        for page_number, page in enumerate(PdfReader(BytesIO(result.pdf)).pages):
            def visit(text, cm, tm, font, size):
                if text.strip():
                    rows.append((text.strip(), page_number, tm[5]))
            page.extract_text(visitor_text=visit)
        return rows, result.page_count

    def position(self, rows, marker):
        # Computer Modern kerning can extract "Fourth" as "F ourth".
        marker = ''.join(marker.split())
        matches = [(page, y) for text, page, y in rows if marker in ''.join(text.split())]
        self.assertEqual(len(matches), 1, marker)
        return matches[0]

    def gap(self, rows, before, after):
        before_page, before_y = self.position(rows, before)
        after_page, after_y = self.position(rows, after)
        self.assertEqual(before_page, after_page)
        return before_y - after_y

    def test_entry_gap_is_independent_of_final_bullet_wrapping(self):
        for category in services.SECTION_TITLES:
            with self.subTest(category=category):
                rows, pages = self.compile_entries([
                    self.entry('First Entry', 'Measured results across multiple teams. ' * 7 + 'WrappedTail', category),
                    self.entry('Second Entry', 'ShortTail', category),
                    self.entry('Third Entry', category=category),
                    self.entry('Fourth Entry', category=category),
                ], category)
                self.assertEqual(pages, 1)
                # Verify the fixture really wrapped before comparing its last line.
                self.assertGreater(self.gap(rows, 'First Entry', 'WrappedTail'), 30)
                wrapped_gap = self.gap(rows, 'WrappedTail', 'Second Entry')
                short_gap = self.gap(rows, 'ShortTail', 'Third Entry')
                self.assertAlmostEqual(wrapped_gap, short_gap, delta=0.2)
                self.assertGreater(wrapped_gap, 17)
                self.assertLess(wrapped_gap, 19)
                self.assertGreater(self.gap(rows, 'Third Entry', 'Fourth Entry'), 12)

    def test_honors_are_compact_with_or_without_coursework(self):
        for with_degree, with_courses in [(False, False), (True, False), (True, True)]:
            with self.subTest(degree=with_degree, courses=with_courses):
                education = Education(school='Test School', degree='Science', start_date=date(2020, 1, 1))
                rows, pages = self.compile_entries([
                    self.entry('First Honor', category=Component.Category.HONOR),
                    self.entry('Second Honor', category=Component.Category.HONOR),
                    self.entry('Third Honor', 'HonorTail', Component.Category.HONOR),
                    self.entry('Fourth Honor', category=Component.Category.HONOR),
                ], Component.Category.HONOR, [
                    {'education': education, 'courses': [Coursework(name='Statistics')] if with_courses else []},
                ] if with_degree else [])
                self.assertEqual(pages, 1)
                self.assertGreater(self.gap(rows, 'First Honor', 'Second Honor'), 12)
                self.assertLess(self.gap(rows, 'First Honor', 'Second Honor'), 18)
                self.assertGreater(self.gap(rows, 'HonorTail', 'Fourth Honor'), 12)
                if with_courses:
                    self.assertGreater(self.gap(rows, 'Statistics', 'First Honor'), 12)

    def test_page_breaks_keep_headings_with_their_first_bullet(self):
        entries = [self.entry(f'Entry-{i:02d}', f'Bullet-{i:02d}') for i in range(30)]
        rows, pages = self.compile_entries(entries)
        self.assertGreater(pages, 1)
        for i in range(30):
            self.assertGreater(self.gap(rows, f'Entry-{i:02d}', f'Bullet-{i:02d}'), 20)


class EscapeTests(TestCase):
    def test_latex_escape_covers_every_special(self):
        self.assertEqual(
            services.latex_escape(r'a & b % c $ d # e _ f { g } h ~ i ^ j \ k < l > m | n'),
            r'a \& b \% c \$ d \# e \_ f \{ g \} h \textasciitilde{} i \textasciicircum{} j \textbackslash{} k'
            r' \textless{} l \textgreater{} m \textbar{} n',
        )

    def test_bullet_markup_escapes_then_bolds(self):
        self.assertEqual(services.bullet_markup('Cut **p95** by 40% & more'), r'Cut \textbf{p95} by 40\% \& more')
        # A lone asterisk is left alone; only paired ** is markup.
        self.assertEqual(services.bullet_markup('a * b'), 'a * b')

    def test_dates(self):
        self.assertEqual(services.fmt_date(date(2025, 6, 1)), 'Jun. 2025')
        self.assertEqual(services.fmt_date(date(2025, 5, 1)), 'May 2025')
        self.assertEqual(services.date_range(date(2024, 9, 1), None), 'Sep. 2024 -- Present')
        self.assertEqual(services.date_range(None, None), '')
        self.assertEqual(services.date_or_range(date(2025, 2, 1), None), 'Feb. 2025')
        self.assertEqual(services.date_or_range(date(2025, 2, 1), date(2025, 5, 1)), 'Feb. 2025 -- May 2025')
        self.assertEqual(services.date_or_range(None, None), '')


class RenderTests(TestCase):
    def setUp(self):
        profile = Profile.load()
        profile.name = 'Jane & Co'
        profile.save()
        self.preset = ResumePreset.objects.create(name='T')
        comp = Component.objects.create(
            category=Component.Category.EXPERIENCE, title='Dev_Ops', organization='ACME',
            start_date=date(2024, 1, 1),
        )
        bullet = Bullet.objects.create(component=comp, text='Did **things** 100%')
        pc = PresetComponent.objects.create(preset=self.preset, component=comp)
        PresetBullet.objects.create(preset_component=pc, bullet=bullet)
        PresetSkill.objects.create(preset=self.preset, skill=Skill.objects.create(name='C++'))
        self.edu = Education.objects.create(school='State U', degree='B.S. CS', start_date=date(2023, 8, 1))
        self.algo = Coursework.objects.create(education=self.edu, name='Algorithms', order=0)
        self.db = Coursework.objects.create(education=self.edu, name='Databases & SQL', order=1)
        PresetEducation.objects.create(preset=self.preset, education=self.edu)

    def test_coursework_line_lists_only_picked_courses_in_preset_order(self):
        PresetCoursework.objects.create(preset=self.preset, coursework=self.db, order=0)
        PresetCoursework.objects.create(preset=self.preset, coursework=self.algo, order=1)
        tex = services.render_tex(self.preset)
        self.assertIn(r'\textbf{Relevant Coursework}: Databases \& SQL, Algorithms}', tex)

    def test_degree_title_prefixes_field_of_study(self):
        self.edu.degree_title = Education.DegreeTitle.BS
        self.edu.degree = 'Computer Science'
        self.edu.save()
        self.assertIn('B.S. Computer Science', services.render_tex(self.preset))

    def test_no_picked_courses_omits_the_coursework_line(self):
        tex = services.render_tex(self.preset)
        self.assertIn('State U', tex)  # a picked education renders even without courses
        self.assertNotIn('Relevant Coursework', tex)

    def test_only_picked_educations_render_in_preset_order(self):
        grad = Education.objects.create(school='Tech Inst', degree='M.S.', start_date=date(2027, 8, 1))
        Education.objects.create(school='Skipped College', degree='A.A.', start_date=date(2020, 8, 1))
        PresetEducation.objects.filter(preset=self.preset).update(order=0)
        PresetEducation.objects.create(preset=self.preset, education=grad, order=1)
        tex = services.render_tex(self.preset)
        self.assertNotIn('Skipped College', tex)
        self.assertLess(tex.index('State U'), tex.index('Tech Inst'))

    def test_course_of_unpicked_education_does_not_render(self):
        PresetCoursework.objects.create(preset=self.preset, coursework=self.algo)
        PresetEducation.objects.filter(preset=self.preset).delete()
        tex = services.render_tex(self.preset)
        self.assertNotIn('State U', tex)
        self.assertNotIn('Algorithms', tex)

    def test_render_escapes_user_strings(self):
        tex = services.render_tex(self.preset)
        self.assertIn(r'Jane \& Co', tex)
        self.assertIn(r'Dev\_Ops', tex)
        self.assertIn(r'\resumeItem{Did \textbf{things} 100\%}', tex)
        self.assertIn('Jan. 2024 -- Present', tex)
        self.assertIn(r'\textbf{Other}{: C++}', tex)
        self.assertNotIn(r'\section{Projects}', tex)  # empty sections are skipped

    def test_header_respects_toggles_and_link_picks(self):
        profile = Profile.load()
        profile.phone, profile.email, profile.location = '555-0100', 'jane@example.com', 'Atlanta, GA'
        profile.save()
        gh = Link.objects.create(profile=profile, link_type=Link.LinkType.GITHUB, url='https://github.com/jane', order=0)
        li = Link.objects.create(profile=profile, link_type=Link.LinkType.LINKEDIN, url='https://linkedin.com/in/jane', order=1)
        Link.objects.create(profile=profile, url='https://jane.dev', order=2)  # not picked
        PresetLink.objects.create(preset=self.preset, link=li, order=0)
        PresetLink.objects.create(preset=self.preset, link=gh, order=1)

        parts = services.resolve_preset(self.preset)['header_parts']
        self.assertEqual(parts[0], '555-0100')
        self.assertIn('jane@example.com', parts[1])
        # Links follow the preset's order, and unpicked links are left out.
        self.assertIn('linkedin.com/in/jane', parts[2])
        self.assertIn('github.com/jane', parts[3])
        self.assertEqual(parts[4], 'Atlanta, GA')
        self.assertEqual(len(parts), 5)

        self.preset.show_phone = self.preset.show_email = self.preset.show_location = False
        parts = services.resolve_preset(self.preset)['header_parts']
        self.assertEqual(len(parts), 2)
        self.assertIn('linkedin.com/in/jane', parts[0])

    def test_project_shows_single_date_unless_it_has_an_end(self):
        project = Component.objects.create(
            category=Component.Category.PROJECT, title='Tiny Shell', start_date=date(2024, 10, 1),
        )
        PresetComponent.objects.create(preset=self.preset, component=project)
        tex = services.render_tex(self.preset)
        self.assertIn('{Oct. 2024}', tex)
        self.assertNotIn('Oct. 2024 -- Present', tex)
        project.end_date = date(2024, 11, 1)
        project.save()
        self.assertIn('{Oct. 2024 -- Nov. 2024}', services.render_tex(self.preset))

    def test_in_progress_certification_replaces_its_date(self):
        cert = Component.objects.create(
            category=Component.Category.CERTIFICATION, title='AWS SAA',
            start_date=date(2026, 12, 1), in_progress=True,
        )
        PresetComponent.objects.create(preset=self.preset, component=cert)
        tex = services.render_tex(self.preset)
        self.assertIn('{In Progress}', tex)
        self.assertNotIn('Dec. 2026', tex)
        cert.in_progress = False
        cert.save()
        self.assertIn('{Dec. 2026}', services.render_tex(self.preset))

    def _add_honor(self):
        honor = Component.objects.create(
            category=Component.Category.HONOR, title='Deans List', start_date=date(2024, 5, 1),
        )
        PresetComponent.objects.create(preset=self.preset, component=honor)

    def test_honors_render_under_education_not_as_a_section(self):
        self._add_honor()
        tex = services.render_tex(self.preset)
        self.assertNotIn(r'\section{Honors}', tex)
        self.assertLess(tex.index('State U'), tex.index('Deans List'))
        self.assertLess(tex.index('Deans List'), tex.index(r'\section{Experience}'))

    def test_honors_render_without_any_education(self):
        self.edu.delete()
        self._add_honor()
        tex = services.render_tex(self.preset)
        self.assertIn(r'\section{Education}', tex)
        self.assertIn('Deans List', tex)

    @skipUnless(HAS_PDFLATEX, 'pdflatex not on PATH')
    def test_compile_to_history_records_resume(self):
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        with override_settings(MEDIA_ROOT=media):
            resume = services.compile_to_history(self.preset)
        self.assertEqual(resume.page_count, 1)
        self.assertFalse(resume.over_limit)
        self.assertTrue(resume.pdf_file.name.startswith(f'resumes/{resume.pk}/'))
        self.assertEqual(Resume.objects.count(), 1)

    @skipUnless(HAS_PDFLATEX, 'pdflatex not on PATH')
    def test_latex_failure_is_reported_not_raised(self):
        result = services.compile_tex(r'\documentclass{article}\begin{document}\undefinedmacro\end{document}')
        self.assertFalse(result.ok)
        self.assertTrue(result.error.startswith('!'))
        self.assertIsNone(result.pdf)
