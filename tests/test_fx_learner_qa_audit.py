"""Tests for the fx-learner changes of the pilot QA/UX audit (registration states, filters, shared chrome,
English fallbacks, the 404 and contact pages, the main.html override).

The real fx-learner templates are rendered through Mako on top of the real indigo partials they include, with
stubs for the platform modules and for the platform's own templates; no Open edX needed.
Run:  python -m unittest discover -s tests -v      (needs `pip install mako`)
"""

import datetime
import re
import sys
import tempfile
import types
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

from mako import codegen, lexer
from mako.lookup import TemplateLookup

HERE = Path(__file__).parent
THEMES = HERE.parent / "tutorindigo" / "templates"
FXL = THEMES / "fx-learner" / "lms" / "templates"
INDIGO = THEMES / "indigo" / "lms" / "templates"
SASS = THEMES / "fx-learner" / "lms" / "static" / "sass" / "fxl"
PLATFORM_MAIN = Path("/openedx/edx-platform/lms/templates/main.html")

COURSE_A = "course-v1:org+A+run"
COURSE_B = "course-v1:org+B+run"

# Stand-ins for the platform's own templates (the page chrome and the asset helpers are not under test).
TEMPLATE_STUBS = {
    "main.html": '<%def name="login_query()"></%def>${next.body()}',
    "static_content.html": (
        '<%def name="url(path)">/static/${path}</%def>'
        '<%def name="get_platform_name()"><% return context.get("PLATFORM", "منصة") %></%def>'
        '<%def name="renderReact(component, id, props)"></%def>'
        '<%def name="dir_rtl()"><% return "rtl" %></%def>'
        '<%def name="get_value(key, default=None)"><% return default %></%def>'
    ),
    "fx_templates/fx_language_selector.html": "",
    "fx_templates/fx_head_extra.html": "",
    "fx_templates/fx_css_override.html": "",
    "video_modal.html": "",
}


def program(course_id, **extra):
    data = {"id": course_id, "title": "Program " + course_id, "about_url": "/courses/%s/about" % course_id,
            "category_ids": [], "status": "open", "price": None}
    data.update(extra)
    return data


class Tags(HTMLParser):
    """The start tags of a page, as (tag, attrs dict)."""

    def __init__(self, html):
        super().__init__()
        self.tags = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def find(self, tag, **attrs):
        return [found for name, found in self.tags
                if name == tag and all(value in (found.get(key) or "").split() or found.get(key) == value
                                       for key, value in attrs.items())]


class ThemeCase(unittest.TestCase):
    """Loads the fx-learner templates with stubbed platform modules. `plugin` is the learner_theme helper module."""

    def env(self, config=None, lang="ar", plugin=None, settings=None):
        def mod(name, **attrs):
            module = types.ModuleType(name)
            module.__dict__.update(attrs)
            return module

        self.config = config or {}
        helpers_pkg = mod("futurex_openedx_extensions.helpers")
        branding = mod("lms.djangoapps.branding.api", get_footer=lambda **kwargs: {},
                       get_base_url=lambda secure: "/", get_logo_url=lambda secure: "")
        stubs = {name: mod(name) for name in (
            "django", "lms", "lms.djangoapps", "lms.djangoapps.courseware", "lms.djangoapps.certificates",
            "openedx", "openedx.core", "openedx.core.djangolib", "openedx.core.djangoapps",
            "openedx.core.djangoapps.content", "openedx.core.djangoapps.content.course_overviews",
            "futurex_openedx_extensions", "eox_nelp",
        )}
        stubs.update({
            "django.conf": mod("django.conf", settings=types.SimpleNamespace(FEATURES={}, **(settings or {}))),
            "django.urls": mod("django.urls", reverse=lambda name, args=None: "/%s/%s" % (name, (args or [""])[0])),
            "django.utils": mod("django.utils", timezone=types.SimpleNamespace(now=lambda: None)),
            "django.utils.translation": mod(
                "django.utils.translation", get_language=lambda: lang, gettext=lambda text: text,
                pgettext=lambda context, text: text,
            ),
            "futurex_openedx_extensions.helpers": helpers_pkg,
            "futurex_openedx_extensions.helpers.tenants": mod(
                "futurex_openedx_extensions.helpers.tenants",
                get_config_current_request=lambda keys: {"values": {key: self.config.get(key) for key in keys}},
            ),
            "lms.djangoapps.branding": mod("lms.djangoapps.branding", api=branding),
            "lms.djangoapps.branding.api": branding,
            "lms.djangoapps.courseware.courses": mod(
                "lms.djangoapps.courseware.courses",
                get_course_about_section=lambda request, course, section: request.sections.get(section, ""),
            ),
            "lms.djangoapps.certificates.data": mod(
                "lms.djangoapps.certificates.data", CertificateStatuses=types.SimpleNamespace(downloadable="d")),
            "lms.djangoapps.certificates.models": mod("lms.djangoapps.certificates.models", GeneratedCertificate=None),
            "openedx.core.djangolib.js_utils": mod("openedx.core.djangolib.js_utils", js_escaped_string=str),
            "openedx.core.djangolib.markup": mod(
                "openedx.core.djangolib.markup", HTML=_Markup, Text=str, clean_dangerous_html=_Markup),
            "openedx.core.djangoapps.content.course_overviews.models": mod(
                "openedx.core.djangoapps.content.course_overviews.models", CourseOverview=None),
            "eox_nelp.effort": mod("eox_nelp.effort", format_effort_hours=str),
        })
        if plugin is not None:
            helpers_pkg.learner_theme = plugin
            stubs["futurex_openedx_extensions.helpers.learner_theme"] = plugin
        patcher = mock.patch.dict(sys.modules, stubs)
        patcher.start()
        self.addCleanup(patcher.stop)

        stub_dir = tempfile.TemporaryDirectory()
        self.addCleanup(stub_dir.cleanup)
        for name, text in TEMPLATE_STUBS.items():
            path = Path(stub_dir.name) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        # The theme chain of an fx-learner tenant: fx-learner first, then its parent theme indigo. The default
        # filter is the platform's (edxmako): text is not escaped unless a template asks for `h`.
        self.lookup = TemplateLookup(directories=[stub_dir.name, str(FXL), str(INDIGO)], input_encoding="utf-8",
                                     default_filters=["decode.utf8"])
        return self.lookup.get_template("/fx_learner/helpers.html").module

    def render(self, uri, **context):
        context.setdefault("request", request())
        context.setdefault("LANGUAGE_CODE", "ar")
        return self.lookup.get_template(uri).render(**context)


class _Markup(str):
    """What the platform's HTML() returns: text that the `h` filter leaves as it is."""

    def __html__(self):
        return self


def request(path="/", host="tenant.example", **extra):
    return types.SimpleNamespace(path=path, get_host=lambda: host, is_secure=lambda: True, COOKIES={},
                                 user=types.SimpleNamespace(is_authenticated=False), **extra)


ANONYMOUS = types.SimpleNamespace(is_authenticated=False)
LEARNER = types.SimpleNamespace(is_authenticated=True, first_name="Ali", last_name="", email="ali@example.com",
                                profile=types.SimpleNamespace(name="Ali Example"))


class RegistrationStateTest(ThemeCase):
    """F1 / U6: "by invitation" is a state of its own; an enrolled learner sees "Enrolled"."""

    def test_invite_only_badge_in_both_languages(self):
        self.assertEqual(self.env(lang="ar").status_info({"status": "invite_only"}), ("بدعوة فقط", "invite"))
        self.assertEqual(self.env(lang="en").status_info({"status": "invite_only"}), ("By invitation", "invite"))

    def test_enrolled_replaces_the_public_state(self):
        for status in ("open", "invite_only", "closed", "full", "upcoming", None):
            with self.subTest(status=status):
                self.assertEqual(self.env(lang="ar").status_info({"status": status}, enrolled=True), ("مسجّل", "ok"))
        self.assertEqual(self.env(lang="en").status_info({"status": "open"}, enrolled=True), ("Enrolled", "ok"))

    def test_a_state_the_theme_does_not_know_shows_no_badge(self):
        helpers = self.env()
        for status in ("waitlist", "", None, 5):
            with self.subTest(status=status):
                self.assertEqual(helpers.status_info({"status": status}), ("", ""))
                self.assertEqual(helpers.status_label(status), "")
        self.assertEqual(helpers.facet_codes(program(COURSE_A, status="waitlist"))["status"], "")

    def test_view_fallback_reads_the_course_invitation_flag(self):
        helpers = self.env()

        class Course:
            id = COURSE_A
            display_name_with_default = "Course"
            course_image_url = effort = enrollment_start = start = None
            invitation_only = True

            def is_enrollment_open(self):
                return True

        self.assertEqual(helpers.from_course(Course())["status"], "invite_only")
        Course.invitation_only = False
        self.assertEqual(helpers.from_course(Course())["status"], "open")
        del Course.invitation_only  # an overview without the field
        self.assertEqual(helpers.from_course(Course())["status"], "open")

    def test_view_fallback_puts_invitation_before_upcoming(self):
        helpers = self.env()
        now = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
        soon = now + datetime.timedelta(days=7)
        patcher = mock.patch.object(helpers.timezone, "now", lambda: now)
        patcher.start()
        self.addCleanup(patcher.stop)

        class Course:
            id = COURSE_A
            display_name_with_default = "Course"
            course_image_url = effort = start = None
            enrollment_start = soon
            invitation_only = True

            def is_enrollment_open(self):
                return False

        self.assertEqual(helpers.from_course(Course())["status"], "invite_only")
        Course.invitation_only = False
        item = helpers.from_course(Course())
        self.assertEqual((item["status"], item["start_date"]), ("upcoming", soon.isoformat()))
        Course.invitation_only = True
        Course.enrollment_start = None  # registration over: closed wins over the invitation
        self.assertEqual(helpers.from_course(Course())["status"], "closed")

    def test_home_features_open_then_invitation_then_upcoming(self):
        helpers = self.env()
        programs = [program("c1", status="closed"), program("c2", status="upcoming"), program("c3", status="full"),
                    program("c4", status="invite_only"), program("c5", status="open"), program("c6", status="open")]
        self.assertEqual([p["id"] for p in helpers.featured(programs)], ["c5", "c6", "c4"])
        self.assertEqual([p["id"] for p in helpers.featured(programs, limit=4)], ["c5", "c6", "c4", "c2"])
        self.assertEqual(helpers.featured(None), [])

    def test_the_card_carries_the_invitation_state(self):
        self.env(lang="ar")
        html = self.lookup.get_template("/fx_learner/ui.html").get_def("card").render(
            program(COURSE_A, status="invite_only"))
        self.assertIn('data-status="invite_only"', html)
        self.assertIn('<span class="fxl-state invite">بدعوة فقط</span>', html)
        self.assertNotIn("is-muted", html)


class ProgramPageTest(ThemeCase):
    """The program details page: invitation notice, enrolled state, the register button, wording."""

    def about(self, plugin_program=None, lang="ar", user=ANONYMOUS, **context):
        plugin = None
        if plugin_program is not None:
            plugin = types.SimpleNamespace(get_learner_theme_program=lambda request, course_id: dict(plugin_program))
        self.env(lang=lang, plugin=plugin)
        course = types.SimpleNamespace(id=COURSE_A, display_name_with_default="برنامج", invitation_only=False)
        values = dict(
            course=course, user=user, registered=False, active_reg_button=True, is_shib_course=False,
            can_enroll=True, invitation_only=False, is_course_full=False, show_courseware_link=False,
            course_target="/", staff_access=False, studio_url=None, is_cosmetic_price_enabled=False,
            course_price=None, ecommerce_checkout=False, ecommerce_checkout_link="", single_paid_mode=None,
            sidebar_html_enabled=False, allow_anonymous=False, course_image_urls={}, pre_requisite_courses=[],
            request=request("/courses/%s/about" % COURSE_A, sections={}),
        )
        values.update(context)
        return self.render("/courseware/course_about.html", **values)

    def test_invitation_only_shows_a_notice_not_a_disabled_button(self):
        for lang, notice, badge in (("ar", "التسجيل في هذا البرنامج بدعوة فقط", "بدعوة فقط"),
                                    ("en", "Enrollment in this program is by invitation only", "By invitation")):
            with self.subTest(lang=lang):
                html = self.about(program(COURSE_A, status="invite_only"), lang, invitation_only=True, can_enroll=False,
                                  active_reg_button=False)
                self.assertEqual(html.count('<p class="fxl-note" role="note">%s</p>' % notice), 1)
                self.assertNotIn("is-disabled", html)
                self.assertNotIn("aria-disabled", html)
                self.assertNotIn("course", re.sub(r"<script.*?</script>", "", html, flags=re.S).lower()
                                 .replace("/courses", "").replace("course_info", ""))
                # the details panel carries the state; the page head does not repeat it above the notice
                self.assertEqual(html.count('<span class="fxl-state invite">%s</span>' % badge), 1)

    def test_an_older_plugin_reporting_open_or_upcoming_still_shows_the_invitation_state(self):
        for status in ("open", "upcoming"):
            with self.subTest(status=status):
                html = self.about(program(COURSE_A, status=status, start_date="2030-01-01T00:00:00+00:00"),
                                  invitation_only=True, can_enroll=False)
                self.assertIn('<span class="fxl-state invite">بدعوة فقط</span>', html)
                self.assertEqual(html.count('<p class="fxl-note" role="note">'), 1)
                self.assertNotIn("التسجيل مفتوح", html)
                self.assertNotIn("fxl-state soon", html)
        # closed and full stay as the plugin reports them
        for status in ("closed", "full"):
            with self.subTest(status=status):
                html = self.about(program(COURSE_A, status=status), invitation_only=True, can_enroll=False)
                self.assertNotIn("fxl-state invite", html)

    def test_an_invited_learner_keeps_the_register_button_and_sees_the_state(self):
        html = self.about(program(COURSE_A, status="invite_only"), user=LEARNER, invitation_only=True, can_enroll=True)
        self.assertNotIn("fxl-note", html)
        self.assertEqual(html.count('<span class="fxl-state invite">بدعوة فقط</span>'), 2)
        self.assertEqual(html.count("سجّل الآن"), 2)

    def test_an_enrolled_learner_sees_enrolled_not_the_public_state(self):
        for context in ({"registered": True}, {"registered": False}):
            with self.subTest(context=context):
                item = program(COURSE_A, status="open", enrolled=not context["registered"])
                html = self.about(item, user=LEARNER, show_courseware_link=True, **context)
                self.assertIn('<span class="fxl-state ok">مسجّل</span>', html)
                self.assertNotIn("التسجيل مفتوح", html)
        # a visitor never gets the enrolled state, whatever the program dict says
        html = self.about(program(COURSE_A, status="open", enrolled=True))
        self.assertIn("التسجيل مفتوح", html)
        self.assertNotIn("مسجّل", html)

    def test_plain_enrolment_is_a_button_and_a_checkout_address_is_a_link(self):
        for context in ({"ecommerce_checkout": False}, {"ecommerce_checkout": True, "ecommerce_checkout_link": ""}):
            with self.subTest(context=context):
                tags = Tags(self.about(program(COURSE_A), **context))
                self.assertEqual(len(tags.find("button", **{"class": "register", "type": "button"})), 2)
                self.assertEqual(tags.find("a", **{"class": "register"}), [])
                self.assertEqual([tag for tag in tags.find("a") if tag.get("href") in ("", "#")], [])
        tags = Tags(self.about(program(COURSE_A), ecommerce_checkout=True, ecommerce_checkout_link="/basket/add?sku=1",
                               single_paid_mode=object()))
        self.assertEqual([tag["href"] for tag in tags.find("a", **{"class": "add-to-cart"})], ["/basket/add?sku=1"] * 2)
        self.assertEqual(tags.find("button", **{"class": "fxl-btn-primary"}), [])

    def test_free_is_spelled_one_way(self):
        html = self.about(program(COURSE_A), is_cosmetic_price_enabled=True, course_price="Free")
        self.assertIn("<b>مجانًا</b>", html)
        html = self.about(program(COURSE_A), is_cosmetic_price_enabled=True, course_price="SAR 100")
        self.assertIn("<b>SAR 100</b>", html)

    def test_enrolled_without_courseware_access_says_enrolled_in_the_page_language(self):
        html = self.about(program(COURSE_A), user=LEARNER, registered=True, show_courseware_link=False,
                          settings=None)
        self.assertNotIn("Already Enrolled", html)
        self.assertIn("مسجّل", html)


class CatalogPageTest(ThemeCase):
    """F2 / F3 / D15 / D16 / L7: the catalogue's filter bar, chips and result line."""

    def catalog(self, programs, lang="ar"):
        self.env(lang=lang, plugin=types.SimpleNamespace(get_learner_theme_catalog=lambda request: programs))
        return self.render("/courseware/courses.html", courses=[])

    def test_only_filters_with_two_options_are_listed_and_none_is_disabled(self):
        html = self.catalog([
            program(COURSE_A, effort_hours=2, has_certificate=True, status="open"),
            program(COURSE_B, effort_hours=None, has_certificate=True, status="invite_only"),
        ])
        self.assertEqual(re.findall(r'data-fxl-facet="(\w+)"', html), ["dur", "status"])
        self.assertNotIn("disabled", html.split("<script>")[0])
        self.assertIn("غير محددة", html)
        self.assertIn('data-status="invite_only"', html)

    def test_no_all_checkbox_and_chips_next_to_the_count(self):
        html = self.catalog([program(COURSE_A, status="open"), program(COURSE_B, status="closed")])
        self.assertNotIn("data-fxl-all", html)
        self.assertNotIn(">الكل<", html)  # no category tabs here either
        self.assertEqual(len(Tags(html).find("input", type="checkbox")), 2)
        self.assertRegex(html, r'<div class="fxl-resbar">\s*<div class="cnt"[^>]*data-fxl-count>برنامجان</div>\s*'
                               r'<div class="fxl-afilters" data-fxl-chips data-remove-label="إزالة فلتر"></div>')

    def test_the_filter_bar_is_left_out_when_nothing_can_be_filtered(self):
        html = self.catalog([program(COURSE_A), program(COURSE_B)])
        markup = html.split("<script>")[0]
        self.assertNotIn("fxl-fbar", markup)
        self.assertNotIn("data-fxl-clear", markup)
        self.assertIn('id="fxl-q"', html)
        self.assertIn("data-fxl-count", html)

    def test_clear_filters_in_the_empty_message_follows_the_filters_only(self):
        html = self.catalog([program(COURSE_A)])
        self.assertIn("emptyClear.hidden = !active;", html)
        self.assertNotIn("state.q;", html)
        self.assertNotIn("withSearch", html)

    def test_an_empty_catalogue_keeps_the_count_for_screen_readers_only(self):
        html = self.catalog([])
        self.assertIn('<div class="cnt fxl-sr" aria-live="polite" data-fxl-count>لا توجد برامج</div>', html)
        self.assertIn("count.classList.toggle('fxl-sr', shown === 0)", self.catalog([program(COURSE_A)]))


def hero(**fields):
    return dict({"type": "hero_section_v1", "visible": True}, **fields)


class HomeHeroTest(ThemeCase):
    """D23: one slide is a plain banner; two or more are a carousel."""

    def home(self, slides):
        self.env({"pages_home": {"sections": slides}},
                 plugin=types.SimpleNamespace(get_learner_theme_catalog=lambda request: []))
        return self.render("/index.html", courses=[], show_homepage_promo_video=False)

    def test_one_slide_has_no_carousel_semantics(self):
        html = self.home([hero(title={"ar": "إعلان"})])
        markup = html.split("<script>")[0]
        for text in ("carousel", 'aria-roledescription', 'role="group"', "1 من 1", "data-fxl-hero", "hc-btn", "inert"):
            self.assertNotIn(text, markup)
        self.assertIn('<section class="fxl-hero is-single" aria-label="إعلان الجهة">', html)
        self.assertIn('<h1 class="h1">إعلان</h1>', html)
        self.assertEqual(html.count('class="fxl-slide is-on"'), 1)

    def test_two_slides_are_a_carousel(self):
        html = self.home([hero(title={"ar": "أول"}), hero(title={"ar": "ثان"})])
        self.assertIn('<section class="fxl-hero" aria-roledescription="carousel"', html)
        self.assertIn('aria-label="1 من 2"', html)
        self.assertIn('aria-label="2 من 2" aria-hidden="true" inert', html)
        self.assertIn("data-fxl-hero-next", html)


NAV = [
    {"page": "home", "link_title": {"ar": "الرئيسية"}},
    {"page": "courses", "link_title": {"ar": "البرامج التدريبية", "en": "Catalogue"}},
    {"page": "external_link", "custom_url": "https://guide.example/x", "new_tab": True,
     "link_title": {"ar": "دليل المتدرّب"}},
    {"page": "external_link", "custom_url": "https://other.example/", "link_title": {"ar": "رابط خاص"}},
]


class LinkTitleTest(ThemeCase):
    """E1 / E2: English for the known pages when the tenant wrote Arabic only."""

    def test_english_uses_the_tenant_text_then_the_known_pages_then_the_tenant_arabic(self):
        helpers = self.env(lang="en")
        self.assertEqual([helpers.link_title(link) for link in NAV],
                         ["Home", "Catalogue", "Trainee guide", "رابط خاص"])

    def test_arabic_is_the_tenant_text(self):
        helpers = self.env(lang="ar")
        self.assertEqual([helpers.link_title(link) for link in NAV],
                         ["الرئيسية", "البرامج التدريبية", "دليل المتدرّب", "رابط خاص"])
        self.assertEqual(helpers.link_title({"page": "faq", "link_title": {"en": "Questions"}}), "Questions")

    def test_every_known_page_has_english(self):
        helpers = self.env(lang="en")
        pages = {"home": "Home", "courses": "Training programs", "about-us": "About the platform",
                 "contact-us": "Contact us", "faq": "FAQ", "terms": "Terms and conditions", "privacy": "Privacy policy"}
        for page, expected in pages.items():
            with self.subTest(page=page):
                self.assertEqual(helpers.link_title({"page": page, "link_title": {"ar": "أي نص", "en": " "}}), expected)
        titles = {"سياسة الخصوصية": "Privacy policy", "الشروط والأحكام": "Terms and conditions",
                  "  الأسئلة   الشائعة ": "FAQ", "دليل المتدرب": "Trainee guide", "تواصل معنا": "Contact us",
                  "عن المنصة": "About the platform"}
        for title, expected in titles.items():
            with self.subTest(title=title):
                link = {"page": "external_link", "custom_url": "https://x.example", "link_title": {"ar": title}}
                self.assertEqual(helpers.link_title(link), expected)

    def test_odd_values_never_raise(self):
        helpers = self.env(lang="en")
        for link in (None, {}, {"link_title": None}, {"link_title": 5}, {"link_title": {"ar": 5}}, "x"):
            with self.subTest(link=link):
                self.assertEqual(helpers.link_title(link), "")
        self.assertEqual(helpers.link_title({"link_title": " Plain "}), "Plain")


class SiteNameTest(ThemeCase):
    """E4 / L8 / U1: the tenant's site name in the page language, for the tab title and the copyright line."""

    def test_site_name_per_language(self):
        config = {"platform_settings": {"site_name": {"ar": "الموارد المشتركة", "en": "Shared Resources"}}}
        self.assertEqual(self.env(config, "ar").site_name("Platform"), "الموارد المشتركة")
        self.assertEqual(self.env(config, "en").site_name("Platform"), "Shared Resources")

    def test_a_language_without_a_name_gets_the_platform_name(self):
        config = {"platform_settings": {"site_name": {"ar": "الموارد المشتركة", "en": ""}}}
        self.assertEqual(self.env(config, "en").site_name("الموارد المشتركة"), "الموارد المشتركة")
        self.assertEqual(self.env(config, "en").site_name(""), "الموارد المشتركة")
        for odd in (None, "x", {"site_name": None}, {"site_name": "x"}, {}):
            with self.subTest(config=odd):
                self.assertEqual(self.env({"platform_settings": odd}, "en").site_name("Platform"), "Platform")

    def test_copyright_is_the_tenant_text_or_the_learner_pages_fallback(self):
        from datetime import date

        year = date.today().year
        config = {"entity_identity": {"short_name": {"ar": "الموارد", "en": "Resources"}}}
        self.assertEqual(self.env(config, "ar").copyright_text({}, "Platform"), "جميع الحقوق محفوظة © %d الموارد" % year)
        self.assertEqual(self.env(config, "en").copyright_text(None, "Platform"), "All rights reserved © %d Resources" % year)
        self.assertEqual(self.env({}, "en").copyright_text({"copyrights_text": {"en": " "}}, "Platform"),
                         "All rights reserved © %d Platform" % year)
        own = {"copyrights_text": {"ar": "حقوقنا", "en": "Ours"}}
        self.assertEqual(self.env(config, "en").copyright_text(own, "Platform"), "Ours")


class ChromeTest(ThemeCase):
    """U1 / A2 / D1 / D4 / D19: the header and footer every LMS page of the tenant prints."""

    CONFIG = {
        "header": {"sections": NAV},
        "footer": {
            "sections": [
                {"page": "privacy", "link_title": {"ar": "سياسة الخصوصية"}},
                {"page": "external_link", "custom_url": "https://support.example/faq", "new_tab": True,
                 "link_title": {"ar": "الأسئلة الشائعة"}},
                {"page": "external_link", "custom_url": "https://tenant.example/p/x", "link_title": {"ar": "داخلي"}},
            ],
            "social_media_links": [{"provider": "x", "value": "https://x.com/a"},
                                   {"provider": "unknown", "value": "https://u.example"}],
        },
        "platform_settings_language": {"languages": ["ar", "en"]},
    }

    def header(self, lang="ar", user=ANONYMOUS, req=None, plugin=None):
        self.env(self.CONFIG, lang, plugin)
        return self.render("/header/header.html", online_help_token=None, user=user, request=req or request("/courses"),
                           settings=types.SimpleNamespace(FEATURES={}), combined_login_and_register=False,
                           LANGUAGE_CODE=lang)

    def footer(self, lang="ar"):
        self.env(self.CONFIG, lang)
        return self.render("/footer.html", LANGUAGE_CODE=lang)

    def test_one_skip_link_with_the_shared_wording(self):
        self.assertEqual(self.header("ar").count('<a class="fxl-skip" href="#main">الانتقال إلى المحتوى الرئيسي</a>'), 1)
        self.assertEqual(self.header("en").count('<a class="fxl-skip" href="#main">Skip to main content</a>'), 1)

    def test_english_header_uses_english_for_known_pages(self):
        html = self.header("en")
        for text in (">Home</a>", ">Catalogue</a>", ">Trainee guide</a>", ">رابط خاص</a>"):
            self.assertIn(text, html)
        self.assertNotIn(">الرئيسية</a>", html)

    def test_the_catalogue_item_is_current_on_its_pages_but_nothing_is_on_a_missing_page(self):
        self.assertEqual(self.header(req=request("/courses/%s/about" % COURSE_A)).count('aria-current="page"'), 1)
        missing = request("/courses/nothing-here", view_name="404")
        self.assertEqual(self.header(req=missing).count('aria-current="page"'), 0)

    def test_account_button_is_named_by_the_first_name_and_described_as_the_account_menu(self):
        resume = {"resume_url": "/learning/x", "title": "برنامج", "progress_percent": 41.6}
        plugin = types.SimpleNamespace(get_learner_theme_menu=lambda request: {
            "full_name": "Ali Example", "first_name": "Ali", "masked_email": "al***@example.com",
            "programs_count": 1, "certificates_count": 0, "resume": resume,
        })
        for lang, description, progress in (("ar", "قائمة الحساب", "التقدّم 42%"), ("en", "Account menu", "Progress 42%")):
            with self.subTest(lang=lang):
                html = self.header(lang, LEARNER, plugin=plugin)
                button = Tags(html).find("button", **{"class": "fxl-acct-btn"})[0]
                self.assertNotIn("aria-label", button)
                self.assertEqual(button["aria-describedby"], "fxl-acct-desc")
                self.assertIn('<span class="fxl-sr" id="fxl-acct-desc">%s</span>' % description, html)
                self.assertIn('<span class="nm">Ali</span>', html)
                bar = Tags(html).find("span", role="progressbar")[0]
                self.assertEqual((bar["aria-label"], bar["aria-valuenow"]), (progress, "42"))

    def test_footer_always_has_the_copyright_line(self):
        from datetime import date

        html = self.footer("ar")
        self.assertIn("<small>جميع الحقوق محفوظة © %d منصة</small>" % date.today().year, html)
        self.assertIn('aria-label="تذييل الصفحة"', html)

    def test_footer_links_that_leave_the_page_carry_the_mark_and_the_hint(self):
        html = self.footer("ar")
        items = re.findall(r"<li>(.*?)</li>", html, flags=re.S)
        self.assertEqual(len(items), 3)
        self.assertNotIn("fxl-ext", items[0])  # a page of this site
        self.assertIn('target="_blank"', items[1])
        self.assertIn('class="fxl-ext" aria-hidden="true"', items[1])
        self.assertIn('<span class="fxl-sr"> (يفتح في نافذة جديدة)</span>', items[1])
        self.assertNotIn("fxl-ext", items[2])  # an absolute address of this very host, same tab

    def test_english_footer_uses_english_for_known_pages(self):
        html = self.footer("en")
        self.assertIn(">Privacy policy</a>", html)
        self.assertIn(">FAQ<span", html)
        self.assertIn("(opens in a new tab)", html)

    def test_social_links_have_readable_names(self):
        html = self.footer("en")
        self.assertIn('aria-label="X (opens in a new tab)"', html)
        self.assertEqual(html.count("https://u.example"), 0)  # no icon for it: not printed


class NotFoundPageTest(ThemeCase):
    """D19 / L5 / L6: the 404 page in the theme's frame, one sentence, two ways on."""

    def test_arabic(self):
        self.env(lang="ar")
        html = self.render("/static_templates/404.html")
        self.assertIn("<h1>الصفحة غير موجودة</h1>", html)
        self.assertIn("<p>تعذّر العثور على الصفحة المطلوبة.</p>", html)
        self.assertIn('<a class="fxl-btn-primary" href="/">الرئيسية</a>', html)
        self.assertIn('<a class="fxl-btn-ghost" href="/courses">البرامج التدريبية</a>', html)
        self.assertNotIn("homepage", html)
        self.assertIn('id="main"', html)

    def test_english_and_the_platform_context_values(self):
        self.env(lang="en")
        html = self.render("/static_templates/404.html")
        self.assertIn("<h1>Page not found</h1>", html)
        html = self.render("/static_templates/404.html", page_header="Gone <b>", page_content="It moved.")
        self.assertIn("<h1>Gone &lt;b&gt;</h1>", html)
        self.assertIn("<p>It moved.</p>", html)


CONTACT_PARAGRAPH = (
    '<div data-entity-contact="1"><p data-field="email">help@tenant.example</p><p data-field="phone">+966 11 000 0000</p>'
    '<p data-field="address">الرياض</p><p data-field="hours">الأحد - الخميس</p></div>'
)


class ContactPageTest(ThemeCase):
    """D21 / D22: subtitle, copy buttons for email and phone only, the entity site card and the FAQ reminder."""

    def contact(self, lang="ar", identity=None):
        config = {
            "entity_identity": identity or {},
            "pages_contact_us": {"sections": [{
                "type": "paragraph_section_v1", "visible": True, "div_id": "entity_contact_details",
                "paragraph": {"ar": CONTACT_PARAGRAPH},
            }]},
        }
        self.env(config, lang)
        return self.render("/static_templates/contact.html")

    def test_cards_come_from_the_form_paragraph_and_only_email_and_phone_can_be_copied(self):
        html = self.contact()
        self.assertEqual(html.count('class="fxl-ctcard"'), 4)
        self.assertEqual(re.findall(r'data-fxl-copy="([^"]*)"', html), ["help@tenant.example", "+966 11 000 0000"])
        self.assertIn('<a href="mailto:help@tenant.example" dir="ltr">help@tenant.example</a>', html)
        self.assertIn('<a href="tel:+966110000000" dir="ltr">+966 11 000 0000</a>', html)
        self.assertIn("<b>الرياض</b>", html)
        self.assertNotIn("fxContactInfo", html)  # indigo's card markup is not used on fx-learner

    def test_subtitle_and_faq_reminder(self):
        html = self.contact(identity={"short_name": {"ar": "الموارد"}})
        self.assertIn("<p>فريق الدعم في الموارد يساعدك في التسجيل والتعلّم والشهادات.</p>", html)
        self.assertIn("<b>قبل التواصل</b>", html)
        self.assertIn('<a class="fxl-btn-ghost" href="/faq">الأسئلة الشائعة</a>', html)
        self.assertNotIn("fxl-ctcard wide", html)

    def test_entity_site_card_only_with_a_site_address_and_help_follows_the_tenant_help_link(self):
        identity = {"short_name": {"ar": "الموارد"}, "site_label": {"ar": "موقع الجهة"}, "site_url": "www.tenant.example",
                    "help_link": {"page": "external_link", "custom_url": "https://support.example/faq"}}
        html = self.contact(identity=identity)
        self.assertIn('<div class="fxl-ctcard wide">', html)
        self.assertIn('href="https://www.tenant.example" target="_blank" rel="noopener"', html)
        self.assertIn('<a class="fxl-btn-ghost" href="https://support.example/faq">', html)

    def test_values_are_escaped(self):
        self.env(lang="en")
        html = self.render("/fx_templates/fx_page/_section_contact_info_v1.html",
                           page_contents={"email": 'a"><script>x</script>', "phone": "<b>1</b>", "div_id": 'x" onload="y'})
        self.assertNotIn("<script>x", html)
        self.assertNotIn("<b>1</b>", html)
        self.assertNotIn('onload="y', html)
        self.assertNotIn("mailto:", html)


class BrandHoverTest(ThemeCase):
    """D5: the hover shade is a plain hex, the design's own for the design green."""

    def test_darken(self):
        helpers = self.env()
        self.assertEqual(helpers.darken("#1B8354"), "#166b45")  # what color-mix(in srgb, ... 82%, #000) gives
        self.assertEqual(helpers.darken("#fff"), "#d1d1d1")
        self.assertEqual(helpers.darken("#000000"), "#000000")
        for odd in (None, "", "red", "#12", 5):
            self.assertEqual(helpers.darken(odd), "")

    def test_head_extra_prints_the_hover_shade(self):
        self.env({"visual_identity": {}})
        html = self.render("/head-extra.html")
        self.assertIn("--brand: #1B8354;", html)
        self.assertIn("--brand-hover: #166A45;", html)
        own = {"colors": [{"color_type": "primary_color", "hex": "#AA0011"}]}
        self.env({"visual_identity": own})
        self.assertIn("--brand-hover: #8b000e;", self.render("/head-extra.html"))


class ExternalLinkTest(ThemeCase):
    def test_is_external(self):
        helpers = self.env()
        for url, expected in (("https://other.example/x", True), ("http://TENANT.example:80/x", False),
                              ("https://tenant.example/", False), ("/faq", False), ("#x", False),
                              ("mailto:a@b.example", False), ("", False), (None, False), ("https://[bad", False)):
            with self.subTest(url=url):
                self.assertEqual(helpers.is_external(url, "tenant.example"), expected)


class MainTemplateTest(ThemeCase):
    """A1 / A2 / L8 / E4: the theme's main.html is the platform's file plus three marked changes."""

    THEME_MAIN = FXL / "main.html"
    # (theme text, platform text): undoing every pair must give back the platform file, byte for byte.
    CHANGES = (
        (re.compile(r"(## coding=utf-8\n)(## .*\n){5}"), r"\1"),
        ("<%namespace name='fxl' file='/fx_learner/helpers.html'/>\n", ""),
        ("## fx-learner: dir on <html>\n", ""),
        (' lang="${LANGUAGE_CODE}" dir="${static.dir_rtl()}">', ' lang="${LANGUAGE_CODE}">'),
        (re.compile(r"      ## fx-learner: the page's own title.*?</title>\n", re.S),
         "      <title>\n       ${static.get_page_title_breadcrumbs(self.pagetitle())}\n      </title>\n"),
        ("    ## fx-learner: one skip link per page (the header's)\n    % if disable_header:\n", ""),
        ('${_("Skip to main content")}</a>\n    % endif\n', '${_("Skip to main content")}</a>\n'),
    )

    def as_platform(self):
        text = self.THEME_MAIN.read_text(encoding="utf-8")
        for theme_text, platform_text in self.CHANGES:
            if isinstance(theme_text, str):
                self.assertIn(theme_text, text)
                text = text.replace(theme_text, platform_text)
            else:
                self.assertEqual(len(theme_text.findall(text)), 1, theme_text.pattern)
                text = theme_text.sub(platform_text, text)
        return text

    def test_html_carries_lang_and_dir(self):
        text = self.THEME_MAIN.read_text(encoding="utf-8")
        self.assertEqual(text.count('<html lang="${LANGUAGE_CODE}" dir="${static.dir_rtl()}">'), 1)
        self.assertNotIn('lang="${LANGUAGE_CODE}">', text)

    def test_the_platform_skip_link_is_printed_only_without_the_header(self):
        text = self.THEME_MAIN.read_text(encoding="utf-8")
        self.assertRegex(text, r'% if disable_header:\n\s*<a class="nav-skip[^\n]*\n\s*% endif\n\s*\n\s*% if not disable_header:')

    @unittest.skipUnless(PLATFORM_MAIN.exists(), "needs the platform's main.html (run in the openedx image)")
    def test_nothing_else_differs_from_the_platform_file(self):
        self.assertEqual(self.as_platform(), PLATFORM_MAIN.read_text(encoding="utf-8"))

    def test_the_marked_changes_are_the_only_fx_learner_lines(self):
        self.assertNotIn("fx-learner", self.as_platform())
        self.assertNotIn("fxl", self.as_platform())

    def title(self, child, lang="ar", config=None, platform="منصة"):
        """The <title> the theme's title block gives a page: the block is taken from the real file."""
        self.env(config or {}, lang)
        block = re.search(r'<%block name="title">.*?</%block>', self.THEME_MAIN.read_text(encoding="utf-8"), re.S)
        self.lookup.put_string("/title_parent.html", (
            '<%page expression_filter="h"/>'
            "<%namespace name='static' file='static_content.html'/>"
            "<%namespace name='fxl' file='/fx_learner/helpers.html'/>"
            '<%def name="pagetitle()" />' + block.group(0)
        ))
        self.lookup.put_string("/title_child.html", '<%inherit file="/title_parent.html"/>' + child)
        html = self.lookup.get_template("/title_child.html").render(PLATFORM=platform)
        return re.search(r"<title>(.*?)</title>", html, re.S).group(1)

    def test_title_is_page_then_site_name(self):
        config = {"platform_settings": {"site_name": {"ar": "الموارد المشتركة", "en": "Shared Resources"}}}
        child = '<%block name="pagetitle">البرامج التدريبية</%block>'
        self.assertEqual(self.title(child, "ar", config), "البرامج التدريبية | الموارد المشتركة")
        self.assertEqual(self.title('<%block name="pagetitle">Training programs</%block>', "en", config),
                         "Training programs | Shared Resources")

    def test_a_page_without_a_title_gets_the_site_name_alone(self):
        config = {"platform_settings": {"site_name": {"ar": "الموارد المشتركة"}}}
        self.assertEqual(self.title("", "ar", config), "الموارد المشتركة")
        self.assertEqual(self.title('<%def name="pagetitle()">\n   \n</%def>', "ar", config), "الموارد المشتركة")

    def test_a_def_title_is_trimmed_and_an_escaped_title_is_not_escaped_twice(self):
        self.assertEqual(self.title('<%def name="pagetitle()">\n    تواصل معنا\n</%def>'), "تواصل معنا | منصة")
        child = '<%page expression_filter="h"/><%block name="pagetitle">${"A & B"}</%block>'
        self.assertEqual(self.title(child, platform="P & Q"), "A &amp; B | P &amp; Q")

    def test_the_generic_platform_title_helper_is_not_used(self):
        self.assertNotIn("get_page_title_breadcrumbs", self.THEME_MAIN.read_text(encoding="utf-8"))


class TemplatesCompileTest(unittest.TestCase):
    """Every fx-learner template compiles to valid Python (no platform import is executed)."""

    def test_compile(self):
        templates = sorted(FXL.rglob("*.html"))
        self.assertGreaterEqual(len(templates), 20)
        for path in templates:
            with self.subTest(template=str(path.relative_to(FXL))):
                uri = "/" + str(path.relative_to(FXL))
                node = lexer.Lexer(path.read_text(encoding="utf-8"), uri).parse()
                source = codegen.compile(node, uri, None, default_filters=["str"], buffer_filters=[], imports=None,
                                         future_imports=None, source_encoding="utf-8", generate_magic_comment=False,
                                         strict_undefined=False, enable_loop=True, reserved_names=frozenset())
                compile(source, uri, "exec")


class SassRulesTest(unittest.TestCase):
    """The audit's style rules, read from the Sass source (the compiled CSS is checked by the Sass build)."""

    def sass(self, name):
        return (SASS / name).read_text(encoding="utf-8")

    def rule(self, name, selector):
        found = re.search(r"^%s \{(.*?)^\}" % re.escape(selector), self.sass(name), re.S | re.M)
        self.assertIsNotNone(found, selector)
        return found.group(1)

    def test_state_badges_have_no_dot_and_no_border(self):
        state = self.rule("_base.scss", ".fxl-state")
        self.assertNotIn("::before", state)
        self.assertNotIn("border-color", state)
        self.assertIn("border: 0;", state)
        self.assertIn("&.soon, &.invite { background: var(--info-bg); color: var(--info-fg); }", state)
        self.assertIn("border: 0;", self.rule("_base.scss", ".fxl-badge"))

    def test_links_do_not_animate_their_outline(self):
        base = self.sass("_base.scss")
        found = re.search(r"\.fxl-main, \.fxl-header, \.fxl-footer \{\s*a, a:visited, p a, p a:visited \{\s*transition: ([^;]*);", base)
        self.assertIsNotNone(found)
        self.assertNotIn("all", found.group(1))
        self.assertNotIn("outline", found.group(1))

    def test_the_skip_link_has_the_shared_focus_ring_and_readable_text(self):
        base = self.sass("_base.scss")
        self.assertIn("a.fxl-skip, a.fxl-skip:visited { transition: none; }", base)
        focus = self.rule("_base.scss", ".fxl-skip")
        for text in ("outline: 2px solid var(--text);", "outline-offset: 2px;", "color: var(--on-brand) !important;"):
            self.assertIn(text, focus)
        shared = re.search(r"^\.fxl-main, \.fxl-header, \.fxl-footer \{\s*:focus-visible \{([^}]*)\}", base, re.M)
        self.assertIn("outline: 2px solid var(--text); outline-offset: 2px;", shared.group(1))

    def test_the_title_band_leaves_the_notice_its_own_text_style(self):
        note = self.rule("_base.scss", ".fxl-note")
        for text in ("color: var(--info-fg);", "font-size: 14px;", "line-height: 1.7;", "background: var(--info-bg);"):
            self.assertIn(text, note)
        head = self.rule("_base.scss", ".fxl-phead")
        self.assertIn("p:where(:not(.fxl-note)) {", head)
        self.assertIsNone(re.search(r"^\s*p \{", head, re.M))

    def test_the_search_box_has_one_focus_ring(self):
        self.assertIn(".fxl-main .fxl-searchbox input:focus-visible { outline: 0; border-radius: 0; }",
                      self.sass("_base.scss"))

    def test_hover_shades(self):
        self.assertIn("--brand-hover: var(--p700);", self.sass("_tokens.scss"))
        self.assertIn("--p700: #166a45;", self.sass("_tokens.scss"))
        self.assertNotIn("color-mix(in srgb, var(--brand) 82%", self.sass("_tokens.scss"))
        self.assertIn("color: var(--brand-hover) !important;", self.rule("_base.scss", ".fxl-lnk"))
        self.assertIn("&:hover:not(:disabled) { background: var(--sunk); border-color: var(--line); color: var(--text); }",
                      self.rule("_catalog.scss", ".fxl-fbtn"))

    def test_footer_line_height_and_touch_targets(self):
        self.assertIn("line-height: 1.6;", self.rule("_footer.scss", ".fxl-footer"))
        links = self.rule("_footer.scss", ".fxl-flinks")
        self.assertIn("min-height: 24px;", links)
        self.assertIn("grid-template-columns: repeat(2, minmax(0, 1fr));", links)
        self.assertIn("a { min-height: 32px; }", links)

    def test_short_pages_keep_the_footer_at_the_bottom(self):
        frame = self.rule("_base.scss", ".window-wrap:has(.fxl-main)")
        for text in ("display: flex;", "flex-direction: column;", "min-height: 100dvh;", "> #content { flex: 1 0 auto; }"):
            self.assertIn(text, frame)


if __name__ == "__main__":
    unittest.main()
