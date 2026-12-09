"""Tests for the fx-learner theme helpers (tutorindigo/templates/fx-learner/.../fx_learner/helpers.html).

The helpers are plain module-level Python inside a Mako template, so they are tested through the compiled
template module. Mako plus minimal stubs for the platform imports; no Open edX needed.
Run:  python -m unittest discover -s tests -v      (needs `pip install mako`)
"""

import re
import sys
import types
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

from mako.lookup import TemplateLookup
from mako.template import Template

HERE = Path(__file__).parent
HELPERS = (
    HERE.parent / "tutorindigo" / "templates" / "fx-learner" / "lms" / "templates" / "fx_learner" / "helpers.html"
)

COURSE_A = "course-v1:org+A+run"
COURSE_B = "course-v1:org+B+run"


def program(course_id, category_ids=(), **extra):
    data = {"id": course_id, "title": "Program " + course_id[-5], "about_url": "/courses/%s/about" % course_id,
            "category_ids": list(category_ids), "status": "open", "price": None}
    data.update(extra)
    return data


def home_config(tab_items):
    return {"pages_home": {"sections": [{
        "type": "featured_courses_v1", "visible": True, "tabs": {"enabled": True, "items": tab_items},
    }]}}


TABS = [{"id": "tab-1", "enabled": True, "name": {"ar": "القيادة", "en": "Leadership"}, "course_ids": [COURSE_A]}]


class Course:
    def __init__(self, course_id):
        self.id = course_id
        self.display_name_with_default = "Course"
        self.course_image_url = None
        self.effort = None
        self.enrollment_start = None
        self.start = None

    def is_enrollment_open(self):
        return True


class HelpersTestCase(unittest.TestCase):
    """Loads helpers.html with stubbed platform modules; `plugin` is the learner_theme helper module (or None)."""

    def load(self, plugin=None, config=None, lang="en"):
        def mod(name, **attrs):
            module = types.ModuleType(name)
            module.__dict__.update(attrs)
            return module

        self.config = config or {}
        self.lang = {"code": lang}
        helpers_pkg = mod("futurex_openedx_extensions.helpers")
        stubs = {
            "django": mod("django"),
            "django.conf": mod("django.conf", settings=types.SimpleNamespace()),
            "django.urls": mod("django.urls", reverse=lambda name, args=None: "/%s/%s" % (name, (args or [""])[0])),
            "django.utils": mod("django.utils", timezone=types.SimpleNamespace(now=lambda: None)),
            "django.utils.translation": mod("django.utils.translation", get_language=lambda: self.lang["code"]),
            "futurex_openedx_extensions": mod("futurex_openedx_extensions"),
            "futurex_openedx_extensions.helpers": helpers_pkg,
            "futurex_openedx_extensions.helpers.tenants": mod(
                "futurex_openedx_extensions.helpers.tenants",
                get_config_current_request=lambda keys: {"values": {key: self.config.get(key) for key in keys}},
            ),
        }
        if plugin is not None:
            helpers_pkg.learner_theme = plugin
            stubs["futurex_openedx_extensions.helpers.learner_theme"] = plugin
        patcher = mock.patch.dict(sys.modules, stubs)
        patcher.start()
        self.addCleanup(patcher.stop)
        return Template(filename=str(HELPERS), input_encoding="utf-8").module


class CatalogCategoriesTest(HelpersTestCase):
    """Tabs/badges and the programs' category_ids must come from one id space (review finding 1)."""

    def test_new_plugin_categories_label_the_plugin_ids(self):
        plugin = types.SimpleNamespace(
            get_learner_theme_catalog=lambda request: [program(COURSE_A, ["leadership"]), program(COURSE_B, [7])],
            get_learner_theme_categories=lambda request: [
                {"id": "leadership", "name": {"ar": "القيادة", "en": "Leadership"}},
                {"id": 7, "name": {"ar": "التقنية", "en": "Technology"}},
                {"id": "leadership", "name": {"en": "Duplicate"}},
                {"id": "nameless", "name": {}},
                {"id": "all", "name": {"en": "Reserved id"}},
                "junk",
            ],
        )
        helpers = self.load(plugin, home_config(TABS), lang="ar")
        programs, categories = helpers.catalog_view(object())
        self.assertEqual(categories, [{"id": "leadership", "name": "القيادة"}, {"id": "7", "name": "التقنية"}])
        self.assertEqual([p["category_ids"] for p in programs], [["leadership"], ["7"]])

    def test_plugin_without_categories_helper_uses_home_tabs_for_both(self):
        plugin = types.SimpleNamespace(
            get_learner_theme_catalog=lambda request: [program(COURSE_A, ["leadership"]), program(COURSE_B, [])],
        )
        helpers = self.load(plugin, home_config(TABS))
        programs, categories = helpers.catalog_view(object())
        self.assertEqual(categories, [{"id": "tab-1", "name": "Leadership"}])
        self.assertEqual([p["category_ids"] for p in programs], [["tab-1"], []])

    def test_failing_categories_helper_uses_home_tabs_for_both(self):
        def boom(request):
            raise RuntimeError("boom")

        plugin = types.SimpleNamespace(
            get_learner_theme_catalog=lambda request: [program(COURSE_A, ["leadership"])],
            get_learner_theme_categories=boom,
        )
        helpers = self.load(plugin, home_config(TABS))
        with self.assertLogs(level="ERROR"):
            programs, categories = helpers.catalog_view(object())
        self.assertEqual(categories, [{"id": "tab-1", "name": "Leadership"}])
        self.assertEqual(programs[0]["category_ids"], ["tab-1"])

    def test_no_plugin_keeps_the_view_course_list_and_home_tabs(self):
        helpers = self.load(None, home_config(TABS))
        programs, categories = helpers.catalog_view(object(), [Course(COURSE_A), Course(COURSE_B)])
        self.assertEqual(categories, [{"id": "tab-1", "name": "Leadership"}])
        self.assertEqual([p["category_ids"] for p in programs], [["tab-1"], []])
        self.assertTrue(all(p["_fallback"] for p in programs))


class PriceTextTest(HelpersTestCase):
    """"Free" only when the backend looked at every paid mode; amounts carry their currency (finding 2)."""

    def test_new_backend(self):
        helpers = self.load()
        cases = [
            ({"price": None, "currency": None}, "Free"),
            ({"price": 0, "currency": "SAR"}, "Free"),
            ({"price": Decimal("0.00"), "currency": "SAR"}, "Free"),
            ({"price": Decimal("300.00"), "currency": "sar"}, "300 SAR"),
            ({"price": "150.5", "currency": "USD"}, "150.50 USD"),
            ({"price": 250, "currency": None}, "250"),
            ({"price": "abc", "currency": "SAR"}, ""),
            ({"price": -5, "currency": "SAR"}, ""),
        ]
        for data, expected in cases:
            with self.subTest(data=data):
                self.assertEqual(helpers.price_text(data), expected)

    def test_arabic(self):
        helpers = self.load(lang="ar")
        self.assertEqual(helpers.price_text({"price": Decimal("300.00"), "currency": "SAR"}), "300 ريال")
        self.assertEqual(helpers.price_text({"price": None, "currency": None}), "مجانًا")

    def test_older_backend_never_claims_free(self):
        helpers = self.load()
        self.assertEqual(helpers.price_text({"price": None}), "")
        self.assertEqual(helpers.price_text({"price": Decimal("250.00")}), "250")

    def test_view_fallback_never_claims_free(self):
        helpers = self.load()
        self.assertEqual(helpers.price_text({"price": None, "currency": None, "_fallback": True}), "")


class SafeUrlTest(HelpersTestCase):
    """Tenant-config URLs are printed in href only through safe_url (finding 4)."""

    def test_entity_site_url(self):
        for raw, expected in [
            ("https://example.sa", "https://example.sa"),
            ("/about", "/about"),
            ("javascript:alert(1)", ""),
            (" JavaScript:alert(1)", ""),
            ("data:text/html,x", ""),
            ("//evil.example", ""),
            ({"x": 1}, ""),
            (None, ""),
        ]:
            with self.subTest(raw=raw):
                helpers = self.load(config={"entity_identity": {"site_url": raw}})
                self.assertEqual(helpers.entity()["site_url"], expected)

    def test_safe_url_adds_https_to_a_link_saved_without_a_scheme(self):
        helpers = self.load()
        for raw, expected in [
            ("www.example.sa", "https://www.example.sa"),
            ("example.com/path?a=1", "https://example.com/path?a=1"),
            ("x.com/name", "https://x.com/name"),
            ("sub.domain.org:8443/x", "https://sub.domain.org:8443/x"),
            ("  www.example.sa  ", "https://www.example.sa"),
            ("/about", "/about"),
            ("#faq", "#faq"),
            ("http://example.sa/x", "http://example.sa/x"),
            ("HTTPS://example.sa", "HTTPS://example.sa"),
            ("mailto:user@example.com", "mailto:user@example.com"),
            ("tel:+966110000000", "tel:+966110000000"),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(helpers.safe_url(raw), expected)

    def test_safe_url_still_rejects_everything_that_is_not_a_plain_host(self):
        helpers = self.load()
        for raw in [
            "javascript:alert(1)",
            "JaVaScRiPt:x",
            "data:text/html,x",
            "//evil.com",
            "/\\evil.com",
            "vbscript:x",
            "www.exa mple.sa",
            "example.com/a b",
            "example.com\tx",
            "www.example.sa\njavascript:alert(1)",
            "java\nscript:alert(1)",
            "javascript:alert(1).com",
            "user@example.com",
            "faq",
            "example.com:abc",
            "example.com/a b",
            "example.com/a\u00a0b",
            "a.b:\u0668\u0660",
            "http://[bad",
            "https://[x]y",
            "evil:example.com",
            "example.com:123456",
            "",
            "   ",
            None,
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(helpers.safe_url(raw), "")

    def test_safe_links_drops_unsafe_targets_and_keeps_the_rest_untouched(self):
        helpers = self.load()
        links = [
            {"link": "/courses", "new_tab": "", "link_title": {"en": "Programs"}},
            {"link": "javascript:alert(1)", "new_tab": ""},
            {"link": "https://example.sa/x", "new_tab": 'target="_blank" rel="noopener"'},
            {"link": {"not": "a string"}},
            "junk",
        ]
        self.assertEqual(helpers.safe_links(links), [links[0], links[2]])
        social = [{"provider": "x", "value": "https://x.com/a"}, {"provider": "x", "value": "vbscript:x"}]
        self.assertEqual(helpers.safe_links(social, "value"), [social[0]])
        self.assertEqual(helpers.safe_links(None), [])
        bare = [{"link": "www.example.sa/x", "new_tab": ""}]
        self.assertEqual(helpers.safe_links(bare), [{"link": "https://www.example.sa/x", "new_tab": ""}])



class CatalogFacetsTest(HelpersTestCase):
    """The catalogue filter bar lists the filters with two options or more; cards and options match on codes."""

    def test_duration_code_boundaries(self):
        helpers = self.load()
        cases = [(None, "none"), ("", "none"), ("abc", "none"), (0, "none"), (-2, "none"), (float("nan"), "none"),
                 (0.5, "le3"), (3, "le3"), (3.5, "4to5"), (5, "4to5"), (5.1, "ge6"), ("12", "ge6")]
        for hours, expected in cases:
            with self.subTest(hours=hours):
                self.assertEqual(helpers.duration_code(hours), expected)
        self.assertEqual(helpers.duration_label("le3"), "3 hours or less")
        self.assertEqual(helpers.duration_label("none"), "Not specified")
        self.assertEqual(self.load(lang="ar").duration_label("none"), "غير محددة")

    def test_facet_codes_are_language_neutral_and_drop_unknown_values(self):
        item = program(COURSE_A, learning_mode="self_paced", level="basic", effort_hours=4, has_certificate=True,
                       status="upcoming", start_date="2030-01-05T00:00:00Z")
        expected = {"mode": "self_paced", "level": "basic", "dur": "4to5", "cert": "yes", "status": "upcoming"}
        for lang in ("en", "ar"):
            with self.subTest(lang=lang):
                self.assertEqual(self.load(lang=lang).facet_codes(item), expected)
        unknown = program(COURSE_B, learning_mode="hybrid", level=None, has_certificate=None, status="paused")
        self.assertEqual(self.load().facet_codes(unknown),
                         {"mode": "", "level": "", "dur": "none", "cert": "", "status": ""})

    def test_no_filter_is_listed_when_none_can_narrow_the_list(self):
        helpers = self.load()
        for programs in ([], None, [program(COURSE_A, status=None)], [program(COURSE_A), program(COURSE_B)]):
            with self.subTest(programs=programs):
                self.assertEqual(helpers.catalog_facets(programs), [])

    def test_a_filter_with_fewer_than_two_options_is_left_out_and_options_follow_the_fixed_order(self):
        helpers = self.load()
        programs = [
            program(COURSE_A, level="advanced", effort_hours=8, has_certificate=False, status="closed"),
            program(COURSE_B, level="basic", effort_hours=2, has_certificate=False, status="open"),
        ]
        facets = {f["id"]: f["options"] for f in helpers.catalog_facets(programs)}
        self.assertEqual(list(facets), ["level", "dur", "status"])  # mode: no value; certificate: one value
        self.assertEqual(facets["level"], [{"value": "basic", "label": "Basic"},
                                           {"value": "advanced", "label": "Advanced"}])
        self.assertEqual([o["value"] for o in facets["dur"]], ["le3", "ge6"])
        self.assertEqual([o["value"] for o in facets["status"]], ["open", "closed"])

    def test_upcoming_programs_share_one_status_option_whatever_their_start_date(self):
        helpers = self.load(lang="ar")
        programs = [program(COURSE_A, status="upcoming", start_date="2030-01-05T00:00:00Z"),
                    program(COURSE_B, status="upcoming", start_date="2030-02-09T00:00:00Z"),
                    program(COURSE_B, status="open")]
        status = [f for f in helpers.catalog_facets(programs) if f["id"] == "status"][0]
        self.assertEqual(status["options"], [{"value": "open", "label": "التسجيل متاح"},
                                             {"value": "upcoming", "label": "قريبًا"}])

    def test_programs_without_a_duration_get_their_own_option(self):
        helpers = self.load(lang="ar")
        programs = [program(COURSE_A, effort_hours=2), program(COURSE_B, effort_hours=None)]
        duration = [f for f in helpers.catalog_facets(programs) if f["id"] == "dur"][0]
        self.assertEqual(duration["options"], [{"value": "le3", "label": "3 ساعات أو أقل"},
                                               {"value": "none", "label": "غير محددة"}])
        # a duration nobody entered is not a filter by itself
        self.assertEqual(helpers.catalog_facets([program(COURSE_A), program(COURSE_B)]), [])

    def test_invitation_only_is_a_status_of_its_own(self):
        helpers = self.load(lang="ar")
        programs = [program(COURSE_A, status="invite_only"), program(COURSE_B, status="open")]
        self.assertEqual(helpers.facet_codes(programs[0])["status"], "invite_only")
        status = [f for f in helpers.catalog_facets(programs) if f["id"] == "status"][0]
        self.assertEqual(status["options"], [{"value": "open", "label": "التسجيل متاح"},
                                             {"value": "invite_only", "label": "بدعوة"}])


class LearnerHomeRedirectTest(HelpersTestCase):
    """The legacy /dashboard under fx-learner goes to the tenant's learner home, and never to itself."""

    def redirect(self, home, path="/dashboard", host="lms.example.sa"):
        helpers = self.load()
        if home is not None:
            helpers.settings.LEARNER_HOME_MICROFRONTEND_URL = home
        return helpers.learner_home_redirect(path, host)

    def test_learner_home_setting_is_the_target(self):
        self.assertEqual(self.redirect("/learner/my"), "/learner/my")
        self.assertEqual(self.redirect(" /learner/my "), "/learner/my")
        self.assertEqual(self.redirect("https://apps.example.sa/learner-dashboard/"),
                         "https://apps.example.sa/learner-dashboard/")

    def test_missing_setting_goes_to_the_catalogue(self):
        for home in (None, "", "   ", 5):
            with self.subTest(home=home):
                self.assertEqual(self.redirect(home), "/courses")

    def test_a_target_that_is_the_dashboard_itself_goes_to_the_catalogue(self):
        # the test stub's reverse('dashboard') is "/dashboard/"
        for home in ("/dashboard", "/dashboard/", "/dashboard?x=1", "/legacy/"):
            with self.subTest(home=home):
                self.assertEqual(self.redirect(home, path="/legacy"), "/courses")

    def test_protocol_relative_target_is_refused(self):
        self.assertEqual(self.redirect("//evil.example/x"), "/courses")

    def test_an_absolute_url_of_this_sites_own_dashboard_goes_to_the_catalogue(self):
        # the review's loop: the setting is this site's /dashboard written as a full URL
        for home in ("https://lms.example.sa/dashboard", "https://LMS.example.sa/dashboard/",
                     "http://lms.example.sa/dashboard?next=1", "https://lms.example.sa:443/dashboard#top",
                     "https://user@lms.example.sa/dashboard", "lms.example.sa/dashboard",
                     "https://lms.example.sa/legacy/"):
            with self.subTest(home=home):
                self.assertEqual(self.redirect(home, path="/legacy"), "/courses")
        self.assertEqual(self.redirect("https://lms.example.sa:8000/dashboard", host="lms.example.sa:8000"),
                         "/courses")

    def test_an_absolute_url_elsewhere_or_of_another_page_is_kept(self):
        for home in ("https://apps.example.sa/dashboard", "https://lms.example.sa/learner/my",
                     "https://lms.example.sa:8443/dashboard", "https://lms.example.sa.evil.example/dashboard"):
            with self.subTest(home=home):
                self.assertEqual(self.redirect(home), home)
        # host unknown: an absolute URL cannot be told apart from another site's, so it is kept
        self.assertEqual(self.redirect("https://lms.example.sa/dashboard", host=""),
                         "https://lms.example.sa/dashboard")

    def test_a_target_safe_url_rejects_goes_to_the_catalogue(self):
        for home in ("javascript:alert(1)", " JavaScript:alert(1)", "data:text/html,<script>alert(1)</script>",
                     "vbscript:x", "/\\evil.example", "https://ok.example/\n0;url=//evil.example", "/learner\tmy",
                     "ftp://files.example/x", "learner/my", "0;url=https://evil.example"):
            with self.subTest(home=home):
                self.assertEqual(self.redirect(home), "/courses")

    def test_a_target_that_is_not_a_page_goes_to_the_catalogue(self):
        # safe_url allows these in an href, but a refresh to them would stay on (or never leave) /dashboard
        for home in ("#my", "mailto:help@example.sa", "tel:+966110000000", "https:/dashboard", "https:dashboard",
                     "http://"):
            with self.subTest(home=home):
                self.assertEqual(self.redirect(home), "/courses")

    def test_a_host_saved_without_a_scheme_gets_https(self):
        self.assertEqual(self.redirect("apps.example.sa/learner-dashboard/"),
                         "https://apps.example.sa/learner-dashboard/")


class CoverTest(HelpersTestCase):
    """ui.cover: a second, distinct image candidate is tried once before the default cover shows."""

    def cover(self, **program_fields):
        self.load()  # platform stubs for helpers.html, which ui.html imports as a namespace
        markup = types.ModuleType("openedx.core.djangolib.markup")
        markup.HTML = str
        patcher = mock.patch.dict(sys.modules, {
            name: sys.modules.get(name) or types.ModuleType(name)
            for name in ("openedx", "openedx.core", "openedx.core.djangolib")
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(sys.modules, {"openedx.core.djangolib.markup": markup})
        patcher.start()
        self.addCleanup(patcher.stop)
        lookup = TemplateLookup(directories=[str(HELPERS.parent.parent)], input_encoding="utf-8",
                                default_filters=["h"])
        return lookup.get_template("/fx_learner/ui.html").get_def("cover").render(dict({"title": "T"}, **program_fields))

    def test_a_second_distinct_candidate_is_offered_once(self):
        html = self.cover(image_url="/asset-v1:a+b+c+type@asset+block@x.png", image_fallback_url="//cdn.example/x.png")
        self.assertIn('src="/asset-v1:a+b+c+type@asset+block@x.png"', html)
        self.assertIn('data-fallback="//cdn.example/x.png"', html)
        # the handler reads the candidate from the attribute and removes it before the swap: one retry, no loop
        self.assertIn("removeAttribute('data-fallback')", html)
        self.assertNotIn("cdn.example", html.split("onerror=")[1])
        self.assertIn('<span class="fxl-cv-def" aria-hidden="true" hidden>', html)

    def test_no_fallback_attribute_without_a_second_distinct_candidate(self):
        for extra in ({}, {"image_fallback_url": None}, {"image_fallback_url": ""}, {"image_fallback_url": "/a.png"},
                      {"image_fallback_url": 5}):
            with self.subTest(extra=extra):
                html = self.cover(image_url="/a.png", **extra)
                self.assertIn('src="/a.png"', html)
                self.assertNotIn("data-fallback=", html)

    def test_no_image_shows_the_default_cover_even_with_a_fallback_only(self):
        html = self.cover(image_url=None, image_fallback_url="/b.png")
        self.assertNotIn("<img", html)
        # the name on the cover is decoration: the card prints the title next to it
        self.assertIn('<span class="fxl-cv-def" aria-hidden="true"><i>T</i></span>', html)

    def test_candidate_urls_are_escaped_as_attributes(self):
        html = self.cover(image_url='/a.png" onload="x', image_fallback_url='/b.png"><script>alert(1)</script>')
        self.assertNotIn('onload="x', html)
        self.assertNotIn("<script>", html)
        self.assertIn('data-fallback="/b.png&#34;&gt;&lt;script&gt;', html)


class TenantTitlesTest(HelpersTestCase):
    """A designer default is not the tenant's title: the theme's own heading (or nothing) is shown instead."""

    FEATURED = ("أبرز البرامج", "Featured programs")

    def heading(self, title, lang):
        return self.load(lang=lang).tr_own(title, *self.FEATURED)

    def test_english_default_in_the_arabic_field_gives_the_theme_heading(self):
        title = {"ar": "Our Courses", "en": ""}
        self.assertEqual(self.heading(title, "ar"), "أبرز البرامج")
        self.assertEqual(self.heading(title, "en"), "Featured programs")

    def test_a_real_title_is_kept_for_its_own_language_only(self):
        self.assertEqual(self.heading({"ar": " برامجنا ", "en": ""}, "ar"), "برامجنا")
        self.assertEqual(self.heading({"ar": "برامجنا", "en": ""}, "en"), "Featured programs")
        self.assertEqual(self.heading({"ar": "برامجنا", "en": "Our programmes"}, "en"), "Our programmes")
        self.assertEqual(self.heading({"ar": "", "en": "Our programmes"}, "ar"), "أبرز البرامج")

    def test_an_english_title_in_the_english_field_is_the_tenants_own(self):
        self.assertEqual(self.heading({"ar": "دوراتنا", "en": "Our Courses"}, "en"), "Our Courses")

    def test_designer_instructions_are_defaults_in_every_field(self):
        title = {"ar": "أدخل العنوان هنا", "en": "Enter the title here"}
        self.assertEqual(self.heading(title, "ar"), "أبرز البرامج")
        self.assertEqual(self.heading(title, "en"), "Featured programs")

    def test_defaults_match_whatever_the_case_and_spacing(self):
        for text in ("our courses", "  OUR   COURSES ", "Our\nCourses"):
            with self.subTest(text=text):
                self.assertEqual(self.heading({"ar": text}, "ar"), "أبرز البرامج")

    def test_other_latin_text_in_the_arabic_field_is_kept(self):
        self.assertEqual(self.heading({"ar": "SDAIA Academy"}, "ar"), "SDAIA Academy")

    def test_malformed_titles_give_the_theme_heading(self):
        for title in (None, 5, [], {}, {"ar": 5}, {"ar": None}, ""):
            with self.subTest(title=title):
                self.assertEqual(self.heading(title, "ar"), "أبرز البرامج")

    def test_tr_real_skips_defaults_and_falls_back_across_languages(self):
        helpers = self.load(lang="ar")
        self.assertEqual(helpers.tr_real({"ar": "أدخل العنوان هنا", "en": "Enter the title here"}), "")
        self.assertEqual(helpers.tr_real({"ar": "Our Courses", "en": ""}), "")
        self.assertEqual(helpers.tr_real({"ar": "أدخل الوصف هنا", "en": "About us"}), "About us")
        self.assertEqual(helpers.tr_real({"ar": "عنوان", "en": "Title"}), "عنوان")
        self.assertEqual(helpers.tr_real("Enter the description here"), "")
        self.assertEqual(helpers.tr_real("Plain"), "Plain")
        self.assertEqual(helpers.tr_real(None), "")
        helpers = self.load(lang="en")
        self.assertEqual(helpers.tr_real({"ar": "Our Courses", "en": ""}), "")
        self.assertEqual(helpers.tr_real({"ar": "عنوان", "en": ""}), "عنوان")

    def test_tr_itself_is_unchanged(self):
        self.assertEqual(self.load(lang="ar").tr({"ar": "Our Courses", "en": ""}), "Our Courses")

    def test_a_hero_slide_nobody_filled_is_not_shown(self):
        helpers = self.load(lang="ar")
        stock = {"title": {"ar": "أدخل العنوان هنا", "en": "Enter the title here"},
                 "description": {"ar": "أدخل الوصف هنا", "en": "Enter the description here"}}
        request = object()
        self.assertFalse(helpers.hero_has_content(request, stock))
        self.assertFalse(helpers.hero_has_content(request, {}))
        self.assertFalse(helpers.hero_has_content(request, dict(stock, hero_image="  ", course_id=None)))
        self.assertTrue(helpers.hero_has_content(request, dict(stock, hero_image="/a.png")))
        self.assertTrue(helpers.hero_has_content(request, dict(stock, title={"ar": "مرحبًا"})))
        self.assertTrue(helpers.hero_has_content(request, {"description": {"en": "Welcome"}}))

    def test_a_hero_slide_whose_course_gives_no_program_is_not_shown(self):
        request = object()
        slide = {"course_id": COURSE_A}
        self.assertFalse(self.load(lang="ar").hero_has_content(request, slide))  # no plugin helper
        known = {COURSE_A: program(COURSE_A)}

        def failing(request, course_id):
            raise ValueError(course_id)

        for helper, shown in ((lambda request, course_id: known.get(course_id), True),
                              (lambda request, course_id: None, False), (failing, False)):
            helpers = self.load(types.SimpleNamespace(get_learner_theme_program=helper), lang="ar")
            with mock.patch.object(helpers.log, "exception"):
                self.assertEqual(helpers.hero_has_content(request, slide), shown)
                self.assertTrue(helpers.hero_has_content(request, dict(slide, hero_image="/a.png")))


def identity(**colors):
    return {"colors": [{"color_type": kind, "hex": value} for kind, value in colors.items()]}


class BrandColorsTest(HelpersTestCase):
    """--brand: the tenant's own primary colour, else the design green; designer defaults are not a choice."""

    def test_no_colour_gives_the_design_green(self):
        for value in (None, {}, {"colors": None}, {"colors": ["junk", {"color_type": "primary_color"}]}, "x"):
            with self.subTest(value=value):
                self.assertEqual(self.load().brand_colors(value),
                                 {"brand": "#1B8354", "hover": "#166A45", "heading": "", "button": ""})

    def test_the_tenants_own_colours_win(self):
        colors = self.load().brand_colors(identity(primary_color="#AA0011", heading_color="#123", button_color="#00aa11"))
        self.assertEqual(colors, {"brand": "#AA0011", "hover": "#8b000e", "heading": "#123", "button": "#00aa11"})

    def test_designer_defaults_are_not_a_tenant_choice(self):
        colors = self.load().brand_colors(identity(primary_color="#4600C7", heading_color="#6A32D1", button_color="#3b85ff"))
        self.assertEqual(colors, {"brand": "#1B8354", "hover": "#166A45", "heading": "", "button": ""})

    def test_a_value_that_is_not_a_hex_colour_is_ignored(self):
        for value in ("red", "#12345", "#1B8354;} body{display:none", 5, None, "url(x)"):
            with self.subTest(value=value):
                self.assertEqual(self.load().brand_colors(identity(primary_color=value))["brand"], "#1B8354")

    def test_the_plugins_effective_colour_is_used_when_it_has_one(self):
        plugin = types.SimpleNamespace(get_effective_brand_color=lambda visual_identity: "#0055aa")
        self.assertEqual(self.load(plugin).brand_colors(identity(primary_color="#AA0011"))["brand"], "#0055aa")

    def test_a_failing_or_odd_plugin_answer_falls_back_to_the_theme_reading(self):
        def boom(visual_identity):
            raise RuntimeError("boom")

        plugin = types.SimpleNamespace(get_effective_brand_color=boom)
        with self.assertLogs(level="ERROR"):
            colors = self.load(plugin).brand_colors(identity(primary_color="#AA0011"))
        self.assertEqual(colors["brand"], "#AA0011")
        for answer in (None, "green;}", 5):
            with self.subTest(answer=answer):
                plugin = types.SimpleNamespace(get_effective_brand_color=lambda visual_identity, answer=answer: answer)
                self.assertEqual(self.load(plugin).brand_colors(identity(primary_color="#AA0011"))["brand"], "#AA0011")


class BrandLinkWeightTest(unittest.TestCase):
    """The run-time link colour must out-rank the platform's compiled green in every link state.

    The platform (lms/static/sass/base/_base.scss) colours links with four selectors, each again under
    :hover/:focus. fx-learner's rule comes later in the same stylesheet, so it wins a state only when it carries
    a selector of at least that state's weight.
    """

    PLATFORM = ("a:not(.btn)", "a:visited:not(.btn)", "p a:not(.btn)", "p a:visited:not(.btn)")
    SASS = HERE.parent / "tutorindigo" / "templates" / "fx-learner" / "lms" / "static" / "sass" / "fxl" / "_base.scss"

    @staticmethod
    def weight(selector):
        """(classes, types) of a simple selector list; :where() counts for nothing, :not() for its argument."""
        selector = re.sub(r":where\([^)]*\)", "", selector)
        selector = re.sub(r":not\(([^)]*)\)", r"\1", selector)
        classes = len(re.findall(r"\.[\w-]+|\[[^\]]*\]|:[\w-]+", selector))
        types = len(re.findall(r"(?:^|\s)[a-z]+", selector))
        return classes, types

    def link_selectors(self):
        rule = re.search(r"((?:^:where\(\.fxl-main\)[^{]*)+)\{\s*color: var\(--brand\);", self.SASS.read_text(), re.M)
        self.assertIsNotNone(rule, "the fx-learner link colour rule is gone")
        return [selector.strip() for selector in rule.group(1).split(",")]

    def test_weight_reading(self):
        self.assertEqual(self.weight("p a:visited:not(.btn):hover"), (3, 2))
        self.assertEqual(self.weight(":where(.fxl-main) a:not([class])"), (1, 1))

    def test_every_platform_link_state_is_matched_weight_for_weight(self):
        ours = self.link_selectors()
        for state in ("", ":hover"):
            for selector in self.PLATFORM:
                with self.subTest(selector=selector + state):
                    self.assertIn(self.weight(selector + state), [self.weight(ours_ + state) for ours_ in ours])

    def test_the_rule_stays_at_the_platforms_weight(self):
        # Never heavier than the platform's own selectors: a more specific fx-learner rule must still win.
        heaviest = max(self.weight(selector) for selector in self.PLATFORM)
        for selector in self.link_selectors():
            self.assertLessEqual(self.weight(selector), heaviest)
            self.assertTrue(selector.startswith(":where(.fxl-main) "))


class CourseHomeTest(HelpersTestCase):
    """"Continue learning" on the details page opens the course home in the tenant's learning MFE."""

    MFE = "https://tenant.example/learning/course/%s/home" % COURSE_A

    def home(self, course_target, learning_url=""):
        return self.load().course_home(COURSE_A, course_target, learning_url)

    def test_the_plugins_learning_url_wins(self):
        self.assertEqual(self.home("/courses/%s/courseware" % COURSE_A, self.MFE), self.MFE)
        self.assertEqual(self.home("None/course/%s/home" % COURSE_A, "/learning/course/x/home"), "/learning/course/x/home")

    def test_the_platform_target_is_used_without_a_plugin_value(self):
        for learning_url in ("", None, 5, "javascript:alert(1)", "//evil.example/x", "mailto:a@b.c"):
            with self.subTest(learning_url=learning_url):
                self.assertEqual(self.home(self.MFE, learning_url), self.MFE)
        self.assertEqual(self.home("/learning/course/x/home"), "/learning/course/x/home")

    def test_a_target_built_from_an_unset_setting_becomes_the_legacy_courseware_url(self):
        for target in ("None/course/%s/home" % COURSE_A, "", None, "https:///x"):
            with self.subTest(target=target):
                self.assertEqual(self.home(target), "/courseware/%s" % COURSE_A)

    def test_the_about_page_target_is_kept_for_a_user_who_cannot_open_the_course(self):
        about = "/about_course/%s" % COURSE_A
        self.assertEqual(self.home(about, self.MFE), about)


PAGE_STUBS = {
    "fx_templates/fx_static_content.html": (
        "<%! CONFIG = {} %>"
        """<%def name="get_fx_config_value(key, default_value='')" buffered="True"><% return CONFIG.get(key, default_value) %></%def>"""
        """<%def name="get_fx_link_sections(links)" buffered="True"><% return [dict(link, link=link.get('custom_url') or '/' + link['page']) for link in links] %></%def>"""
    ),
    "fx_templates/fx_head_extra.html": "<style>:root { --fx-2025-indigo-purple-color: #4600c7; }</style>",
    "fx_templates/fx_css_override.html": "",
}


class PageRenderTest(HelpersTestCase):
    """head-extra.html and index.html rendered through Mako, with stubs for the platform and indigo includes."""

    def lookup(self, config, lang="ar", catalog=()):
        import tempfile

        self.load(types.SimpleNamespace(get_learner_theme_catalog=lambda request: list(catalog)), config, lang)
        markup = types.ModuleType("openedx.core.djangolib.markup")
        markup.HTML = str
        modules = {name: sys.modules.get(name) or types.ModuleType(name)
                   for name in ("openedx", "openedx.core", "openedx.core.djangolib")}
        modules["openedx.core.djangolib.markup"] = markup
        patcher = mock.patch.dict(sys.modules, modules)
        patcher.start()
        self.addCleanup(patcher.stop)
        stub_dir = tempfile.TemporaryDirectory()
        self.addCleanup(stub_dir.cleanup)
        for name, text in PAGE_STUBS.items():
            path = Path(stub_dir.name) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        lookup = TemplateLookup(directories=[stub_dir.name, str(HERE / "stubs"), str(HELPERS.parent.parent)],
                                input_encoding="utf-8")
        lookup.get_template("/fx_templates/fx_static_content.html").module.CONFIG.update(config)
        return lookup

    def head(self, visual_identity):
        return self.lookup({"visual_identity": visual_identity}).get_template("/head-extra.html").render()

    def home(self, sections, lang="ar", catalog=()):
        config = {"pages_home": {"sections": sections}}
        return self.lookup(config, lang, catalog).get_template("/index.html").render(
            request=object(), courses=[], show_homepage_promo_video=False)

    def test_head_extra_always_prints_the_brand_and_remaps_indigos_colours(self):
        html = self.head({})
        self.assertIn("--brand: #1B8354;", html)
        self.assertIn("--fx-2025-indigo-purple-color: var(--brand);", html)
        self.assertIn("--fx-2025-indigo-purple-heart: var(--brand-hover);", html)
        self.assertIn("--fx-2025-indigo-btn-primary: var(--brand);", html)
        # after indigo's block, on a selector that out-ranks its :root
        self.assertLess(html.index("#4600c7"), html.index("html:root {"))

    def test_head_extra_keeps_the_tenants_own_colours(self):
        html = self.head(identity(primary_color="#AA0011", heading_color="#221133", button_color="#3b85ff"))
        self.assertIn("--brand: #AA0011;", html)
        self.assertIn("--fx-2025-indigo-purple-heart: #221133;", html)
        self.assertIn("--fx-2025-indigo-btn-primary: var(--brand);", html)

    def test_head_extra_ignores_the_designers_stock_primary(self):
        self.assertIn("--brand: #1B8354;", self.head(identity(primary_color="#4600C7")))

    def test_home_heading_is_the_theme_wording_for_a_stock_title(self):
        featured = {"type": "featured_courses_v1", "visible": True, "title": {"ar": "Our Courses", "en": ""}}
        self.assertIn("<h2>أبرز البرامج</h2>", self.home([featured], "ar"))
        self.assertNotIn("Our Courses", self.home([featured], "ar"))
        self.assertIn("<h2>Featured programs</h2>", self.home([featured], "en"))

    def test_home_heading_keeps_a_real_title(self):
        featured = {"type": "featured_courses_v1", "visible": True, "title": {"ar": "برامجنا", "en": ""}}
        self.assertIn("<h2>برامجنا</h2>", self.home([featured], "ar"))

    def test_home_hero_drops_stock_text_and_unfilled_slides(self):
        stock_title = {"ar": "أدخل العنوان هنا", "en": "Enter the title here"}
        stock_text = {"ar": "أدخل الوصف هنا", "en": "Enter the description here"}
        slides = [
            {"type": "hero_section_v1", "visible": True, "title": stock_title, "description": stock_text},
            {"type": "hero_section_v1", "visible": True, "title": stock_title, "description": {"ar": "نص حقيقي"}},
            {"type": "hero_section_v1", "visible": True, "title": {"ar": "عنوان حقيقي"}, "description": stock_text},
        ]
        html = self.home(slides, "ar")
        for text in ("أدخل العنوان هنا", "أدخل الوصف هنا", "Enter the"):
            self.assertNotIn(text, html)
        self.assertEqual(html.count('class="fxl-slide'), 2)
        self.assertIn("<p>نص حقيقي</p>", html)
        self.assertNotIn("<h1", html)  # the first shown slide has no title of its own
        self.assertIn('<h2 class="h1">عنوان حقيقي</h2>', html)

    def test_home_hero_slide_without_a_button_has_no_button_row(self):
        slide = {"type": "hero_section_v1", "visible": True, "title": {"en": "Welcome"},
                 "description": {"en": "Some text"}}
        html = self.home([slide], "en")
        self.assertIn('<h1 class="h1">Welcome</h1>', html)
        self.assertNotIn('class="acts"', html)
        self.assertNotIn("fxl-cta", html)
        self.assertNotIn("Browse training programs", html)
        button = {"page": "courses", "label": {"en": "See programs"}}
        html = self.home([dict(slide, primary_button=button)], "en")
        self.assertEqual(html.count('class="acts"'), 1)
        self.assertIn('<a class="fxl-cta" href="/courses" >See programs</a>', html)

    def test_home_hero_drops_a_slide_whose_course_gives_no_program(self):
        gone = {"type": "hero_section_v1", "visible": True, "course_id": "course-v1:org+gone+run"}
        real = {"type": "hero_section_v1", "visible": True, "title": {"en": "Welcome"}}
        self.assertNotIn("fxl-hero", self.home([gone], "en").split("<script>")[0])
        html = self.home([gone, real], "en")
        self.assertEqual(html.count('class="fxl-slide'), 1)
        self.assertIn('<section class="fxl-hero is-single"', html)
        self.assertIn('<h1 class="h1">Welcome</h1>', html)

    def test_home_shows_the_picked_programs_in_the_picked_order(self):
        catalog = [program("course-v1:org+%s+run" % code, status=status)
                   for code, status in (("A", "open"), ("B", "open"), ("C", "open"), ("D", "closed"))]
        ids = [item["id"] for item in catalog]
        section = {"type": "featured_courses_v1", "visible": True}

        def shown(html):
            return [course_id for _, course_id in sorted((html.index(i + "/about"), i) for i in ids if i in html)]

        self.assertEqual(shown(self.home([section], "en", catalog)), ids[:3])
        picked = dict(section, featured_course_ids=[ids[3], "course-v1:org+gone+run", ids[0]])
        self.assertEqual(shown(self.home([picked], "en", catalog)), [ids[3], ids[0]])
        for malformed in ("", ids[3], {"a": 1}, [], [None, 5, {}], ["course-v1:org+gone+run"]):
            html = self.home([dict(section, featured_course_ids=malformed)], "en", catalog)
            self.assertEqual(shown(html), ids[:3])


class FeaturedTest(HelpersTestCase):
    """featured(): the tenant's picked programs, else the automatic pick."""

    def setUp(self):
        self.helpers = self.load()
        states = ("closed", "upcoming", "full", "invite_only", "open", "open")
        self.programs = [{"id": "c%d" % number, "status": status} for number, status in enumerate(states, 1)]

    def ids(self, picked_ids, limit=3):
        return [p["id"] for p in self.helpers.featured(self.programs, limit=limit, picked_ids=picked_ids)]

    def test_picked_programs_keep_the_picked_order_whatever_their_state(self):
        self.assertEqual(self.ids(["c3", "c1", "c5"]), ["c3", "c1", "c5"])
        self.assertEqual(self.ids(["c6"]), ["c6"])

    def test_unknown_and_repeated_ids_are_dropped(self):
        self.assertEqual(self.ids(["gone", "c2", "c2", "c1"]), ["c2", "c1"])

    def test_picked_programs_are_capped_after_dropping_unknown_ids(self):
        self.assertEqual(self.ids(["c1", "gone", "c2", "c3", "c4"]), ["c1", "c2", "c3"])
        self.assertEqual(self.ids(["c1", "c2", "c3", "c4"], limit=2), ["c1", "c2"])

    def test_nothing_picked_or_nothing_left_is_the_automatic_pick(self):
        automatic = [p["id"] for p in self.helpers.featured(self.programs)]
        self.assertEqual(automatic, ["c5", "c6", "c4"])
        for picked_ids in (None, [], ["gone"], ["gone", ""]):
            self.assertEqual(self.ids(picked_ids), automatic)

    def test_malformed_picked_ids_never_raise(self):
        automatic = ["c5", "c6", "c4"]
        for picked_ids in ("c1", "", 7, True, {"c1": 1}, ("c1",), [None, 1, {}, ["c1"], 2.5]):
            self.assertEqual(self.ids(picked_ids), automatic)
        self.assertEqual(self.ids([None, {"id": "c1"}, "c1", 3]), ["c1"])
        self.assertEqual(self.helpers.featured(None, picked_ids=["c1"]), [])


class HeroSlideTest(HelpersTestCase):
    """hero_slide(): a slide's buttons. Only a slide with a program has default buttons."""

    def slide(self, slide, plugin=None):
        def resolve(links):
            return [dict(link, link=link["custom_url"] or "/" + link["page"]) for link in links]

        return self.load(plugin).hero_slide(object(), slide, resolve)

    def with_program(self):
        return types.SimpleNamespace(get_learner_theme_program=lambda request, course_id: program(course_id))

    def test_a_slide_with_no_program_and_no_button_has_no_button(self):
        self.assertEqual(self.slide({})["buttons"], [])
        self.assertEqual(self.slide({"title": {"en": "Welcome"}, "description": {"en": "Text"}})["buttons"], [])
        for malformed in (None, "courses", [], {}, {"page": ""}, {"page": 3}, {"label": {"en": "Go"}}):
            self.assertEqual(self.slide({"primary_button": malformed, "secondary_button": malformed})["buttons"], [])
        # a course id that gives no program (no plugin helper) is a slide with no program
        self.assertEqual(self.slide({"course_id": COURSE_A})["buttons"], [])
        # a configured button with no label has nothing to show
        self.assertEqual(self.slide({"primary_button": {"page": "courses"}})["buttons"], [])

    def test_a_slide_with_a_program_keeps_its_default_buttons(self):
        buttons = self.slide({"course_id": COURSE_A}, self.with_program())["buttons"]
        self.assertEqual(buttons, [
            {"kind": "primary", "label": "View program", "href": "/courses/%s/about" % COURSE_A, "new_tab": ""},
            {"kind": "secondary", "label": "All training programs", "href": "/courses", "new_tab": ""},
        ])

    def test_a_configured_button_still_works(self):
        slide = {"primary_button": {"page": "about", "label": {"en": "About us"}}}
        self.assertEqual(self.slide(slide)["buttons"],
                         [{"kind": "primary", "label": "About us", "href": "/about", "new_tab": ""}])
        slide = {"secondary_button": {"page": "custom", "custom_url": "/contact", "label": {"en": "Contact"}}}
        self.assertEqual(self.slide(slide)["buttons"],
                         [{"kind": "secondary", "label": "Contact", "href": "/contact", "new_tab": ""}])
        # on a program slide the configured button replaces that default; a label-less one takes the default label
        slide = {"course_id": COURSE_A, "primary_button": {"page": "about"}}
        buttons = self.slide(slide, self.with_program())["buttons"]
        self.assertEqual([(b["label"], b["href"]) for b in buttons],
                         [("View program", "/about"), ("All training programs", "/courses")])


# ---------------------------------------------------------------- shareresources feedback (2026-12-09)

import datetime  # noqa: E402

import test_fx_learner_qa_audit as qa  # noqa: E402  (its template harness; imported as a module so its tests run once)

FUTURE = (datetime.date.today() + datetime.timedelta(days=40)).isoformat() + "T00:00:00+00:00"
PAST = "2020-03-03T00:00:00+00:00"
UNSET = "2030-01-01T00:00:00+00:00"


class RegistrationLabelsTest(HelpersTestCase):
    """The five registration states carry the owner's wording, as badges and as filter options."""

    def test_labels_in_both_languages(self):
        expected = {
            "ar": {"open": ("التسجيل متاح", "ok"), "invite_only": ("بدعوة", "invite"),
                   "full": ("التسجيل مغلق", "warn"), "closed": ("انتهى التسجيل", "off"), "upcoming": ("قريبًا", "soon")},
            "en": {"open": ("Registration open", "ok"), "invite_only": ("By invitation", "invite"),
                   "full": ("Registration closed", "warn"), "closed": ("Registration ended", "off"),
                   "upcoming": ("Coming soon", "soon")},
        }
        for lang, states in expected.items():
            helpers = self.load(lang=lang)
            for status, info in states.items():
                with self.subTest(lang=lang, status=status):
                    self.assertEqual(helpers.status_info({"status": status}), info)
                    self.assertEqual(helpers.status_label(status), info[0])

    def test_upcoming_carries_its_start_date_but_not_the_platforms_unset_start(self):
        helpers = self.load(lang="ar")
        text, _ = helpers.status_info({"status": "upcoming", "start_date": FUTURE})
        self.assertTrue(text.startswith("قريبًا · "), text)
        self.assertEqual(helpers.status_info({"status": "upcoming", "start_date": UNSET}), ("قريبًا", "soon"))
        self.assertEqual(helpers.start_text({"start_date": UNSET}), "")

    def test_start_text_tense(self):
        helpers = self.load(lang="en")
        self.assertTrue(helpers.start_text({"start_date": FUTURE}).startswith("Starts "))
        self.assertEqual(helpers.start_text({"start_date": PAST}), "Started 3 Mar 2020")
        self.assertEqual(self.load(lang="ar").start_text({"start_date": PAST}), "بدأ 3 مارس 2020")
        self.assertEqual(helpers.start_text({"start_date": None}), "")


class CardFactsTest(HelpersTestCase):
    """Every card shows the same facts in the same order: duration, certificate, start date."""

    def test_order_and_unknown_values(self):
        helpers = self.load(lang="ar")
        self.assertEqual(helpers.card_facts({"effort_hours": 4, "has_certificate": True, "start_date": PAST}),
                         [("clock", "4 ساعات"), ("cert", "شهادة"), ("cal", "بدأ 3 مارس 2020")])
        self.assertEqual(helpers.card_facts({"effort_hours": None, "has_certificate": False}),
                         [("clock", "غير محددة"), ("cert", "بدون شهادة")])
        # the backend did not say (view fallback): no certificate claim either way
        self.assertEqual(helpers.card_facts({"has_certificate": None, "start_date": UNSET}), [("clock", "غير محددة")])

    def test_slide_summary_follows_the_card(self):
        helpers = self.load(lang="en")
        meta = helpers.program_meta({"learning_mode": "self_paced", "effort_hours": 2, "has_certificate": False,
                                     "start_date": PAST})
        self.assertEqual(meta, "Self-paced · 2 hours · No certificate · Started 3 Mar 2020")


class ProgramFieldsTest(HelpersTestCase):
    """title_en / is_mandatory: read with safe defaults, so an older plugin keeps working."""

    def test_english_name_in_english_only(self):
        item = program(COURSE_A, title="برنامج", title_en="  Program A ")
        self.assertEqual(self.load(lang="en").program_title(item), "Program A")
        self.assertEqual(self.load(lang="ar").program_title(item), "برنامج")
        for blank in (None, "", "  ", 5):
            self.assertEqual(self.load(lang="en").program_title(dict(item, title_en=blank)), "برنامج")
        self.assertEqual(self.load(lang="en").program_title(program(COURSE_A, title="برنامج")), "برنامج")

    def test_catalogue_programs_carry_the_title_of_the_page_language(self):
        plugin = types.SimpleNamespace(get_learner_theme_catalog=lambda request: [
            program(COURSE_A, title="برنامج", title_en="Program A"), program(COURSE_B, title="آخر")])
        titles = [p["title"] for p in self.load(plugin, lang="en").catalog(object())]
        self.assertEqual(titles, ["Program A", "آخر"])

    def test_mandatory_only_when_true(self):
        helpers = self.load()
        self.assertTrue(helpers.is_mandatory({"is_mandatory": True}))
        for value in (None, False, "true", 1):
            self.assertFalse(helpers.is_mandatory({"is_mandatory": value}))
        self.assertFalse(helpers.is_mandatory({}))

    def test_view_fallback_has_the_new_keys(self):
        item = self.load().from_course(Course(COURSE_A))
        self.assertEqual((item["title_en"], item["is_mandatory"]), (None, False))

    def test_goals_are_the_non_blank_learning_outcomes(self):
        helpers = self.load()
        self.assertEqual(helpers.course_goals(types.SimpleNamespace(learning_info=["  a ", "", None, "b"])), ["a", "b"])
        for value in (None, "text", 5):
            self.assertEqual(helpers.course_goals(types.SimpleNamespace(learning_info=value)), [])
        self.assertEqual(helpers.course_goals(object()), [])


class PriceViewTest(HelpersTestCase):
    """Both price paths give an amount and a currency code, so the page draws the riyal sign."""

    def test_plugin_price(self):
        helpers = self.load(lang="ar")
        self.assertEqual(helpers.price_view({"price": Decimal("100.00"), "currency": "sar"}),
                         {"text": "100 ريال", "amount": "100", "currency": "SAR"})
        self.assertEqual(helpers.price_view({"price": None, "currency": None})["text"], "مجانًا")
        self.assertIsNone(helpers.price_view({"price": None}))

    def test_platform_price_string(self):
        helpers = self.load(lang="ar")
        sys.modules["django.conf"].settings.PAID_COURSE_REGISTRATION_CURRENCY = ["sar", "SR"]
        self.assertEqual(helpers.cosmetic_price_view("SR100", "Free"),
                         {"text": "100 ريال", "amount": "100", "currency": "SAR"})
        self.assertEqual(helpers.cosmetic_price_view("Free", "Free")["text"], "مجانًا")
        self.assertEqual(helpers.cosmetic_price_view("USD 5", "Free"), {"text": "USD 5", "amount": "", "currency": ""})
        self.assertIsNone(helpers.cosmetic_price_view("", "Free"))


class EnrolledHomeTest(HelpersTestCase):
    """After a free enrolment the learner goes to the course home in the learning MFE."""

    def test_targets(self):
        helpers = self.load()
        conf = sys.modules["django.conf"].settings
        self.assertEqual(helpers.enrolled_home(COURSE_A, "https://t.example/learning/course/x/home"),
                         "https://t.example/learning/course/x/home")
        self.assertEqual(helpers.enrolled_home(COURSE_A, "javascript:alert(1)"), "/courseware/%s" % COURSE_A)
        conf.LEARNING_MICROFRONTEND_URL = "https://apps.example/learning/"
        self.assertEqual(helpers.enrolled_home(COURSE_A), "https://apps.example/learning/course/%s/home" % COURSE_A)
        conf.LEARNING_MICROFRONTEND_URL = "None"
        self.assertEqual(helpers.enrolled_home(COURSE_A), "/courseware/%s" % COURSE_A)  # an unset setting


class LearnerGuideTest(HelpersTestCase):
    """The trainee guide: a footer/header page entry, served at /p/learner-guide/ from pages_learner_guide."""

    def test_page_entry_becomes_a_site_link(self):
        helpers = self.load()
        links = [{"page": "learner-guide", "link_title": {"ar": "دليل المتدرب"}}, {"page": "faq"}, "junk"]
        self.assertEqual(helpers.with_learner_guide(links)[0]["custom_url"], "/p/learner-guide/")
        self.assertEqual(helpers.with_learner_guide(links)[0]["page"], "external_link")
        self.assertEqual(links[0]["page"], "learner-guide")  # the tenant's entry is not changed
        self.assertEqual(helpers.with_learner_guide(links)[1:], links[1:])
        self.assertEqual(helpers.with_learner_guide(None), [])

    def test_page_key_only_for_the_guide_slug_and_a_saved_page(self):
        self.assertIsNone(self.load().learner_guide_page("learner-guide"))
        helpers = self.load(config={"pages_learner_guide": {"sections": []}})
        self.assertEqual(helpers.learner_guide_page("learner-guide"), "pages_learner_guide")
        self.assertIsNone(helpers.learner_guide_page("other"))


class FeedbackPageTest(qa.ThemeCase):
    """The rendered details page, cards, footer and guide page for the shareresources feedback."""

    def about(self, item, lang="ar", user=qa.ANONYMOUS, config=None, settings=None, course=None, **context):
        plugin = types.SimpleNamespace(get_learner_theme_program=lambda request, course_id: dict(item))
        self.env(config, lang=lang, plugin=plugin, settings=settings)
        values = dict(
            course=course or types.SimpleNamespace(id=COURSE_A, display_name_with_default="برنامج"),
            user=user, registered=False, active_reg_button=True, is_shib_course=False,
            can_enroll=True, invitation_only=False, is_course_full=False, show_courseware_link=False,
            course_target="/", staff_access=False, studio_url=None, is_cosmetic_price_enabled=False,
            course_price=None, ecommerce_checkout=False, ecommerce_checkout_link="", single_paid_mode=None,
            sidebar_html_enabled=False, allow_anonymous=False, course_image_urls={}, pre_requisite_courses=[],
            request=qa.request("/courses/%s/about" % COURSE_A, sections={}),
        )
        values.update(context)
        return self.render("/courseware/course_about.html", **values)

    def test_register_now_only_while_registration_is_open(self):
        cases = {
            "open": ({}, True), "invite_only": ({"invitation_only": True, "can_enroll": False}, False),
            "full": ({"is_course_full": True}, False), "closed": ({}, False), "upcoming": ({"can_enroll": False}, False),
        }
        for status, (context, button) in cases.items():
            with self.subTest(status=status):
                html = self.about(program(COURSE_A, status=status), **context)
                self.assertEqual("سجّل الآن" in html, button)
                self.assertNotIn("is-disabled", html)

    def test_the_invitation_note_shows_in_the_invitation_state_only(self):
        # the reported bug: a closed program that is also invitation-only printed the invitation note
        for status in ("closed", "full"):
            with self.subTest(status=status):
                html = self.about(program(COURSE_A, status=status), invitation_only=True, can_enroll=False)
                self.assertNotIn("fxl-note", html)
                self.assertNotIn("بدعوة", html)
        html = self.about(program(COURSE_A, status="closed"), invitation_only=True, can_enroll=False)
        self.assertEqual(html.count("انتهى التسجيل"), 2)  # page head + details panel
        html = self.about(program(COURSE_A, status="invite_only"), invitation_only=True, can_enroll=False)
        self.assertEqual(html.count('class="fxl-note"'), 1)
        self.assertIn("إذا وصلتك دعوة", html)

    def test_full_reads_registration_closed(self):
        html = self.about(program(COURSE_A, status="open"), is_course_full=True)
        self.assertIn('<span class="fxl-state warn">التسجيل مغلق</span>', html)
        self.assertNotIn("التسجيل متاح", html)

    def test_the_tenant_can_word_the_invitation_note(self):
        identity = {"invitation_note": {"ar": "اطلب الدعوة من مدير الموارد البشرية.", "en": "Ask HR."}}
        for lang, text in (("ar", "اطلب الدعوة من مدير الموارد البشرية."), ("en", "Ask HR.")):
            html = self.about(program(COURSE_A, status="invite_only"), lang, config={"entity_identity": identity},
                              invitation_only=True, can_enroll=False)
            self.assertIn('<p class="fxl-note" role="note">%s</p>' % text, html)

    def test_english_name_mandatory_badge_start_date_and_goals(self):
        item = program(COURSE_A, title="برنامج", title_en="Program A", is_mandatory=True, start_date=PAST)
        course = types.SimpleNamespace(id=COURSE_A, display_name_with_default="برنامج",
                                       learning_info=["Plan a budget", " "])
        html = self.about(item, "en", course=course)
        self.assertIn("<h1>Program A</h1>", html)
        self.assertIn('<meta property="og:title" content="Program A" />', html)
        self.assertIn('<span class="fxl-badge must">Mandatory</span>', html)
        self.assertIn("<span>Start date</span><b>3 Mar 2020</b>", html)
        self.assertIn("<h2>Program goals</h2>", html)
        self.assertIn("<li>Plan a budget</li>", html)
        self.assertEqual(html.count("<li>"), 1)
        html = self.about(item, "ar", course=course)
        self.assertIn("<h1>برنامج</h1>", html)
        self.assertIn("إلزامي", html)
        self.assertIn("أهداف البرنامج", html)
        html = self.about(program(COURSE_A, start_date=UNSET))
        self.assertNotIn("تاريخ البدء", html)
        self.assertNotIn("أهداف البرنامج", html)
        self.assertNotIn("fxl-badge must", html)

    def test_both_price_paths_draw_the_riyal_sign(self):
        settings = {"PAID_COURSE_REGISTRATION_CURRENCY": ["sar", "SR"]}
        for context in ({"is_cosmetic_price_enabled": True, "course_price": "SR100"}, {}):
            with self.subTest(context=context):
                html = self.about(program(COURSE_A, price=Decimal("100.00"), currency="SAR"), settings=settings,
                                  **context)
                fees = html.split("<span>الرسوم</span>")[1].split("</div>")[0]
                self.assertIn('<span class="fxl-price">100 <svg class="fxl-riyal"', fees)
                self.assertIn("ريال سعودي", fees)
                self.assertNotIn("SR100", html)
        html = self.about(program(COURSE_A, price=Decimal("100.00"), currency="SAR"), "en")
        self.assertIn('<span class="fxl-price"><svg class="fxl-riyal"', html)  # sign before the number in English
        self.assertNotIn('d="M12 2v20"', html)  # the dollar icon is gone

    def test_free_enrolment_goes_into_the_course(self):
        item = program(COURSE_A, learning_url="https://t.example/learning/course/%s/home" % COURSE_A)
        html = self.about(item)
        self.assertIn('location.href = "https://t.example/learning/course/%s/home";' % COURSE_A, html)
        html = self.about(program(COURSE_A), settings={"LEARNING_MICROFRONTEND_URL": "https://apps.example/learning"})
        self.assertIn('location.href = "https://apps.example/learning/course/%s/home";' % COURSE_A, html)
        self.assertIn("location.href = xhr.responseText;", html)  # a checkout / track-selection answer is kept

    def test_card(self):
        self.env(lang="en")
        card = self.lookup.get_template("/fx_learner/ui.html").get_def("card")
        html = card.render(program(COURSE_A, title="Program A", learning_mode="blended", is_mandatory=True,
                                   effort_hours=None, has_certificate=False, start_date=PAST, status="closed"))
        badges = re.findall(r'<span class="fxl-badge( must)?">([^<]+)</span>', html)
        self.assertEqual(badges, [("", "Blended"), (" must", "Mandatory")])
        meta = re.findall(r"</svg>([^<]+)</span>", html.split('class="fxl-metarow"')[1].split("</div>")[0])
        self.assertEqual(meta, ["Not specified", "No certificate", "Started 3 Mar 2020"])
        self.assertIn('<span class="fxl-state off">Registration ended</span>', html)

    def test_several_hero_slides_get_arrows_and_a_dot_each(self):
        slides = [{"type": "hero_section_v1", "visible": True, "title": {"ar": t}} for t in ("أ", "ب", "ج")]
        self.env({"pages_home": {"sections": slides}},
                 plugin=types.SimpleNamespace(get_learner_theme_catalog=lambda request: []))
        html = self.render("/index.html", courses=[], show_homepage_promo_video=False)
        self.assertEqual(html.count("data-fxl-dot="), 3)
        self.assertIn("data-fxl-hero-prev", html)
        self.assertIn("data-fxl-hero-next", html)
        self.assertEqual(html.count('class="fxl-slide is-on"'), 1)

    def test_footer_guide_link_stays_in_the_platform(self):
        footer = {"sections": [{"page": "learner-guide", "link_title": {"ar": "دليل المتدرب"}},
                               {"page": "privacy", "link_title": {"ar": "سياسة الخصوصية"}}]}
        self.env({"footer": footer}, lang="en")
        html = self.render("/footer.html", bidi="", include_dependencies=False, footer_css_urls=[])
        self.assertIn('<a href="/p/learner-guide/" >Trainee guide</a>', html)
        self.assertIn('<a href="/privacy" >Privacy policy</a>', html)
        self.assertNotIn("target=", html.split('class="fxl-flinks"')[1].split("</ul>")[0])

    def test_guide_page_renders_from_its_own_key(self):
        http = types.ModuleType("django.http")

        class Http404(Exception):
            pass

        http.Http404 = Http404
        page = {"sections": [{"type": "paragraph_section_v1", "visible": True, "paragraph": {"ar": "خطوات التسجيل"}}]}
        self.env({"pages_learner_guide": page, "custom_pages": []})
        patcher = mock.patch.dict(sys.modules, {"django.http": http})
        patcher.start()
        self.addCleanup(patcher.stop)
        html = self.render("/static_templates/fx_custom_page.html", request=qa.request("/p/learner-guide/"))
        self.assertIn("<h1>دليل المتدرب</h1>", html)
        self.assertIn("خطوات التسجيل", html)
        with self.assertRaises(Http404):
            self.render("/static_templates/fx_custom_page.html", request=qa.request("/p/other/"))


class AccountNameTest(qa.ThemeCase):
    """The header account button: the Arabic name on an Arabic page, else the full name, else «حسابي» (as the
    MFE header); a plugin without `arabic_name` keeps the first-name button."""

    def button(self, menu, lang):
        plugin = types.SimpleNamespace(get_learner_theme_menu=lambda request: dict(menu))
        self.env({}, lang, plugin)
        html = self.render("/header/header.html", online_help_token=None, user=qa.LEARNER, request=qa.request("/"),
                           settings=types.SimpleNamespace(FEATURES={}), combined_login_and_register=False,
                           LANGUAGE_CODE=lang)
        return re.search(r'<span class="nm">([^<]*)</span>', html).group(1), html

    def test_names(self):
        full = {"first_name": "Ali", "full_name": "Ali Example", "arabic_name": "علي المثال", "username": "ali_x"}
        self.assertEqual(self.button(full, "ar")[0], "علي المثال")
        self.assertEqual(self.button(full, "en")[0], "Ali Example")
        self.assertEqual(self.button(dict(full, arabic_name=""), "ar")[0], "Ali Example")
        self.assertEqual(self.button(dict(full, arabic_name=None, full_name=""), "ar")[0], "حسابي")
        self.assertEqual(self.button(dict(full, arabic_name=None, full_name=""), "en")[0], "My account")
        name, html = self.button(full, "ar")
        self.assertIn("<b>علي المثال</b>", html)
        self.assertNotIn("ali_x", html)

    def test_older_plugin_keeps_the_first_name(self):
        menu = {"first_name": "Ali", "full_name": "Ali Example"}
        name, html = self.button(menu, "ar")
        self.assertEqual(name, "Ali")
        self.assertIn("<b>Ali Example</b>", html)


if __name__ == "__main__":
    unittest.main()
