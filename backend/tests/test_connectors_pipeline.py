"""Offline tests for the shared connector architecture and new connectors.

No network access is performed. Every test uses inline HTML/JSON fixtures that
mirror the public DOM/API shapes observed on 2026-12-26, and database tests use
a temporary SQLite file (never ``backend/projectx.db``).

Run from the repository root:

    python -m unittest discover -s backend/tests -v
"""

import asyncio
import copy
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="projectx_connector_tests_"))
os.environ.setdefault("PROJECTX_DB_PATH", str(_TMP_ROOT / "import_placeholder.db"))

import categories  # noqa: E402
import database  # noqa: E402
import migrations  # noqa: E402
import skill_taxonomy  # noqa: E402
from connectors import (  # noqa: E402
    _common,
    connector_dorlancer,
    connector_karkon,
    connector_karlancer,
    connector_lancerify,
    connector_parscoders,
    connector_ponisha,
    connector_rgb,
    connector_termit,
    contracts,
    dedup,
    enrich,
    features,
    normalizer,
    parsing,
    pipeline,
    validation,
)


# ---------------------------------------------------------------------------
# Inline fixtures (minimal DOM/API shapes matching the real public pages)
# ---------------------------------------------------------------------------

RGB_LISTING = """
<article class="rgbf-card rgbf-project-card" data-project-id="101"
         data-cat="translation" data-cat-sub="en" data-budget-min="100000" data-budget-max="600000">
  <div class="rgbf-project-card-body">
    <div class="rgbf-project-cat-chip">ترجمه</div>
    <h3><a href="/projects/test-translation/">ترجمه متن انگلیسی</a></h3>
    <div class="rgbf-project-card-skills">
      <span class="rgbf-chip-sm">ترجمه</span>
      <span class="rgbf-chip-sm">تایپ</span>
      <span class="rgbf-chip-sm rgbf-chip-more">+۲</span>
    </div>
    <p class="rgbf-project-card-excerpt">خلاصه پروژه ترجمه</p>
    <div class="rgbf-budget">۱۰۰٬۰۰۰ تومان تا ۶۰۰٬۰۰۰ تومان</div>
    <div class="rgbf-project-card-nums">
      <span>۱۰۰٬۰۰۰ تا ۶۰۰٬۰۰۰ تومان</span><span>۳ روزه</span><span>۴ پیشنهاد</span><span>۹ روز پیش</span>
    </div>
  </div>
</article>
<a href="/projects/page/2/">2</a>
"""

RGB_DETAIL = """
<h1 class="rgbf-single-title">ترجمه متن انگلیسی کامل</h1>
<div class="rgbf-single-meta-row">
  <span class="rgbf-budget">۱۰۰٬۰۰۰ تومان تا ۶۰۰٬۰۰۰ تومان</span>
  <span>۳ روز مهلت</span><span>۴ پیشنهاد</span><span>۹ روز پیش</span>
</div>
<div class="rgbf-single-desc">توضیحات کامل پروژه برای ترجمه متن انگلیسی.</div>
"""

LANCERIFY_LISTING = """
<div class="card h-100 card-hover">
  <a href="/project/طراحی-تست-20681"><h5>طراحی RFID</h5></a>
  <p class="text-gray-600">خلاصه پروژه طراحی RFID</p>
  <span class="badge">فوری</span>
  <span class="text-muted fs-8">۱۵ ساعت پیش</span>
  <a href="/projects/react"><span>React</span></a>
  <a href="/projects/electronics"><span>الکترونیک</span></a>
  <div><small class="text-muted">بودجه</small><div>10,000,000 تومان</div></div>
  <div><small class="text-muted">مهلت تحویل</small><div>10 روز</div></div>
  <div><small class="text-muted">پیشنهادها</small><div>0 نفر</div></div>
</div>
<div class="card h-100 card-hover">
  <a href="/project/ورود-اطلاعات-20674"><h5>ورود اطلاعات</h5></a>
  <p class="text-gray-600">خلاصه پروژه ورود اطلاعات</p>
  <span class="text-muted fs-8">۲ روز پیش</span>
  <div><small class="text-muted">بودجه</small><div>توافقی</div></div>
  <div><small class="text-muted">مهلت تحویل</small><div>5 روز</div></div>
  <div><small class="text-muted">پیشنهادها</small><div>3 نفر</div></div>
</div>
<a href="/search-projects?pageNumber=5">5</a>
"""

LANCERIFY_DETAIL = """
<div class="card"><div class="card-body"><div>
  <h1>طراحی RFID</h1>
  <span class="badge badge-light-primary">مهندسی و علوم</span>
  <span class="badge">در حال پذیرش پیشنهاد</span>
  <span class="badge">فوری</span>
  <div class="text-muted">ثبت‌شده 15 ساعت پیش</div>
  <span>0 بازدید</span><span>0 پیشنهاد ارسال شده</span>
</div></div></div>
<div class="card"><div class="card-body">
  <div><div class="text-muted">بودجه تعیین‌شده</div><div class="fs-2hx">10,000,000</div><div>تومان</div></div>
  <div class="row">
    <div class="col"><div class="text-muted">مهلت ارسال پیشنهاد</div><div>2 بهمن 1405</div></div>
    <div class="col"><div class="text-muted">دسته‌بندی</div><div>مهندسی و علوم</div></div>
    <div class="col"><div class="text-muted">مدت تحویل</div><div>10 روز</div></div>
    <div class="col"><div class="text-muted">سطح مورد نیاز</div><div>ساده</div></div>
    <div class="col"><div class="text-muted">نوع قرارداد</div><div>ثابت (Fixed)</div></div>
    <div class="col"><div class="text-muted">تعداد پیشنهاد</div><div>0 پیشنهاد</div></div>
  </div>
</div></div>
<div class="card">
  <div class="card-header"><h2>توضیحات پروژه</h2></div>
  <div class="card-body"><p>به دنبال فردی برای طراحی RFID هستیم.</p></div>
</div>
<div class="card">
  <div class="card-header"><h2>الزامات و مهارت‌های مورد نیاز</h2></div>
  <div class="card-body"><div class="col-md-6">
    <div class="fw-bold fs-7 mb-3">مهارت‌های ضروری</div>
    <div><span class="fs-7">برنامه نویسی - programming  (codemastery)</span></div>
    <div><span class="fs-7">الکترونیک (electronicsexpert)</span></div>
  </div></div>
</div>
"""

TERMIT_LISTING = """
<div class="editorial-project-card">
  <div class="editorial-project-top"><span class="opportunity-status">آماده دریافت پیشنهاد</span></div>
  <div class="editorial-project-body">
    <a href="/projects/TRMT-PRJCT-4521826571"><h2>تایپ فارسی</h2></a>
    <small>
      <span>برنامه‌نویسی و توسعه نرم‌افزار</span>
      <span>سطح حرفه‌ای</span>
      <span>مهدی احسانی‌فر</span>
    </small>
    <p class="project-markdown compact">خلاصه پروژه تایپ فارسی</p>
    <div class="editorial-skills"><span>تایپ فارسی</span><span>Word</span></div>
    <div class="editorial-date">۲۷ آذر ۱۴۰۵</div>
  </div>
  <div class="editorial-project-side">
    <div class="editorial-budget"><b>۵٬۰۰۰٬۰۰۰ تا ۱۰٬۰۰۰٬۰۰۰</b><span>تومان</span></div>
    <div class="editorial-facts">
      <span><small>مهلت</small><b>۲ بهمن ۱۴۰۵</b></span>
      <span><small>پیشنهادها</small><b>۱ پیشنهاد</b></span>
    </div>
  </div>
</div>
"""

TERMIT_DETAIL = """
<main class="project-showcase">
  <section class="project-showcase-hero">
    <div class="project-showcase-heading">
      <div><span>برنامه‌نویسی و توسعه نرم‌افزار</span></div>
      <h1>تایپ فارسی</h1>
      <p>مهدی احسانی‌فر</p>
    </div>
    <div class="project-showcase-budget"><small>بودجه پروژه</small><b>۵٬۰۰۰٬۰۰۰ تا ۱۰٬۰۰۰٬۰۰۰</b><span>تومان</span></div>
  </section>
  <section class="project-showcase-facts">
    <span><small>مهلت انجام</small><b>۱۴۰۵/۹/۳۰</b></span>
    <span><small>پیشنهادهای ثبت‌شده</small><b>۱ پیشنهاد</b></span>
    <span><small>مدل پرداخت</small><b>امن و مرحله‌ای</b></span>
  </section>
  <section><h2>توضیحات پروژه</h2><div class="project-markdown">توضیح کامل پروژه تایپ فارسی است.</div></section>
  <section><h2>مهارت‌های موردنیاز</h2><span>تایپ فارسی</span><span>Word</span></section>
</main>
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"JobPosting",
 "datePosted":"2026-12-19T15:21:11.689Z","validThrough":"2027-01-18T15:21:11.689Z",
 "employmentType":"CONTRACTOR","jobLocationType":"TELECOMMUTE",
 "baseSalary":{"@type":"MonetaryAmount","value":{"@type":"QuantitativeValue","unitText":"HOUR"}}}
</script>
"""

KARKON_LISTING = """
<article class="card project-card">
  <div class="card-topline">
    <span class="badge">استخدام تیم</span>
    <span class="verified-label">پرداخت تأییدشده</span>
  </div>
  <h3><a href="https://karkon.me/projects/service-booking-platform-full-team">طراحی و توسعه پلتفرم رزرو</a></h3>
  <p>خلاصه پروژه پلتفرم رزرو</p>
  <div class="tag-list"><span>React</span><span>Laravel</span></div>
  <div class="project-stats">
    <span>۳۵۰٬۰۰۰٬۰۰۰ تومان تا ۵۲۰٬۰۰۰٬۰۰۰ تومان</span>
    <span>۹۰ روز</span>
  </div>
  <div class="card-footer"><span>۲۱ پیشنهاد</span></div>
</article>
"""

KARKON_DETAIL = """
<h1>طراحی و توسعه پلتفرم رزرو</h1>
<div class="detail-subtitle">ثبت‌شده ۵ ماه پیش • ۲۱ پیشنهاد دریافت‌شده</div>
<div class="detail-badges">
  <span class="badge">تیم چندتخصصی</span><span class="badge">پرداخت تأییدشده</span>
</div>
<div class="detail-meta-boxes">
  <span><small>بودجه</small><strong>۳۵۰٬۰۰۰٬۰۰۰ تومان تا ۵۲۰٬۰۰۰٬۰۰۰ تومان</strong></span>
  <span><small>زمان پیشنهادی</small><strong>۹۰ روز</strong></span>
  <span><small>سطح موردنیاز</small><strong>متوسط</strong></span>
  <span><small>نوع همکاری</small><strong>چند نقش هماهنگ</strong></span>
</div>
<div class="content-card">
  <h2>شرح پروژه</h2>
  <div class="rich-content">توضیحات کامل پروژه رزرو خدمات با تیم کامل.</div>
</div>
<section>
  <h2>مهارت‌های موردنیاز</h2>
  <div class="tag-list tags-large"><span>React</span><span>Laravel</span><span>QA</span></div>
</section>
"""

DORLANCER_LISTING_PAYLOAD = {
    "data": [
        {
            "id": 542,
            "title": "طراحی معماری ساختمان مسکونی",
            "priority": None,
            "uploaded_at": "2026-12-26T08:57:21.000000Z",
            "expire_at": "2027-01-10T00:00:00.000000Z",
            "location": "فارس",
            "employment_type": None,
            "description": "<p>توضیحات پروژه معماری</p>",
            "hashtags": ["3ds Max", "معماری"],
            "capacity": 1,
            "proposals_count": 8,
            "remaining_capacity": 1,
        }
    ]
}

DORLANCER_DETAIL_PAYLOAD = {
    "id": 542,
    "title": "طراحی معماری ساختمان مسکونی",
    "slug": "arch-542",
    "ad_code": "DL-542",
    "description": "<p>توضیحات کامل پروژه معماری مسکونی.</p>",
    "budget": None,
    "budget_type": None,
    "duration": "قراردادی",
    "collaborator_type": "remote",
    "status": "approved",
    "published_at": "2026-12-26T08:57:21.000000Z",
    "expires_at": "2027-01-10T00:00:00.000000Z",
    "created_at": "2026-12-26T08:57:21.000000Z",
    "updated_at": "2026-12-26T09:00:00.000000Z",
    "categories": [{"id": 1, "name": "3ds Max"}, {"id": 2, "name": "معماری"}],
    "skills": [],
    "proposals_count": 8,
    "capacity": 1,
    "remaining_capacity": 1,
    "country": "ایران",
    "province": "فارس",
    "city": None,
    "is_urgent": False,
    "views_count": 12,
    "hashtags": ["3ds Max", "معماری"],
}


class _FakeResponse:
    def __init__(self, status_code=200, text="", payload=None, headers=None):
        self.status_code = status_code
        self.text = text
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        if self._payload is not None:
            return self._payload
        return json.loads(self.text)


class _FakeClient:
    """Async client stub recording requested URLs.

    Like a normal public site, ``/robots.txt`` defaults to allow-all unless a
    test routes a specific robots response for that origin.
    """

    def __init__(self, routes=None, default_status=200, default_text=""):
        self.routes = routes or {}
        self.default_status = default_status
        self.default_text = default_text
        self.urls = []

    async def get(self, url):
        self.urls.append(url)
        value = self.routes.get(url)
        if value is None:
            if str(url).endswith("/robots.txt"):
                return _FakeResponse(200, "User-agent: *\nAllow: /\n")
            return _FakeResponse(self.default_status, self.default_text)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, _FakeResponse):
            return value
        if isinstance(value, (dict, list)):
            return _FakeResponse(200, payload=value)
        return _FakeResponse(200, str(value))

    def page_urls(self):
        """Requested document URLs without robots.txt control requests."""
        return [u for u in self.urls if not u.endswith("/robots.txt")]


# ---------------------------------------------------------------------------
# Contract-level unit tests
# ---------------------------------------------------------------------------

class ParsingAndTaxonomyTests(unittest.TestCase):
    def test_price_and_jalali_parsing(self):
        self.assertEqual(parsing.parse_amounts_toman("۱۰۰٬۰۰۰ تومان تا ۶۰۰٬۰۰۰ تومان"), [100000, 600000])
        self.assertEqual(parsing.parse_amounts_toman("5,000,000 ریال"), [500000])
        self.assertEqual(parsing.parse_amounts_toman("۵ میلیون تومان"), [5000000])
        self.assertEqual(parsing.parse_jalali_date("1405/9/30"), "2026-12-21")
        self.assertEqual(parsing.parse_jalali_date("۲ بهمن ۱۴۰۵"), "2027-01-22")
        self.assertEqual(parsing.price_hint_from_text("بودجه توافقی")[0], "negotiable")
        self.assertEqual(parsing.price_hint_from_text("رایگان")[0], "free")

    def test_taxonomy_direct_unknown_and_inferred(self):
        metas = skill_taxonomy.enrich(
            "توسعه با React و Django", "", ["مهارت ناشناخته عجیب", "وردپرس"]
        )
        by_source = {}
        for meta in metas:
            for key in ("canonical_skill_id", "canonical_name", "source_skill_name",
                        "parent_technology", "detection_method", "confidence"):
                self.assertIn(key, meta)
            by_source.setdefault(meta["canonical_name"] or meta["source_skill_name"], meta)
        unknown = by_source["مهارت ناشناخته عجیب"]
        self.assertFalse(unknown["is_known"])
        self.assertIsNone(unknown["canonical_skill_id"])
        self.assertEqual(unknown["detection_method"], "unrecognized_source_tag")
        # Direct tag mapping beats title mention.
        self.assertEqual(by_source["WordPress"]["source"], "tag")
        # Inferred entries only come from deterministic parent_technology links.
        inferred = [m for m in metas if m["source"] == "inferred"]
        self.assertTrue(inferred)
        for meta in inferred:
            self.assertEqual(meta["method"], "framework_implies_parent_technology")
            self.assertIn("parent_technology", meta)
            self.assertTrue(meta["inferred_from"])
            self.assertIn("inferred from", meta["evidence"])
            self.assertFalse(meta["explicit"])
        # A bare language tag must not invent framework dependencies.
        plain = skill_taxonomy.enrich("", "", ["Python"])
        self.assertFalse([m for m in plain if m["source"] == "inferred"])
        # Every legacy search skill still resolves to a taxonomy id.
        for name in ("React", "Python", "WordPress", "UI/UX", "SEO"):
            self.assertIsNotNone(skill_taxonomy.lookup(name))

    def test_inferred_skills_are_not_in_standard_skills_list(self):
        normalized = normalizer.normalize_record("rgb", {
            "title": "پروژه React", "description": "", "url": "https://rgb.ir/projects/1/",
            "skills": ["React"], "price_type_hint": "negotiable", "price_raw": "بودجه توافقی",
            "currency": "IRT",
        })
        self.assertIn("React", normalized["skills"])
        self.assertNotIn("JavaScript", normalized["skills"])
        self.assertTrue(any(m["canonical_name"] == "JavaScript" and m["source"] == "inferred"
                            for m in normalized["skills_meta"]))

    def test_feature_validation_and_display_rules(self):
        valid = features.make_feature("views_count", "12", source="rgb.ir",
                                      extraction_method="header", ftype="integer")
        raw = features.raw_feature("jsonld_unit", "HOUR", source="termit.ir",
                                   extraction_method="jsonld")
        broken = {"name": "x", "type": "integer", "source": "s", "value": "not-a-number",
                  "extraction_method": "m", "validity": "valid"}
        validated = features.validate_features([valid, raw, broken])
        self.assertEqual(validated[0]["value"], 12)
        self.assertEqual(validated[0]["validity"], "valid")
        self.assertEqual(validated[1]["validity"], "unvalidated")
        self.assertEqual(validated[1]["raw_value"], "HOUR")
        self.assertEqual(validated[2]["validity"], "invalid")
        self.assertEqual(validated[2]["raw_value"], "not-a-number")
        displayable = features.displayable_features([valid, raw, broken])
        self.assertEqual([f["name"] for f in displayable], ["views_count"])
        self.assertEqual(features.feature_map(validated), {"views_count": 12})
        for feature in validated:
            for key in ("name", "type", "source", "value", "extraction_method", "validity"):
                self.assertIn(key, feature)

    def test_normalizer_price_canonical_irr_and_legacy_toman(self):
        normalized = normalizer.normalize_record("rgb", {
            "title": "ترجمه", "description": "توضیح", "url": "https://rgb.ir/projects/1/",
            "skills": ["Translation"], "currency": "IRT", "budget_min": 100000,
            "budget_max": 600000, "price_raw": "۱۰۰٬۰۰۰ تومان تا ۶۰۰٬۰۰۰ تومان",
            "proposal_count": 4,
        })
        self.assertEqual(normalized["price_type"], "range")
        self.assertEqual(normalized["currency"], "IRR")
        self.assertEqual(normalized["budget_min"], 1_000_000)
        self.assertEqual(normalized["budget_max"], 6_000_000)
        self.assertEqual(normalized["proposal_count"], 4)
        legacy = normalizer.render_price_legacy(normalized)
        self.assertEqual(legacy["budget_min"], 100000)
        self.assertEqual(legacy["budget_max"], 600000)
        self.assertEqual(legacy["budget_type"], "range")
        self.assertIn("تومان", legacy["budget"])

    def test_normalizer_never_invents_unknown_or_negotiable_prices(self):
        for raw, expected in (
            ({"price_raw": "", "currency": "IRT"}, "unknown"),
            ({"price_raw": "بودجه توافقی", "price_type_hint": "negotiable", "currency": "IRT"}, "negotiable"),
            ({"price_raw": "توافقی", "currency": "IRT"}, "negotiable"),
            ({"price_raw": "رایگان", "currency": "IRT"}, "free"),
        ):
            normalized = normalizer.normalize_record("x", {
                "title": "تست", "url": "https://example.com/p/1", **raw,
            })
            self.assertEqual(normalized["price_type"], expected)
            if expected in ("unknown", "negotiable"):
                self.assertIsNone(normalized["budget_min"])
                self.assertIsNone(normalized["budget_max"])
            if expected == "unknown":
                self.assertFalse(normalized["price_known"])
                self.assertEqual(normalized["currency"], "IRR")
                self.assertEqual(normalized["provenance"]["price"], "unavailable")
            else:
                self.assertTrue(normalized["price_known"])

    def test_completeness_distinguishes_missing_failed_and_uninterpretable(self):
        normalized = normalizer.normalize_record(
            "karkon",
            {
                "title": "پروژه تست", "description": "", "url": "https://karkon.me/projects/x",
                "price_type_hint": "negotiable", "price_raw": "توافقی", "currency": "IRT",
                "_issues": {
                    "deadline": {"status": "uninterpretable", "detail": "متن تاریخ نامفهوم"},
                    "proposal_count": {"status": "extraction_failure", "detail": "detail fetch failed"},
                },
            },
            connector=pipeline.SPECS["karkon"],
        )
        fields = normalized["completeness"]["fields"]
        self.assertEqual(fields["title"]["status"], "available")
        self.assertEqual(fields["price"]["status"], "available")
        self.assertEqual(fields["price"]["provenance"], "direct")
        self.assertEqual(fields["deadline"]["status"], "unparseable")
        self.assertEqual(fields["proposal_count"]["status"], "extraction_failed")
        self.assertEqual(fields["experience_level"]["status"], "site_lacks_data")
        self.assertEqual(fields["description"]["provenance"], "unavailable")
        self.assertEqual(normalized["field_issues"]["deadline"]["status"], "unparseable")
        counts = normalized["completeness"]["counts"]
        self.assertEqual(set(counts), set(contracts.COMPLETENESS_STATUSES))
        self.assertEqual(sum(counts.values()), len(contracts.COMPLETENESS_FIELDS))

    def test_validation_accepts_good_record_and_rejects_invariants(self):
        good = normalizer.normalize_record("rgb", {
            "title": "پروژه معتبر", "description": "توضیح", "url": "https://rgb.ir/projects/1/",
            "skills": ["React"], "currency": "IRT", "budget_min": 100000,
            "budget_max": 200000, "proposal_count": 2,
        })
        self.assertTrue(validation.validate_record(good)["valid"])

        bad_url = copy.deepcopy(good)
        bad_url["url"] = "ftp://example.com/x"
        self.assertFalse(validation.validate_record(bad_url)["valid"])

        bad_price = copy.deepcopy(good)
        bad_price["price_type"] = "unknown"
        bad_price["budget_min"] = 100
        self.assertFalse(validation.validate_record(bad_price)["valid"])

        bad_range = copy.deepcopy(good)
        bad_range["budget_min"] = 5000
        bad_range["budget_max"] = 1000
        self.assertFalse(validation.validate_record(bad_range)["valid"])

        bad_date = copy.deepcopy(good)
        bad_date["posted_at"] = "not-a-date"
        self.assertFalse(validation.validate_record(bad_date)["valid"])

        bad_feature = copy.deepcopy(good)
        bad_feature["features"].append({"name": "x"})
        self.assertFalse(validation.validate_record(bad_feature)["valid"])


# ---------------------------------------------------------------------------
# New connector parser tests
# ---------------------------------------------------------------------------

class ConnectorParserTests(unittest.TestCase):
    def test_rgb_listing_and_detail(self):
        parsed = connector_rgb.parse_listing(RGB_LISTING)
        self.assertEqual(parsed["total_pages"], 2)
        item = parsed["items"][0]
        self.assertEqual(item["source_project_id"], "101")
        self.assertEqual(item["url"], "https://rgb.ir/projects/test-translation/")
        self.assertEqual(item["budget_min"], 100000)
        self.assertEqual(item["budget_max"], 600000)
        self.assertEqual(item["currency"], "IRT")
        self.assertEqual(item["proposal_count"], 4)
        self.assertEqual(item["age_days"], 9)
        self.assertEqual(item["source_category"], "ترجمه")
        self.assertEqual(item["category"], "translation")
        self.assertEqual(item["source_skills"], ["ترجمه", "تایپ"])  # +۲ counter excluded
        names = {f["name"] for f in item["features"]}
        self.assertIn("submission_window_text", names)
        self.assertIn("hidden_skills_count_text", names)

        detail = connector_rgb.parse_detail(RGB_DETAIL, item, item["url"])
        self.assertEqual(detail["description"], "توضیحات کامل پروژه برای ترجمه متن انگلیسی.")
        self.assertEqual(detail["budget_min"], 100000)
        self.assertEqual(detail["proposal_count"], 4)
        self.assertEqual(detail["age_days"], 9)
        self.assertEqual(detail["deadline"] if "deadline" in detail else None, None)

    def test_rgb_negotiable_zero_attributes_are_not_zero_price(self):
        html = RGB_LISTING.replace('data-budget-min="100000" data-budget-max="600000"',
                                   'data-budget-min="0" data-budget-max="0"') \
                          .replace("۱۰۰٬۰۰۰ تومان تا ۶۰۰٬۰۰۰ تومان", "بودجه توافقی")
        item = connector_rgb.parse_listing(html)["items"][0]
        self.assertIsNone(item["budget_min"])
        self.assertIsNone(item["budget_max"])
        self.assertEqual(item["price_type_hint"], "negotiable")

    def test_lancerify_listing_and_detail(self):
        parsed = connector_lancerify.parse_listing(LANCERIFY_LISTING)
        self.assertEqual(parsed["total_pages"], 5)
        self.assertEqual(len(parsed["items"]), 2)
        fixed, negotiable = parsed["items"]
        self.assertEqual(fixed["source_project_id"], "20681")
        self.assertEqual(fixed["budget_min"], 10_000_000)
        self.assertEqual(fixed["budget_max"], 10_000_000)
        self.assertEqual(fixed["duration_days"], 10)
        self.assertEqual(fixed["proposal_count"], 0)
        self.assertEqual(fixed["age_days"], 0)
        self.assertEqual(fixed["source_skills"], ["React", "الکترونیک"])
        self.assertTrue(any(f["name"] == "is_urgent" and f["value"] is True for f in fixed["features"]))
        self.assertEqual(negotiable["price_type_hint"], "negotiable")
        self.assertIsNone(negotiable["budget_min"])
        self.assertEqual(negotiable["proposal_count"], 3)

        detail = connector_lancerify.parse_detail(LANCERIFY_DETAIL, fixed, fixed["url"])
        self.assertEqual(detail["status"], "open")
        self.assertEqual(detail["source_category"], "مهندسی و علوم")
        self.assertEqual(detail["deadline"], "2027-01-22")
        self.assertEqual(detail["duration_days"], 10)
        self.assertEqual(detail["experience_level"], "ساده")
        self.assertEqual(detail["employment_type"], "fixed")
        self.assertEqual(detail["proposal_count"], 0)
        self.assertEqual(detail["description"], "به دنبال فردی برای طراحی RFID هستیم.")
        self.assertEqual(detail["skills"], ["برنامه نویسی - programming", "الکترونیک"])
        # Raw source skill names keep the site's trailing username annotation.
        self.assertIn("(codemastery)", " ".join(detail["source_fields"]["skills_raw"]))

    def test_termit_listing_and_detail_jsonld_unit_is_not_trusted(self):
        parsed = connector_termit.parse_listing(TERMIT_LISTING)
        item = parsed["items"][0]
        self.assertEqual(item["source_project_id"], "TRMT-PRJCT-4521826571")
        self.assertEqual(item["status"], "open")
        self.assertEqual(item["source_category"], "برنامه‌نویسی و توسعه نرم‌افزار")
        self.assertEqual(item["experience_level"], "حرفه‌ای")
        self.assertEqual(item["deadline"], "2027-01-22")
        self.assertEqual(item["posted_at"], "2026-12-18")
        self.assertEqual(item["proposal_count"], 1)
        self.assertEqual(item["budget_min"], 5_000_000)
        self.assertEqual(item["budget_max"], 10_000_000)

        detail = connector_termit.parse_detail(TERMIT_DETAIL, item, item["url"])
        self.assertEqual(detail["description"], "توضیح کامل پروژه تایپ فارسی است.")
        self.assertEqual(detail["employment_type"], "contractor")
        self.assertEqual(detail["work_mode"], "remote")
        self.assertIn("2026-12-19", detail["posted_at"])
        self.assertEqual(detail["skills"], ["تایپ فارسی", "Word"])
        unit_features = [f for f in detail["features"] if f["name"] == "jsonld_salary_unit_text"]
        self.assertEqual(len(unit_features), 1)
        self.assertEqual(unit_features[0]["validity"], "unvalidated")
        self.assertEqual(unit_features[0]["value"], "HOUR")
        normalized = normalizer.normalize_record("termit", _merge_for_test(item, detail),
                                                 connector=pipeline.SPECS["termit"])
        self.assertEqual(normalized["price_type"], "range")
        self.assertEqual(normalized["budget_min"], 50_000_000)  # Toman -> IRR
        self.assertEqual(normalized["price_unit"], "project")
        self.assertEqual(normalized["deadline"], "2026-12-21")  # detail overrides listing

    def test_karkon_listing_and_detail(self):
        parsed = connector_karkon.parse_listing(KARKON_LISTING)
        self.assertEqual(parsed["total_pages"], 1)
        item = parsed["items"][0]
        self.assertEqual(item["source_project_id"], "service-booking-platform-full-team")
        self.assertEqual(item["budget_min"], 350_000_000)
        self.assertEqual(item["budget_max"], 520_000_000)
        self.assertEqual(item["duration_days"], 90)
        self.assertEqual(item["proposal_count"], 21)
        self.assertIsNone(item["age_days"])
        self.assertEqual(item["source_skills"], ["React", "Laravel"])

        detail = connector_karkon.parse_detail(KARKON_DETAIL, item, item["url"])
        self.assertEqual(detail["age_days"], 150)
        self.assertEqual(detail["published_text"], "۵ ماه پیش")
        self.assertEqual(detail["proposal_count"], 21)
        self.assertEqual(detail["duration_days"], 90)
        self.assertEqual(detail["experience_level"], "متوسط")
        self.assertEqual(detail["description"], "توضیحات کامل پروژه رزرو خدمات با تیم کامل.")
        self.assertEqual(detail["skills"], ["React", "Laravel", "QA"])
        self.assertNotIn("posted_at", detail)  # no absolute date is fabricated

    def test_dorlancer_listing_and_detail_keep_price_unknown(self):
        parsed = connector_dorlancer.parse_listing_payload(DORLANCER_LISTING_PAYLOAD)
        item = parsed["items"][0]
        self.assertEqual(item["source_project_id"], "542")
        self.assertEqual(item["url"], "https://dorlancer.ir/projects/542")
        self.assertEqual(item["status"], "open")
        self.assertEqual(item["proposal_count"], 8)
        self.assertEqual(item["posted_at"], "2026-12-26T08:57:21Z")
        self.assertIsNone(item["budget_min"])
        self.assertEqual(item["source_skills"], ["3ds Max", "معماری"])

        detail = connector_dorlancer.parse_detail_payload(DORLANCER_DETAIL_PAYLOAD, item, "detail-url")
        self.assertEqual(detail["description"], "توضیحات کامل پروژه معماری مسکونی.")
        self.assertEqual(detail["duration"], "قراردادی")
        self.assertEqual(detail["long_term"], False)
        self.assertEqual(detail["work_mode"], "remote")
        self.assertEqual(detail["location"], "ایران، فارس")
        self.assertEqual(detail["features"][0]["validity"], "valid")
        merged = _merge_for_test(item, detail)
        normalized = normalizer.normalize_record("dorlancer", merged, connector=pipeline.SPECS["dorlancer"])
        self.assertEqual(normalized["price_type"], "unknown")
        self.assertIsNone(normalized["budget_min"])
        self.assertIsNone(normalized["budget_max"])
        self.assertEqual(normalized["completeness"]["fields"]["price"]["status"], "site_lacks_data")
        self.assertEqual(normalized["provenance"]["price"], "unavailable")

        # A non-null but unlabeled API budget must stay uninterpretable, not numeric.
        weird = dict(DORLANCER_DETAIL_PAYLOAD, budget=5000000, budget_type="unclear")
        weird_detail = connector_dorlancer.parse_detail_payload(weird, item, "detail-url")
        self.assertEqual(weird_detail["_issues"]["price"]["status"], "uninterpretable")
        raw_feature = [f for f in weird_detail["features"] if f["name"] == "source_budget_raw"][0]
        self.assertEqual(raw_feature["validity"], "unvalidated")
        normalized_weird = normalizer.normalize_record("dorlancer", _merge_for_test(item, weird_detail),
                                                       connector=pipeline.SPECS["dorlancer"])
        self.assertEqual(normalized_weird["price_type"], "unknown")
        self.assertIsNone(normalized_weird["budget_min"])
        self.assertEqual(normalized_weird["completeness"]["fields"]["price"]["status"], "unparseable")

    def test_dorlancer_bad_or_mismatched_payload_is_isolated(self):
        self.assertEqual(connector_dorlancer.parse_listing_payload({"data": []})["items"], [])
        self.assertEqual(connector_dorlancer.parse_listing_payload(None)["items"], [])
        item = connector_dorlancer.parse_listing_payload(DORLANCER_LISTING_PAYLOAD)["items"][0]
        self.assertIsNone(connector_dorlancer.parse_detail_payload(
            dict(DORLANCER_DETAIL_PAYLOAD, id=999), item, "detail-url"))
        self.assertIsNone(connector_dorlancer.parse_detail_payload("not a dict", item, "detail-url"))


def _merge_for_test(item, detail):
    import copy
    merged = copy.deepcopy(item)
    enrich.merge_detail(merged, detail)
    return merged


# ---------------------------------------------------------------------------
# Robots / endpoint policy tests using fake clients
# ---------------------------------------------------------------------------

class ConnectorFetchPolicyTests(unittest.TestCase):
    def test_rgb_uses_path_pagination_never_query_pages(self):
        client = _FakeClient(routes={"https://rgb.ir/projects/": RGB_LISTING}, default_text="<html></html>")
        items, error = asyncio.run(connector_rgb.fetch_projects(
            limit=10, max_days=100, max_pages=3, client=client, delay=0, detail_limit=0))
        self.assertEqual(len(items), 1)
        pages = client.page_urls()
        self.assertEqual(pages[:2], [
            "https://rgb.ir/projects/", "https://rgb.ir/projects/page/2/",
        ])
        self.assertTrue(all("?" not in url for url in pages))
        self.assertIn("https://rgb.ir/robots.txt", client.urls)

    def test_karkon_only_fetches_canonical_page(self):
        client = _FakeClient(routes={"https://karkon.me/projects": KARKON_LISTING})
        items, _ = asyncio.run(connector_karkon.fetch_projects(
            limit=10, max_days=100, max_pages=5, client=client, delay=0, detail_limit=0))
        self.assertEqual(len(items), 1)
        self.assertEqual(client.page_urls(), ["https://karkon.me/projects"])

    def test_parscoders_never_requests_query_pagination(self):
        client = _FakeClient(default_text="<html><body>no cards</body></html>")
        asyncio.run(connector_parscoders.fetch_projects(
            limit=10, max_days=21, max_pages=5, client=client, delay=0))
        self.assertEqual(client.page_urls(), ["https://parscoders.com/project"])
        self.assertTrue(all("?" not in url for url in client.page_urls()))

    def test_termit_and_lancerify_query_pagination_allowed(self):
        client = _FakeClient(default_text="<html><body>empty</body></html>")
        asyncio.run(connector_termit.fetch_projects(
            limit=10, max_days=21, max_pages=2, client=client, delay=0, detail_limit=0))
        self.assertEqual(client.page_urls()[0], "https://termit.ir/projects")
        asyncio.run(connector_lancerify.fetch_projects(
            limit=10, max_days=21, max_pages=2, client=client, delay=0, detail_limit=0))
        self.assertIn("https://lancerify.com/search-projects", client.page_urls())

    def test_detail_enrichment_failure_is_isolated_per_item(self):
        calls = []

        async def parse_detail(text, item, url):
            calls.append(url)
            return {"description": "توضیح کامل از صفحه جزئیات"}

        client = _FakeClient(routes={
            "https://example.com/bad": RuntimeError("network down"),
            "https://example.com/good": "<html>ok</html>",
        })
        items = [
            {"url": "https://example.com/bad", "description": "خلاصه"},
            {"url": "https://example.com/good", "description": "خلاصه"},
        ]
        notes, stats = asyncio.run(enrich.enrich_items(
            items, client=client, detail_url=lambda i: i["url"], parse_detail=parse_detail,
            max_items=10, concurrency=2, delay=0, detail_required_fields=("description",),
        ))
        self.assertEqual(stats["detail_fetched"], 1)
        self.assertEqual(stats["detail_failed"], 1)
        self.assertTrue(notes)
        self.assertEqual(calls, ["https://example.com/good"])
        self.assertEqual(items[0]["_issues"]["description"]["status"], "extraction_failed")
        self.assertEqual(items[1]["description"], "توضیح کامل از صفحه جزئیات")
        # The failed item still normalizes and classifies description as an extraction failure.
        normalized = normalizer.normalize_record("rgb", items[0], connector=pipeline.SPECS["rgb"])
        self.assertEqual(normalized["completeness"]["fields"]["description"]["status"], "extraction_failed")


# ---------------------------------------------------------------------------
# Pipeline / persistence / dedup tests on a temporary database
# ---------------------------------------------------------------------------

class _TempDBTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="projectx_conn_"))
        self.db_path = self.tmp / "test.db"
        self.patcher = mock.patch.object(database, "DB_PATH", self.db_path)
        self.patcher.start()
        database.init_db()
        self.conn = database.get_connection()

    def tearDown(self):
        try:
            self.conn.close()
        finally:
            self.patcher.stop()
            shutil.rmtree(self.tmp, ignore_errors=True)

    def _raw_rgb(self, pid="r1", title="پروژه تست یکسان", description="توضیح کامل پروژه تست",
                 **overrides):
        raw = {
            "source": "rgb", "source_project_id": pid, "title": title,
            "description": description, "url": f"https://rgb.ir/projects/{pid}/",
            "skills": ["React"], "currency": "IRT", "budget_min": 100000,
            "budget_max": 600000, "price_raw": "۱۰۰٬۰۰۰ تومان تا ۶۰۰٬۰۰۰ تومان",
            "proposal_count": 4, "age_days": 2,
        }
        raw.update(overrides)
        return raw


class PipelinePersistenceTests(_TempDBTestCase):
    def test_registry_lists_implemented_and_unimplemented_sources(self):
        rows = {row["source"]: row for row in pipeline.list_sources(self.conn)}
        for key in ("ponisha", "karlancer", "parscoders", "rgb", "lancerify", "termit", "karkon", "dorlancer"):
            self.assertTrue(rows[key]["implemented"])
            self.assertTrue(rows[key]["enabled"])
        for key in ("parsfl", "freelanceprj", "teamlancer", "progetto", "seemerce", "anjammidam", "telegram_channels"):
            self.assertFalse(rows[key]["implemented"])
            self.assertFalse(rows[key]["enabled"])
        self.assertEqual(rows["parsfl"]["status"], "duplicate")
        self.assertEqual(rows["teamlancer"]["status"], "blocked")
        self.assertEqual(set(pipeline.CONNECTORS().keys()), set(pipeline.CONNECTOR_KEYS))

    def test_enable_disable_roundtrip_never_deletes_data(self):
        self.assertTrue(pipeline.set_enabled(self.conn, "rgb", False))
        self.assertNotIn("rgb", pipeline.enabled_sources(self.conn))
        processed = pipeline.process_items(self.conn, "rgb", [self._raw_rgb()])
        self.assertEqual(processed["result"]["items_new"], 1)
        self.assertTrue(pipeline.set_enabled(self.conn, "rgb", True))
        self.assertIn("rgb", pipeline.enabled_sources(self.conn))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities WHERE source='rgb'").fetchone()[0], 1)
        self.assertFalse(pipeline.set_enabled(self.conn, "teamlancer", True))
        self.assertFalse(pipeline.set_enabled(self.conn, "does_not_exist", True))

    def test_full_pipeline_persists_canonical_and_raw_data(self):
        processed = pipeline.process_items(self.conn, "rgb", [self._raw_rgb()])
        result = processed["result"]
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["items_found"], 1)
        self.assertEqual(result["items_new"], 1)
        row = self.conn.execute("SELECT * FROM opportunities WHERE source='rgb'").fetchone()
        self.assertEqual(row["source_project_id"], "r1")
        self.assertEqual(row["validation_status"], "valid")
        self.assertEqual(row["normalized_schema_version"], contracts.NORMALIZED_SCHEMA_VERSION)
        # Canonical IRR columns vs legacy Toman compatibility columns.
        self.assertEqual(row["price_min_irr"], 1_000_000)
        self.assertEqual(row["price_max_irr"], 6_000_000)
        self.assertEqual(row["price_type"], "range")
        self.assertEqual(row["currency"], "IRR")
        self.assertEqual(row["budget_min"], 100000)
        self.assertEqual(row["budget_max"], 600000)
        self.assertEqual(row["budget_type"], "range")
        self.assertEqual(row["proposal_count"], 4)
        self.assertEqual(row["source_status"], "unknown")
        self.assertEqual(json.loads(row["canonical_skills_json"])[0], "React")
        self.assertEqual(json.loads(row["source_skills_json"]), ["React"])
        completeness = json.loads(row["completeness_json"])
        self.assertEqual(completeness["fields"]["title"]["status"], "available")
        self.assertEqual(completeness["fields"]["price"]["status"], "available")
        self.assertTrue(json.loads(row["provenance_json"])["price"] in contracts.PROVENANCE_VALUES)
        self.assertTrue(row["dedup_fingerprint"])
        self.assertIsNotNone(row["raw_item_id"])

        raw = self.conn.execute("SELECT * FROM raw_opportunities WHERE id=?", (row["raw_item_id"],)).fetchone()
        self.assertEqual(raw["parse_status"], "normalized")
        self.assertEqual(raw["opportunity_id"], row["id"])
        raw_payload = json.loads(raw["raw_json"])
        self.assertEqual(raw_payload["source_project_id"], "r1")
        self.assertEqual(raw_payload["budget_min"], 100000)  # source units kept, not overwritten

    def test_repeat_run_updates_same_row_and_in_run_duplicates_are_skipped(self):
        first = pipeline.process_items(self.conn, "rgb", [self._raw_rgb(), self._raw_rgb()])
        self.assertEqual(first["result"]["items_new"], 1)
        self.assertEqual(first["result"]["items_skipped"], 1)  # duplicate within the same run
        row = self.conn.execute("SELECT * FROM opportunities WHERE source='rgb'").fetchone()
        first_seen = row["first_seen_at"]
        first_hash = row["content_hash"]

        # Identical payload again: updated count stays, content hash unchanged.
        second = pipeline.process_items(self.conn, "rgb", [self._raw_rgb()])
        self.assertEqual(second["result"]["items_new"], 0)
        self.assertEqual(second["result"]["items_updated"], 1)
        self.assertEqual(second["stats"]["seen"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 1)

        # Changed payload updates the same row in place (no hard delete / new row).
        third = pipeline.process_items(self.conn, "rgb", [self._raw_rgb(title="پروژه تست با عنوان تازه")])
        self.assertEqual(third["stats"]["updated"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 1)
        updated = self.conn.execute("SELECT * FROM opportunities WHERE source='rgb'").fetchone()
        self.assertEqual(updated["id"], row["id"])
        self.assertEqual(updated["title"], "پروژه تست با عنوان تازه")
        self.assertEqual(updated["first_seen_at"], first_seen)
        self.assertNotEqual(updated["content_hash"], first_hash)
        raw_count = self.conn.execute("SELECT COUNT(*) FROM raw_opportunities").fetchone()[0]
        self.assertGreaterEqual(raw_count, 2)  # every distinct raw payload kept for reprocessing

    def test_cross_source_duplicate_is_linked_never_deleted(self):
        pipeline.process_items(self.conn, "rgb", [self._raw_rgb(pid="orig")])
        other = self._raw_rgb(pid="other-source")
        other.update({
            "source": "lancerify", "url": "https://lancerify.com/project/test-99",
            "currency": "IRT", "budget_min": 200000, "budget_max": 200000,
        })
        processed = pipeline.process_items(self.conn, "lancerify", [other])
        self.assertEqual(processed["result"]["items_new"], 1)
        self.assertEqual(processed["result"]["items_duplicate"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 2)
        links = self.conn.execute("SELECT * FROM opportunity_duplicate_links").fetchall()
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["duplicate_source"], "lancerify")
        self.assertEqual(links[0]["primary_source"], "rgb")
        primary = self.conn.execute("SELECT id FROM opportunities WHERE source='rgb'").fetchone()[0]
        duplicate = self.conn.execute("SELECT id FROM opportunities WHERE source='lancerify'").fetchone()[0]
        self.assertEqual(links[0]["primary_opportunity_id"], primary)
        self.assertEqual(links[0]["duplicate_opportunity_id"], duplicate)
        self.assertEqual(dedup.duplicate_summary(self.conn)["links"], 1)

    def test_invalid_item_is_rejected_but_raw_payload_is_preserved(self):
        bad = self._raw_rgb(pid="bad")
        bad["title"] = ""
        bad["url"] = "not-a-url"
        good = self._raw_rgb(pid="good")
        processed = pipeline.process_items(self.conn, "rgb", [bad, good])
        self.assertEqual(processed["result"]["items_new"], 1)
        self.assertEqual(processed["result"]["items_failed"], 1)
        self.assertEqual(processed["result"]["status"], "warning")
        self.assertIn("validation", processed["result"]["error"])
        rows = self.conn.execute("SELECT * FROM raw_opportunities WHERE source='rgb' ORDER BY id").fetchall()
        self.assertEqual(len(rows), 2)
        bad_raw = [r for r in rows if r["external_id"] == "bad"][0]
        self.assertEqual(bad_raw["parse_status"], "validation_failed")
        self.assertIn("missing required field: title", bad_raw["error"])
        self.assertEqual(json.loads(bad_raw["raw_json"])["url"], "not-a-url")
        self.assertIsNone(bad_raw["opportunity_id"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 1)

    def test_item_exception_is_isolated_and_remaining_items_persist(self):
        original = pipeline.normalizer.normalize_record

        def flaky(source, raw_item, connector=None):
            if raw_item.get("source_project_id") == "boom":
                raise RuntimeError("parser exploded")
            return original(source, raw_item, connector=connector)

        items = [self._raw_rgb(pid="before"), self._raw_rgb(pid="boom"), self._raw_rgb(pid="after")]
        with mock.patch.object(pipeline.normalizer, "normalize_record", side_effect=flaky):
            processed = pipeline.process_items(self.conn, "rgb", items)
        self.assertEqual(processed["stats"]["new"], 2)
        self.assertEqual(processed["stats"]["failed"], 1)
        ids = {r[0] for r in self.conn.execute("SELECT source_project_id FROM opportunities").fetchall()}
        self.assertEqual(ids, {"before", "after"})
        errored = self.conn.execute(
            "SELECT * FROM raw_opportunities WHERE external_id='boom'").fetchone()
        self.assertEqual(errored["parse_status"], "error")
        self.assertIn("parser exploded", errored["error"])

    def test_reprocess_uses_stored_raw_after_parser_fix(self):
        bad = self._raw_rgb(pid="reproc")
        bad["title"] = "عنوان قدیمی"
        pipeline.process_items(self.conn, "rgb", [bad])
        # Simulate a later parser fix stored in the raw row without network access.
        raw_row = self.conn.execute("SELECT * FROM raw_opportunities WHERE external_id='reproc'").fetchone()
        payload = json.loads(raw_row["raw_json"])
        payload["title"] = "عنوان اصلاح‌شده"
        self.conn.execute("UPDATE raw_opportunities SET raw_json=? WHERE id=?",
                          (json.dumps(payload, ensure_ascii=False), raw_row["id"]))
        self.conn.commit()
        stats = pipeline.reprocess_raw(self.conn, source="rgb", limit=10)
        self.assertEqual(stats["updated"], 1)
        row = self.conn.execute("SELECT title FROM opportunities WHERE source='rgb'").fetchone()
        self.assertEqual(row["title"], "عنوان اصلاح‌شده")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM raw_opportunities").fetchone()[0], 1)

    def test_run_records_stats_and_source_status(self):
        conn = self.conn
        started = __import__("time").monotonic()
        result = pipeline.process_items(conn, "rgb", [self._raw_rgb()])["result"]
        run_id = pipeline.record_run(conn, "rgb", result, started=started, trigger="test")
        self.assertGreater(run_id, 0)
        run = conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone()
        self.assertEqual(run["source"], "rgb")
        self.assertEqual(run["items_found"], 1)
        self.assertEqual(run["items_new"], 1)
        self.assertEqual(run["trigger"], "test")
        self.assertIsNotNone(run["duration_ms"])
        self.assertIsNotNone(run["finished_at"])
        self.assertTrue(json.loads(run["run_stats_json"])["raw_saved"] == 1)
        source = conn.execute("SELECT * FROM connector_sources WHERE source='rgb'").fetchone()
        self.assertEqual(source["last_status"], "success")
        self.assertIsNotNone(source["last_run_at"])

    def test_async_run_source_and_disabled_source(self):
        client = _FakeClient(routes={"https://rgb.ir/projects/": RGB_LISTING},
                             default_text="<html></html>")
        result = asyncio.run(pipeline.run_source(
            "rgb", limit=5, max_days=100, max_pages=1, trigger="test",
            client=client, delay=0, detail_limit=0))
        self.assertEqual(result["source"], "rgb")
        self.assertEqual(result["items_found"], 1)
        self.assertEqual(result["items_new"], 1)
        self.assertTrue(result["run_id"] > 0)
        row = self.conn.execute("SELECT * FROM opportunities WHERE source='rgb'").fetchone()
        self.assertEqual(row["price_min_irr"], 1_000_000)  # 100,000 Toman * 10
        self.assertEqual(row["budget_min"], 100000)
        self.assertEqual(row["source_project_id"], "101")
        # Disabled source is rejected by run_collectors and leaves data untouched.
        pipeline.set_enabled(self.conn, "rgb", False)
        with self.assertRaises(PermissionError):
            asyncio.run(pipeline.run_collectors("rgb", limit=1))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 1)

    def test_legacy_store_item_wrapper_keeps_return_values(self):
        import main
        raw = self._raw_rgb(pid="legacy-1")
        self.assertEqual(main._store_item(self.conn, "rgb", raw), "new")
        self.assertEqual(main._store_item(self.conn, "rgb", raw), "seen")
        changed = dict(raw, title="عنوان تغییر یافته")
        self.assertEqual(main._store_item(self.conn, "rgb", changed), "updated")
        self.assertEqual(main._store_item(self.conn, "rgb", {"title": "", "url": ""}), "skipped")
        self.assertEqual(main._store_item(self.conn, "rgb", {"source_project_id": "bad", "title": "x", "url": "ftp://x"}), "skipped")

    def test_legacy_connectors_feed_shared_pipeline(self):
        demo = connector_ponisha.get_demo_projects()
        processed = pipeline.process_items(self.conn, "ponisha", demo[:2], fetch_error="")
        self.assertEqual(processed["result"]["items_new"], 2)
        rows = self.conn.execute(
            "SELECT source_project_id, price_type, price_min_irr, price_max_irr, budget_min, budget_max, skills, skills_meta_json "
            "FROM opportunities WHERE source='ponisha' ORDER BY id"
        ).fetchall()
        first = rows[0]
        # Demo URL has no explicit external id -> stable URL-derived id.
        self.assertEqual(first["source_project_id"], "demo-101")
        # 15,000,000 Toman in legacy text -> 150,000,000 IRR canonical.
        self.assertEqual(first["price_type"], "fixed")
        self.assertEqual(first["price_min_irr"], 150_000_000)
        self.assertEqual(first["budget_min"], 15_000_000)
        self.assertIn("React", json.loads(first["skills"]))
        meta = json.loads(first["skills_meta_json"])
        self.assertTrue(any(m["canonical_name"] == "React" for m in meta))

        # Karlancer-style raw item without budget bounds stays unknown, proposals stay None.
        kl_raw = {
            "source": "karlancer", "source_project_id": "/projects/test-abc123",
            "title": "پروژه کارلنسر", "description": "توضیح پروژه", "url": "https://www.karlancer.com/projects/test-abc123",
            "skills": ["Python"], "proposal_count": None, "age_days": 1,
            "published_text": "۱ روز پیش", "budget": "نامشخص", "budget_min": None,
            "budget_max": None, "budget_type": "unknown",
        }
        pipeline.process_items(self.conn, "karlancer", [kl_raw])
        kl = self.conn.execute("SELECT * FROM opportunities WHERE source='karlancer'").fetchone()
        self.assertEqual(kl["price_type"], "unknown")
        self.assertIsNone(kl["price_min_irr"])
        self.assertIsNone(kl["proposal_count"])
        completeness = json.loads(kl["completeness_json"])
        self.assertEqual(completeness["fields"]["proposal_count"]["status"], "site_lacks_data")
        self.assertEqual(completeness["fields"]["proposal_count"]["provenance"], "unavailable")

    def test_seed_does_not_override_enabled_flag(self):
        pipeline.set_enabled(self.conn, "termit", False)
        pipeline.ensure_sources(self.conn)  # restart-like reseed
        row = self.conn.execute("SELECT enabled FROM connector_sources WHERE source='termit'").fetchone()
        self.assertEqual(row["enabled"], 0)


# ---------------------------------------------------------------------------
# Phase 2: raw provenance, detail completeness and later-run backfill
# ---------------------------------------------------------------------------


class Phase2CompletenessTests(unittest.TestCase):
    def _normalize_with_detail(self, detail: dict, **overrides):
        raw = {
            "source": "rgb", "source_project_id": "phase2", "title": "پروژه تست",
            "description": "", "url": "https://rgb.ir/projects/phase2/",
            "skills": ["React"], "currency": "IRT", "budget_min": 100000,
            "budget_max": 200000, "price_raw": "۱۰۰٬۰۰۰ تا ۲۰۰٬۰۰۰ تومان",
            "_detail": {
                "url": "https://rgb.ir/projects/phase2/",
                "required_fields": ["description"],
                "parser": "rgb_project_detail_v1",
                **detail,
            },
        }
        raw.update(overrides)
        return normalizer.normalize_record("rgb", raw, connector=pipeline.SPECS["rgb"])

    def test_completeness_distinguishes_detail_pending_failed_unparseable_and_missing(self):
        fields = {
            "detail_not_fetched": self._normalize_with_detail({"status": "detail_not_fetched"}),
            "detail_not_fetched_due_to_limit": self._normalize_with_detail(
                {"status": "detail_not_fetched_due_to_limit"}),
            "extraction_failed": self._normalize_with_detail(
                {"status": "extraction_failed", "error": "HTTP 404"}),
            "unparseable": self._normalize_with_detail({"status": "unparseable"}),
            "available": self._normalize_with_detail({"status": "available"}),
        }
        self.assertEqual(
            fields["detail_not_fetched"]["completeness"]["fields"]["description"]["status"],
            "detail_not_fetched",
        )
        self.assertEqual(
            fields["detail_not_fetched_due_to_limit"]["completeness"]["fields"]["description"]["status"],
            "detail_not_fetched_due_to_limit",
        )
        failed_entry = fields["extraction_failed"]["completeness"]["fields"]["description"]
        self.assertEqual(failed_entry["status"], "extraction_failed")
        self.assertIn("HTTP 404", failed_entry["detail"])
        self.assertEqual(
            fields["unparseable"]["completeness"]["fields"]["description"]["status"],
            "unparseable",
        )
        # A successfully fetched detail page that genuinely has no description.
        self.assertEqual(
            fields["available"]["completeness"]["fields"]["description"]["status"],
            "site_lacks_data",
        )
        for normalized in fields.values():
            counts = normalized["completeness"]["counts"]
            self.assertEqual(set(counts), set(contracts.COMPLETENESS_STATUSES))
            self.assertEqual(sum(counts.values()), len(contracts.COMPLETENESS_FIELDS))
            self.assertEqual(counts["available"], 5)  # title + url + category + skills + price

    def test_legacy_issue_and_detail_statuses_are_canonicalized(self):
        normalized = self._normalize_with_detail(
            {"status": "present", "required_fields": ["description"]},
            description="",
            _issues={
                "deadline": {"status": "uninterpretable", "detail": "bad date"},
                "proposal_count": {"status": "extraction_failure", "detail": "detail failed"},
                "price": {"status": "present"},
            },
        )
        fields = normalized["completeness"]["fields"]
        self.assertEqual(fields["price"]["status"], "available")
        self.assertEqual(fields["deadline"]["status"], "unparseable")
        self.assertEqual(fields["proposal_count"]["status"], "extraction_failed")
        self.assertEqual(fields["description"]["status"], "site_lacks_data")
        self.assertEqual(fields["price"]["provenance"], "unavailable")
        self.assertEqual(normalized["field_issues"]["deadline"]["status"], "unparseable")
        self.assertEqual(normalized["field_issues"]["proposal_count"]["status"], "extraction_failed")

    def test_validation_accepts_canonical_and_legacy_completeness_but_rejects_mismatch(self):
        good = self._normalize_with_detail(
            {"status": "available"}, description="توضیح کامل از صفحه جزئیات"
        )
        self.assertTrue(validation.validate_record(good)["valid"])
        canonical = contracts.canonicalize_completeness(good["completeness"])
        self.assertEqual(canonical["counts"], good["completeness"]["counts"])
        self.assertEqual(canonical["fields"], good["completeness"]["fields"])

        legacy = copy.deepcopy(good)
        reverse_alias = {
            "available": "present",
            "extraction_failed": "extraction_failure",
            "unparseable": "uninterpretable",
        }
        legacy_counts = {}
        for entry in legacy["completeness"]["fields"].values():
            entry["status"] = reverse_alias.get(entry["status"], entry["status"])
            legacy_counts[entry["status"]] = legacy_counts.get(entry["status"], 0) + 1
        legacy["completeness"]["counts"] = legacy_counts
        result = validation.validate_record(legacy)
        self.assertTrue(result["valid"], result["errors"])

        bad_counts = copy.deepcopy(good)
        bad_counts["completeness"]["counts"]["available"] += 1
        self.assertFalse(validation.validate_record(bad_counts)["valid"])

        bad_status = copy.deepcopy(good)
        next(iter(bad_status["completeness"]["fields"].values()))["status"] = "made_up"
        self.assertFalse(validation.validate_record(bad_status)["valid"])

    def test_rgb_detail_limit_marks_skipped_pending_and_preserves_raw_response(self):
        _common.clear_robots_cache()
        listing = """
        <article class="rgbf-project-card" data-project-id="201" data-cat="translation">
          <h3><a href="/projects/phase2-one/">پروژه اول</a></h3>
          <p class="rgbf-project-card-excerpt">خلاصه اول</p>
          <div class="rgbf-budget">بودجه توافقی</div>
        </article>
        <article class="rgbf-project-card" data-project-id="202" data-cat="translation">
          <h3><a href="/projects/phase2-two/">پروژه دوم</a></h3>
          <div class="rgbf-budget">بودجه توافقی</div>
        </article>
        """
        client = _FakeClient(routes={
            "https://rgb.ir/projects/": listing,
            "https://rgb.ir/projects/phase2-one/": RGB_DETAIL,
        })
        try:
            items, error = asyncio.run(connector_rgb.fetch_projects(
                limit=10, max_days=100, max_pages=1, client=client, delay=0,
                detail_limit=1,
            ))
        finally:
            _common.clear_robots_cache()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["_detail"], {
            "status": "available",
            "url": "https://rgb.ir/projects/phase2-one/",
            "required_fields": ["description"],
            "parser": connector_rgb.DETAIL_PARSER,
        })
        self.assertEqual(items[0]["raw_data"]["detail_response_text"], RGB_DETAIL)
        self.assertEqual(items[0]["source_fields"]["detail_parser"], connector_rgb.DETAIL_PARSER)
        self.assertEqual(items[1]["_detail"]["status"], "detail_not_fetched_due_to_limit")
        self.assertEqual(
            items[1]["_detail"]["required_fields"], ["description"]
        )
        self.assertNotIn("parser", items[1]["_detail"])
        self.assertNotIn("detail_response_text", items[1]["raw_data"])
        self.assertNotIn("https://rgb.ir/projects/phase2-two/", client.urls)
        self.assertEqual(items.stats["detail_fetched"], 1)
        self.assertEqual(items.stats["detail_skipped"], 1)

    def test_detail_http_failure_preserves_response_and_isolates_item(self):
        _common.clear_robots_cache()
        origin = "https://phase2-enrich.example"
        client = _FakeClient(routes={
            origin + "/bad": _FakeResponse(404, "missing detail body"),
            origin + "/good": "<html>good detail</html>",
        })

        async def parse_detail(text, item, url):
            if "good" in url:
                return {"description": "توضیح کامل"}
            return {"description": "unused"}

        items = [
            {"url": origin + "/bad", "description": "خلاصه"},
            {"url": origin + "/good", "description": "خلاصه"},
        ]
        try:
            notes, stats = asyncio.run(enrich.enrich_items(
                items, client=client, detail_url=lambda i: i["url"],
                parse_detail=parse_detail, max_items=10, concurrency=2,
                delay=0, detail_required_fields=("description",),
            ))
        finally:
            _common.clear_robots_cache()
        self.assertEqual(stats["detail_failed"], 1)
        self.assertEqual(stats["detail_fetched"], 1)
        self.assertTrue(notes)
        bad = items[0]
        self.assertEqual(bad["_detail"]["status"], "extraction_failed")
        self.assertIn("HTTP 404", bad["_detail"]["error"])
        self.assertNotIn("parser", bad["_detail"])
        self.assertNotIn("detail_parser", bad["raw_data"])
        self.assertEqual(bad["raw_data"]["detail_response_text"], "missing detail body")
        self.assertEqual(bad["raw_data"]["detail_url"], origin + "/bad")
        self.assertEqual(bad["_issues"]["description"]["status"], "extraction_failed")
        self.assertEqual(items[1]["description"], "توضیح کامل")
        self.assertEqual(items[1]["_detail"]["status"], "available")
        self.assertEqual(items[1]["_detail"]["parser"], "parse_detail")

    def test_parser_exception_and_unparseable_record_the_executed_parser(self):
        _common.clear_robots_cache()
        origin = "https://phase2-parser.example"
        client = _FakeClient(routes={
            origin + "/ok": "<html>ok</html>",
            origin + "/none": "<html>cannot parse</html>",
            origin + "/boom": "<html>explodes</html>",
        })

        def parse_detail(text, item, url):
            if url.endswith("/none"):
                return None
            if url.endswith("/boom"):
                raise ValueError("parser bug")
            return {"description": "توضیح کامل"}

        items = [
            {"url": origin + "/ok", "description": "خلاصه"},
            {"url": origin + "/none", "description": "خلاصه"},
            {"url": origin + "/boom", "description": "خلاصه"},
        ]
        try:
            _, stats = asyncio.run(enrich.enrich_items(
                items, client=client, detail_url=lambda i: i["url"],
                parse_detail=parse_detail, max_items=10, concurrency=1,
                delay=0, detail_required_fields=("description",),
            ))
        finally:
            _common.clear_robots_cache()
        self.assertEqual(stats["detail_fetched"], 1)
        self.assertEqual(stats["detail_unparseable"], 1)
        self.assertEqual(stats["detail_failed"], 1)
        self.assertEqual([item["_detail"]["status"] for item in items], [
            "available", "unparseable", "extraction_failed",
        ])
        self.assertEqual([item["_detail"]["parser"] for item in items],
                         ["parse_detail", "parse_detail", "parse_detail"])
        self.assertEqual([item["raw_data"]["detail_parser"] for item in items],
                         ["parse_detail", "parse_detail", "parse_detail"])

    def test_dorlancer_uses_shared_detail_enrichment_and_metadata(self):
        _common.clear_robots_cache()
        detail_text = json.dumps(DORLANCER_DETAIL_PAYLOAD, ensure_ascii=False)
        client = _FakeClient(routes={
            connector_dorlancer.LISTING_API: json.dumps(DORLANCER_LISTING_PAYLOAD),
            connector_dorlancer.DETAIL_API.format(id=542): detail_text,
        })
        try:
            items, error = asyncio.run(connector_dorlancer.fetch_projects(
                limit=10, max_days=100, client=client, delay=0, detail_limit=5,
            ))
        finally:
            _common.clear_robots_cache()
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["_detail"]["status"], "available")
        self.assertEqual(item["_detail"]["parser"], connector_dorlancer.DETAIL_PARSER)
        self.assertEqual(
            item["_detail"]["url"],
            connector_dorlancer.DETAIL_API.format(id=542),
        )
        self.assertEqual(item["raw_data"]["detail_response_text"], detail_text)
        self.assertEqual(item["duration"], "قراردادی")
        self.assertEqual(item["description"], "توضیحات کامل پروژه معماری مسکونی.")
        self.assertEqual(items.stats["detail_fetched"], 1)
        self.assertEqual(error, "")


class Phase2RawAndBackfillTests(_TempDBTestCase):
    def _pending_rgb(self, pid: str, title: str, *, status: str = "detail_not_fetched_due_to_limit"):
        raw = self._raw_rgb(pid=pid, title=title, description="")
        raw["raw_data"] = {
            "parser": "rgb_project_cards_v1",
            "listing_url": "https://rgb.ir/projects/",
            "card_text": title,
        }
        raw["_detail"] = {
            "status": status,
            "url": raw["url"],
            "required_fields": ["description"],
        }
        return raw

    def _raw_rows(self, source: str = "rgb"):
        return self.conn.execute(
            "SELECT * FROM raw_opportunities WHERE source=? ORDER BY id", (source,)
        ).fetchall()

    def test_raw_storage_records_parser_fetch_metadata_without_rewriting_payload(self):
        raw = self._pending_rgb("meta1", "پروژه متادیتا")
        processed = pipeline.process_items(self.conn, "rgb", [raw])
        self.assertEqual(processed["result"]["items_new"], 1)
        row = self._raw_rows()[0]
        self.assertEqual(row["parser_version"], "rgb_project_cards_v1")
        self.assertIsNone(row["detail_parser_version"])
        self.assertEqual(row["detail_status"], "detail_not_fetched_due_to_limit")
        self.assertIsNotNone(row["fetched_at"])
        self.assertIsNone(row["detail_fetched_at"])
        stored = json.loads(row["raw_json"])
        self.assertEqual(stored["_detail"]["status"], "detail_not_fetched_due_to_limit")
        self.assertEqual(stored["raw_data"]["parser"], "rgb_project_cards_v1")
        original_raw_json = row["raw_json"]
        original_raw_hash = row["raw_hash"]
        opportunity = self.conn.execute("SELECT * FROM opportunities WHERE source='rgb'").fetchone()
        completeness = json.loads(opportunity["completeness_json"])
        self.assertEqual(
            completeness["fields"]["description"]["status"],
            "detail_not_fetched_due_to_limit",
        )

        # Reprocessing does not rewrite the original raw JSON/hash.
        pipeline.reprocess_raw(self.conn, source="rgb", limit=10)
        after = self._raw_rows()[0]
        self.assertEqual(after["raw_json"], original_raw_json)
        self.assertEqual(after["raw_hash"], original_raw_hash)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 1
        )

        # A later raw version (with detail data) creates a new immutable raw row
        # and updates the same opportunity rather than duplicating it.
        updated = copy.deepcopy(raw)
        updated["description"] = "توضیح کامل از صفحه جزئیات"
        updated["_detail"]["status"] = "available"
        updated["raw_data"]["detail_response_text"] = "<html>detail payload</html>"
        updated["raw_data"]["detail_parser"] = "rgb_project_detail_v1"
        second = pipeline.process_items(self.conn, "rgb", [updated])
        self.assertEqual(second["stats"]["updated"], 1)
        rows = self._raw_rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["id"], row["id"])
        self.assertEqual(rows[0]["raw_json"], original_raw_json)
        self.assertEqual(rows[0]["raw_hash"], original_raw_hash)
        self.assertEqual(rows[1]["detail_status"], "available")
        self.assertIsNotNone(rows[1]["detail_fetched_at"])
        self.assertEqual(
            json.loads(rows[1]["raw_json"])["raw_data"]["detail_response_text"],
            "<html>detail payload</html>",
        )
        updated_opp = self.conn.execute(
            "SELECT * FROM opportunities WHERE id=?", (opportunity["id"],)
        ).fetchone()
        self.assertEqual(updated_opp["raw_item_id"], rows[1]["id"])
        self.assertEqual(
            json.loads(updated_opp["completeness_json"])["fields"]["description"]["status"],
            "available",
        )
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 1
        )

    def test_detail_parser_version_only_tracks_parsers_that_executed(self):
        items = []
        for pid, status, detail_parser, raw_parser in (
            ("pending-p", "detail_not_fetched", "expected_v9", ""),
            ("fetch-fail", "extraction_failed", "expected_v9", ""),
            ("parser-run", "unparseable", "rgb_project_detail_v1", "rgb_project_detail_v1"),
            ("parser-boom", "extraction_failed", "rgb_project_detail_v1", "rgb_project_detail_v1"),
        ):
            raw = self._raw_rgb(pid=pid, title=f"پروژه {pid}", description="")
            raw["raw_data"] = {"parser": "rgb_project_cards_v1"}
            if raw_parser:
                raw["raw_data"]["detail_parser"] = raw_parser
            raw["_detail"] = {
                "status": status, "url": raw["url"],
                "required_fields": ["description"], "parser": detail_parser,
            }
            items.append(raw)
        pipeline.process_items(self.conn, "rgb", items)
        rows = {row["external_id"]: row for row in self._raw_rows()}
        self.assertEqual(len(rows), 4)
        self.assertIsNone(rows["pending-p"]["detail_parser_version"])
        self.assertIsNone(rows["fetch-fail"]["detail_parser_version"])
        self.assertEqual(rows["parser-run"]["detail_parser_version"], "rgb_project_detail_v1")
        self.assertEqual(rows["parser-boom"]["detail_parser_version"], "rgb_project_detail_v1")

    def test_reprocess_backfills_v4_metadata_without_touching_legacy_raw_json(self):
        legacy = self._raw_rgb(pid="legacy-meta")
        legacy["raw_data"] = {"parser": "legacy_cards_v0", "card_text": "legacy raw"}
        legacy_json = json.dumps(legacy, ensure_ascii=False, sort_keys=True)
        cur = self.conn.execute(
            "INSERT INTO raw_opportunities(source, external_id, url, raw_key, raw_hash, raw_json) "
            "VALUES(?,?,?,?,?,?)",
            ("rgb", "legacy-meta", legacy["url"], "legacy-raw-key", "legacy-hash", legacy_json),
        )
        legacy_id = cur.lastrowid
        self.conn.commit()
        stats = pipeline.reprocess_raw(self.conn, source="rgb", limit=10)
        self.assertEqual(stats["new"], 1)
        row = self.conn.execute(
            "SELECT * FROM raw_opportunities WHERE id=?", (legacy_id,)
        ).fetchone()
        self.assertEqual(row["raw_json"], legacy_json)
        self.assertEqual(row["parser_version"], "legacy_cards_v0")
        self.assertIsNone(row["detail_parser_version"])
        self.assertIsNotNone(row["fetched_at"])
        self.assertEqual(row["detail_status"], "detail_not_fetched")
        self.assertIsNone(row["detail_fetched_at"])
        self.assertIsNotNone(row["opportunity_id"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 1)

    def test_legacy_raw_rows_infer_detail_state_and_backfill_only_pending(self):
        legacy_ok = self._raw_rgb(pid="legacy-ok", description="شرح کامل قدیمی")
        legacy_ok["url"] = "https://rgb.ir/projects/legacy-ok/"
        legacy_ok["raw_data"] = {"parser": "rgb_project_cards_v1", "card_text": "legacy ok"}
        legacy_ok["source_fields"] = {
            "detail_url": legacy_ok["url"], "detail_parser": "rgb_project_detail_v1",
        }
        legacy_pending = self._raw_rgb(pid="legacy-pending", description="")
        legacy_pending["url"] = "https://rgb.ir/projects/legacy-pending/"
        legacy_pending["raw_data"] = {"parser": "rgb_project_cards_v1", "card_text": "legacy pending"}
        legacy_failed = self._raw_rgb(pid="legacy-failed", description="")
        legacy_failed["url"] = "https://rgb.ir/projects/legacy-failed/"
        legacy_failed["raw_data"] = {"parser": "rgb_project_cards_v1", "card_text": "legacy failed"}
        legacy_failed["source_fields"] = {
            "detail_error": "HTTP 500 legacy", "detail_url": legacy_failed["url"],
        }

        legacy_rows = {}
        for raw_item in (legacy_ok, legacy_pending, legacy_failed):
            raw_json = json.dumps(raw_item, ensure_ascii=False, sort_keys=True)
            cur = self.conn.execute(
                "INSERT INTO raw_opportunities(source, external_id, url, raw_key, raw_hash, raw_json) "
                "VALUES(?,?,?,?,?,?)",
                ("rgb", raw_item["source_project_id"], raw_item["url"],
                 f"legacy-key-{raw_item['source_project_id']}",
                 f"legacy-hash-{raw_item['source_project_id']}", raw_json),
            )
            legacy_rows[raw_item["source_project_id"]] = (cur.lastrowid, raw_json)
        self.conn.commit()

        stats = pipeline.reprocess_raw(self.conn, source="rgb", limit=10)
        self.assertEqual(stats["new"], 3)
        by_ext = {row["external_id"]: row for row in self._raw_rows()}
        self.assertEqual(set(by_ext), {"legacy-ok", "legacy-pending", "legacy-failed"})
        self.assertEqual(by_ext["legacy-ok"]["detail_status"], "available")
        self.assertEqual(by_ext["legacy-ok"]["detail_parser_version"], "rgb_project_detail_v1")
        self.assertIsNotNone(by_ext["legacy-ok"]["fetched_at"])
        self.assertIsNotNone(by_ext["legacy-ok"]["detail_fetched_at"])
        self.assertEqual(by_ext["legacy-pending"]["detail_status"], "detail_not_fetched")
        self.assertIsNone(by_ext["legacy-pending"]["detail_parser_version"])
        self.assertIsNone(by_ext["legacy-pending"]["detail_fetched_at"])
        self.assertEqual(by_ext["legacy-failed"]["detail_status"], "extraction_failed")
        self.assertIsNone(by_ext["legacy-failed"]["detail_parser_version"])
        self.assertIsNotNone(by_ext["legacy-failed"]["detail_fetched_at"])
        for pid, (rid, raw_json) in legacy_rows.items():
            stored = self.conn.execute(
                "SELECT raw_json FROM raw_opportunities WHERE id=?", (rid,)
            ).fetchone()["raw_json"]
            self.assertEqual(stored, raw_json)

        opps = {
            row["source_project_id"]: row
            for row in self.conn.execute("SELECT * FROM opportunities WHERE source='rgb'")
        }
        self.assertEqual(set(opps), {"legacy-ok", "legacy-pending", "legacy-failed"})
        self.assertEqual(
            json.loads(opps["legacy-pending"]["completeness_json"])["fields"]["description"]["status"],
            "detail_not_fetched",
        )
        failed_desc = json.loads(opps["legacy-failed"]["completeness_json"])["fields"]["description"]
        self.assertEqual(failed_desc["status"], "extraction_failed")
        self.assertIn("HTTP 500 legacy", failed_desc.get("detail", ""))

        client = _FakeClient(routes={
            "https://rgb.ir/projects/legacy-pending/": RGB_DETAIL,
            "https://rgb.ir/projects/legacy-failed/": RGB_DETAIL,
        })
        _common.clear_robots_cache()
        try:
            backfill, error = asyncio.run(pipeline.backfill_pending_details(
                self.conn, "rgb", budget=10, client=client, delay=0,
            ))
        finally:
            _common.clear_robots_cache()
        self.assertEqual(error, "")
        self.assertEqual(backfill["detail_backfill_candidates"], 2)
        self.assertEqual(backfill["detail_backfill_attempted"], 2)
        self.assertEqual(backfill["detail_backfill_fetched"], 2)
        self.assertNotIn("https://rgb.ir/projects/legacy-ok/", client.urls)
        self.assertEqual(len(self._raw_rows()), 5)  # 3 legacy + 2 new detail versions
        updated = {
            row["source_project_id"]: row
            for row in self.conn.execute("SELECT * FROM opportunities WHERE source='rgb'")
        }
        self.assertEqual(set(updated), {"legacy-ok", "legacy-pending", "legacy-failed"})
        for pid in ("legacy-pending", "legacy-failed"):
            opp = updated[pid]
            self.assertEqual(opp["id"], opps[pid]["id"])
            self.assertEqual(opp["description"], "توضیحات کامل پروژه برای ترجمه متن انگلیسی.")
            self.assertEqual(
                json.loads(opp["completeness_json"])["fields"]["description"]["status"],
                "available",
            )
            new_raw = self.conn.execute(
                "SELECT * FROM raw_opportunities WHERE id=?", (opp["raw_item_id"],)
            ).fetchone()
            self.assertEqual(new_raw["detail_status"], "available")
            self.assertEqual(new_raw["detail_parser_version"], "rgb_project_detail_v1")
            self.assertIn("detail_response_text", json.loads(new_raw["raw_json"])["raw_data"])
        # Legacy raw rows remain untouched even after backfill supersedes them.
        for pid, (rid, raw_json) in legacy_rows.items():
            stored = self.conn.execute(
                "SELECT raw_json FROM raw_opportunities WHERE id=?", (rid,)
            ).fetchone()["raw_json"]
            self.assertEqual(stored, raw_json)
        pending_after = self.conn.execute(
            "SELECT detail_status, detail_parser_version FROM raw_opportunities WHERE id=?",
            (legacy_rows["legacy-pending"][0],),
        ).fetchone()
        self.assertEqual(pending_after["detail_status"], "detail_not_fetched")
        self.assertIsNone(pending_after["detail_parser_version"])

    def test_backfill_isolates_failure_retries_later_and_never_duplicates(self):
        pipeline.process_items(self.conn, "rgb", [
            self._pending_rgb("good", "پروژه سالم"),
            self._pending_rgb("bad", "پروژه خراب"),
        ])
        old_rows = {r["external_id"]: r for r in self._raw_rows()}
        old_raw_json = {key: row["raw_json"] for key, row in old_rows.items()}
        opportunities_before = {
            row["source_project_id"]: dict(row)
            for row in self.conn.execute("SELECT * FROM opportunities WHERE source='rgb'")
        }
        self.assertEqual(len(opportunities_before), 2)

        good_url = "https://rgb.ir/projects/good/"
        bad_url = "https://rgb.ir/projects/bad/"
        client = _FakeClient(routes={
            good_url: RGB_DETAIL,
            bad_url: _FakeResponse(404, "missing detail body"),
        })
        _common.clear_robots_cache()
        try:
            stats, error = asyncio.run(pipeline.backfill_pending_details(
                self.conn, "rgb", budget=2, client=client, delay=0,
            ))
        finally:
            _common.clear_robots_cache()
        self.assertEqual(stats["detail_backfill_candidates"], 2)
        self.assertEqual(stats["detail_backfill_attempted"], 2)
        self.assertEqual(stats["detail_backfill_fetched"], 1)
        self.assertEqual(stats["detail_backfill_failed"], 1)
        self.assertEqual(stats["detail_backfill_persisted"], 2)
        self.assertEqual(stats["detail_backfill_errors"], 0)
        self.assertIn("جزئیات", error)

        rows = self._raw_rows()
        self.assertEqual(len(rows), 4)
        by_id = {r["id"]: r for r in rows}
        for key, old in old_rows.items():
            self.assertEqual(by_id[old["id"]]["raw_json"], old_raw_json[key])
            self.assertEqual(by_id[old["id"]]["detail_status"], "detail_not_fetched_due_to_limit")
        opportunities = {
            row["source_project_id"]: row
            for row in self.conn.execute("SELECT * FROM opportunities WHERE source='rgb'")
        }
        self.assertEqual(set(opportunities), {"good", "bad"})
        self.assertEqual(opportunities["good"]["id"], opportunities_before["good"]["id"])
        self.assertEqual(opportunities["bad"]["id"], opportunities_before["bad"]["id"])

        good_opp = opportunities["good"]
        self.assertEqual(good_opp["description"], "توضیحات کامل پروژه برای ترجمه متن انگلیسی.")
        self.assertEqual(
            json.loads(good_opp["completeness_json"])["fields"]["description"]["status"],
            "available",
        )
        good_raw = by_id[good_opp["raw_item_id"]]
        self.assertNotEqual(good_raw["id"], old_rows["good"]["id"])
        self.assertEqual(good_raw["detail_status"], "available")
        self.assertEqual(good_raw["detail_parser_version"], "rgb_project_detail_v1")
        self.assertIsNotNone(good_raw["detail_fetched_at"])
        good_payload = json.loads(good_raw["raw_json"])
        self.assertEqual(good_payload["raw_data"]["detail_response_text"], RGB_DETAIL)
        self.assertEqual(good_payload["source_fields"]["detail_parser"], "rgb_project_detail_v1")

        bad_opp = opportunities["bad"]
        self.assertEqual(bad_opp["title"], "پروژه خراب")  # listing data preserved
        self.assertEqual(
            json.loads(bad_opp["completeness_json"])["fields"]["description"]["status"],
            "extraction_failed",
        )
        bad_raw = by_id[bad_opp["raw_item_id"]]
        self.assertEqual(bad_raw["detail_status"], "extraction_failed")
        self.assertIsNone(bad_raw["detail_parser_version"])
        self.assertIsNotNone(bad_raw["detail_fetched_at"])
        bad_payload = json.loads(bad_raw["raw_json"])
        self.assertEqual(bad_payload["raw_data"]["detail_response_text"], "missing detail body")
        self.assertIn("HTTP 404", bad_payload["_detail"]["error"])

        # A later run retries only the latest failed row; the old superseded
        # pending row for the successful project is not fetched again.
        retry_client = _FakeClient(routes={bad_url: RGB_DETAIL})
        _common.clear_robots_cache()
        try:
            retry_stats, retry_error = asyncio.run(pipeline.backfill_pending_details(
                self.conn, "rgb", budget=2, client=retry_client, delay=0,
            ))
        finally:
            _common.clear_robots_cache()
        self.assertEqual(retry_stats["detail_backfill_candidates"], 1)
        self.assertEqual(retry_stats["detail_backfill_attempted"], 1)
        self.assertEqual(retry_stats["detail_backfill_fetched"], 1)
        self.assertEqual(retry_error, "")
        self.assertNotIn(good_url, retry_client.urls)
        self.assertEqual(len(self._raw_rows()), 5)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 2
        )
        bad_after = self.conn.execute(
            "SELECT * FROM opportunities WHERE source='rgb' AND source_project_id='bad'"
        ).fetchone()
        self.assertEqual(bad_after["id"], opportunities_before["bad"]["id"])
        self.assertEqual(bad_after["description"], "توضیحات کامل پروژه برای ترجمه متن انگلیسی.")
        self.assertEqual(
            json.loads(bad_after["completeness_json"])["fields"]["description"]["status"],
            "available",
        )

    def test_run_source_snapshots_backfill_and_shares_detail_budget(self):
        # First run: the only item is beyond detail_limit=0 and stays pending.
        client1 = _FakeClient(routes={"https://rgb.ir/projects/": RGB_LISTING})
        _common.clear_robots_cache()
        try:
            first = asyncio.run(pipeline.run_source(
                "rgb", limit=5, max_days=100, max_pages=1,
                client=client1, delay=0, detail_limit=0,
            ))
        finally:
            _common.clear_robots_cache()
        self.assertEqual(first["items_new"], 1)
        self.assertEqual(first["stats"]["detail_skipped"], 1)
        opp101 = self.conn.execute(
            "SELECT * FROM opportunities WHERE source='rgb' AND source_project_id='101'"
        ).fetchone()
        old_raw = self._raw_rows()[0]
        old_raw_json = old_raw["raw_json"]
        self.assertEqual(old_raw["detail_status"], "detail_not_fetched_due_to_limit")

        # Second run: listing has a new item 102 (its detail must not be fetched
        # or backfilled in this same run). The single detail-budget unit goes to
        # the snapshot backfill of item 101 captured before fresh fetching.
        new_listing = """
        <article class="rgbf-project-card" data-project-id="102" data-cat="translation">
          <h3><a href="/projects/phase2-new/">پروژه تازه</a></h3>
          <div class="rgbf-budget">بودجه توافقی</div>
        </article>
        """
        client2 = _FakeClient(routes={
            "https://rgb.ir/projects/": new_listing,
            "https://rgb.ir/projects/test-translation/": RGB_DETAIL,
        })
        _common.clear_robots_cache()
        try:
            second = asyncio.run(pipeline.run_source(
                "rgb", limit=5, max_days=100, max_pages=1,
                client=client2, delay=0, detail_limit=1,
            ))
        finally:
            _common.clear_robots_cache()
        self.assertTrue(second["run_id"] > 0)
        self.assertEqual(second["items_found"], 1)
        self.assertEqual(second["items_new"], 1)
        self.assertEqual(second["stats"]["detail_backfill_candidates"], 1)
        self.assertEqual(second["stats"]["detail_backfill_attempted"], 1)
        self.assertEqual(second["stats"]["detail_backfill_fetched"], 1)
        self.assertEqual(second["stats"]["detail_skipped"], 1)
        self.assertEqual(second["stats"]["detail_fetched"], 0)
        self.assertIn("https://rgb.ir/projects/test-translation/", client2.urls)
        self.assertNotIn("https://rgb.ir/projects/phase2-new/", client2.urls)

        rows = self._raw_rows()
        self.assertEqual(len(rows), 3)
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(by_id[old_raw["id"]]["raw_json"], old_raw_json)
        opp101_after = self.conn.execute(
            "SELECT * FROM opportunities WHERE source='rgb' AND source_project_id='101'"
        ).fetchone()
        self.assertEqual(opp101_after["id"], opp101["id"])
        self.assertEqual(opp101_after["description"], "توضیحات کامل پروژه برای ترجمه متن انگلیسی.")
        self.assertEqual(
            json.loads(opp101_after["completeness_json"])["fields"]["description"]["status"],
            "available",
        )
        self.assertEqual(by_id[opp101_after["raw_item_id"]]["detail_status"], "available")
        opp102 = self.conn.execute(
            "SELECT * FROM opportunities WHERE source='rgb' AND source_project_id='102'"
        ).fetchone()
        self.assertEqual(
            json.loads(opp102["completeness_json"])["fields"]["description"]["status"],
            "detail_not_fetched_due_to_limit",
        )
        raw102 = by_id[opp102["raw_item_id"]]
        self.assertEqual(raw102["detail_status"], "detail_not_fetched_due_to_limit")
        self.assertEqual(raw102["parser_version"], connector_rgb.PARSER)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 2
        )


# ---------------------------------------------------------------------------
# Migration v3 tests
# ---------------------------------------------------------------------------

class MigrationV3Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="projectx_mig_"))
        self.db_path = self.tmp / "mig.db"
        self.patcher = mock.patch.object(database, "DB_PATH", self.db_path)
        self.patcher.start()
        database.init_db()
        self.conn = database.get_connection()

    def tearDown(self):
        try:
            self.conn.close()
        finally:
            self.patcher.stop()
            shutil.rmtree(self.tmp, ignore_errors=True)

    def _columns(self, table):
        return {row[1] for row in self.conn.execute(f"PRAGMA table_info({table})")}

    def _tables(self):
        return {row[0] for row in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def test_v3_and_v4_are_latest_and_fresh_db_has_columns_tables_indexes(self):
        self.assertIn(3, migrations.applied_versions(self.conn))
        self.assertIn(4, migrations.applied_versions(self.conn))
        self.assertIn(5, migrations.applied_versions(self.conn))
        self.assertEqual(migrations.apply_pending(self.conn), [])
        cols = self._columns("opportunities")
        for name in ("price_type", "price_min_irr", "price_max_irr", "currency", "price_unit",
                     "price_raw", "canonical_skills_json", "features_json", "provenance_json",
                     "completeness_json", "validation_status", "dedup_fingerprint", "raw_item_id"):
            self.assertIn(name, cols)
        # Legacy Toman columns are preserved for UI/API compatibility.
        for name in ("budget_min", "budget_max", "budget_type"):
            self.assertIn(name, cols)
        run_cols = self._columns("agent_runs")
        for name in ("items_failed", "items_duplicate", "items_skipped", "pages_fetched",
                     "run_stats_json", "duration_ms", "finished_at", "trigger",
                     "started_at", "heartbeat_at", "stop_reason", "parameters_json", "worker_id"):
            self.assertIn(name, run_cols)
        tables = self._tables()
        for name in ("raw_opportunities", "connector_sources", "opportunity_duplicate_links",
                     "connector_run_leases", "connector_schedules"):
            self.assertIn(name, tables)
        indexes = {row[0] for row in self.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertIn("idx_opportunities_dedup_fingerprint", indexes)
        self.assertIn("idx_raw_opportunities_source", indexes)
        self.assertIn("idx_raw_opportunities_detail_status", indexes)
        for name in ("idx_agent_runs_source_created_at",
                     "idx_agent_runs_source_status_created_at",
                     "idx_agent_runs_created_at",
                     "idx_connector_schedules_due"):
            self.assertIn(name, indexes)
        raw_cols = self._columns("raw_opportunities")
        for name in ("parser_version", "detail_parser_version", "detail_status",
                     "fetched_at", "detail_fetched_at"):
            self.assertIn(name, raw_cols)
        detail_parser_col = next(
            row for row in self.conn.execute("PRAGMA table_info(raw_opportunities)")
            if row[1] == "detail_parser_version"
        )
        self.assertEqual(detail_parser_col[3], 0)  # nullable for not-fetched/not-run parsers

    def test_v4_upgrade_and_down_preserve_existing_raw_payload(self):
        raw_json = json.dumps({"source_project_id": "raw-1", "title": "خام"}, ensure_ascii=False)
        cur = self.conn.execute(
            "INSERT INTO raw_opportunities(source, external_id, url, raw_key, raw_hash, raw_json, "
            "parser_version, detail_parser_version, detail_status, fetched_at, detail_fetched_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            ("rgb", "raw-1", "https://rgb.ir/projects/raw-1/", "raw-key-v4", "raw-hash-v4",
             raw_json, "rgb_project_cards_v1", "rgb_project_detail_v1", "available",
             "2026-12-26T10:00:00Z", "2026-12-26T10:01:00Z"),
        )
        raw_id = cur.lastrowid
        self.conn.commit()

        undone = migrations.rollback_to(self.conn, 3)
        self.conn.commit()
        self.assertEqual(undone, [5, 4])
        self.assertEqual(migrations.applied_versions(self.conn), [1, 2, 3])
        self.assertNotIn("detail_status", self._columns("raw_opportunities"))
        row_down = self.conn.execute(
            "SELECT raw_json FROM raw_opportunities WHERE id=?", (raw_id,)
        ).fetchone()
        self.assertEqual(row_down["raw_json"], raw_json)
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM raw_opportunities").fetchone()[0], 1
        )

        applied = migrations.apply_pending(self.conn)
        self.conn.commit()
        self.assertEqual(applied, [4, 5])
        row_up = self.conn.execute(
            "SELECT * FROM raw_opportunities WHERE id=?", (raw_id,)
        ).fetchone()
        self.assertEqual(row_up["raw_json"], raw_json)
        self.assertEqual(row_up["detail_status"], "")
        self.assertIsNone(row_up["fetched_at"])
        indexes = {row[0] for row in self.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertIn("idx_raw_opportunities_detail_status", indexes)

    def test_v3_upgrade_from_v2_preserves_rows_and_down_is_reversible(self):
        # Move the test DB back to schema v2, then insert legacy rows as the
        # real (pre-v3) database has them.
        self.conn.commit()
        undone = migrations.rollback_to(self.conn, 2)
        self.conn.commit()
        self.assertEqual(undone, [5, 4, 3])
        self.assertEqual(migrations.applied_versions(self.conn), [1, 2])
        self.assertNotIn("raw_opportunities", self._tables())
        self.assertNotIn("price_type", self._columns("opportunities"))

        cur = self.conn.execute(
            "INSERT INTO opportunities(source, source_project_id, title, description, url, skills, budget, "
            "budget_min, budget_max, budget_type, proposal_count, content_hash) "
            "VALUES('ponisha', 'https://ponisha.ir/project/1', 'پروژه قدیمی', 'توضیح', "
            "'https://ponisha.ir/project/1', '[\"React\"]', '۱۵٬۰۰۰٬۰۰۰ تومان', 15000000, 15000000, "
            "'fixed', 7, 'hash-1')"
        )
        legacy_id = cur.lastrowid
        self.conn.execute(
            "INSERT INTO agent_runs(source, status, items_found, items_new, items_updated, error_message) "
            "VALUES('ponisha', 'success', 10, 2, 3, '')"
        )
        self.conn.commit()
        legacy_cols = ("source", "source_project_id", "title", "description", "url", "skills",
                       "budget", "budget_min", "budget_max", "budget_type", "proposal_count", "content_hash")
        before_row = dict(zip(legacy_cols, self.conn.execute(
            "SELECT " + ",".join(legacy_cols) + " FROM opportunities WHERE id=?", (legacy_id,)).fetchone()))
        before_runs = self.conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0]

        applied = migrations.apply_pending(self.conn)
        self.conn.commit()
        self.assertEqual(applied, [3, 4, 5])
        row = dict(self.conn.execute("SELECT * FROM opportunities WHERE id=?", (legacy_id,)).fetchone())
        for key, value in before_row.items():
            self.assertEqual(row[key], value)  # legacy data untouched
        # Defaults on existing rows: canonical fields stay unknown/legacy, nothing fabricated.
        self.assertEqual(row["validation_status"], "legacy")
        self.assertEqual(row["price_type"], "unknown")
        self.assertEqual(row["currency"], "IRR")
        self.assertIsNone(row["price_min_irr"])
        self.assertIsNone(row["price_max_irr"])
        self.assertEqual(json.loads(row["features_json"]), [])
        self.assertEqual(json.loads(row["completeness_json"]), {})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0], before_runs)
        run = self.conn.execute("SELECT * FROM agent_runs ORDER BY id LIMIT 1").fetchone()
        self.assertEqual(run["items_failed"], 0)
        self.assertEqual(run["trigger"], "manual")

        # Down migrations drop only v3/v4/v5 objects; v2 auth schema and data survive.
        undone = migrations.rollback_to(self.conn, 2)
        self.conn.commit()
        self.assertEqual(undone, [5, 4, 3])
        self.assertEqual(migrations.applied_versions(self.conn), [1, 2])
        self.assertNotIn("raw_opportunities", self._tables())
        self.assertNotIn("opportunity_duplicate_links", self._tables())
        self.assertNotIn("connector_sources", self._tables())
        self.assertNotIn("price_type", self._columns("opportunities"))
        self.assertNotIn("items_failed", self._columns("agent_runs"))
        self.assertIn("email_verified_at", self._columns("users"))
        self.assertIn("auth_otps", self._tables())
        after_down = dict(self.conn.execute("SELECT * FROM opportunities WHERE id=?", (legacy_id,)).fetchone())
        for key, value in before_row.items():
            self.assertEqual(after_down[key], value)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0], before_runs)

        # Re-applying is idempotent from the data perspective.
        self.assertEqual(migrations.apply_pending(self.conn), [3, 4, 5])
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM opportunities").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM raw_opportunities").fetchone()[0], 0)

    def test_v5_upgrade_preserves_existing_runs_and_down_is_reversible(self):
        self.assertEqual(migrations.rollback_to(self.conn, 4), [5])
        self.conn.commit()
        self.assertEqual(migrations.applied_versions(self.conn), [1, 2, 3, 4])
        self.assertNotIn("connector_run_leases", self._tables())
        self.assertNotIn("connector_schedules", self._tables())
        self.assertNotIn("stop_reason", self._columns("agent_runs"))
        cur = self.conn.execute(
            "INSERT INTO agent_runs(source, status, items_found, items_new, items_updated, "
            "error_message, items_failed, items_duplicate, items_skipped, pages_fetched, "
            "run_stats_json, duration_ms, finished_at, trigger) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("rgb", "success", 3, 2, 1, "", 0, 0, 0, 2,
             json.dumps({"stop_reason": "completed"}), 1234,
             "2026-12-26T10:00:00Z", "cli"),
        )
        run_id = cur.lastrowid
        self.conn.commit()
        before = dict(self.conn.execute(
            "SELECT * FROM agent_runs WHERE id=?", (run_id,)
        ).fetchone())

        applied = migrations.apply_pending(self.conn)
        self.conn.commit()
        self.assertEqual(applied, [5])
        self.assertEqual(migrations.applied_versions(self.conn), [1, 2, 3, 4, 5])
        self.assertIn("connector_run_leases", self._tables())
        self.assertIn("connector_schedules", self._tables())
        indexes = {row[0] for row in self.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        for name in ("idx_agent_runs_source_created_at",
                     "idx_agent_runs_source_status_created_at",
                     "idx_agent_runs_created_at",
                     "idx_connector_schedules_due"):
            self.assertIn(name, indexes)
        after = dict(self.conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone())
        for key, value in before.items():
            self.assertEqual(after[key], value)
        self.assertIsNone(after["started_at"])
        self.assertIsNone(after["heartbeat_at"])
        self.assertEqual(after["stop_reason"], "")
        self.assertEqual(after["parameters_json"], "{}")
        self.assertIsNone(after["worker_id"])

        # Lease/schedule objects can be created and rolled back without touching runs.
        self.conn.execute(
            "INSERT INTO connector_run_leases(source, owner_id, run_id, acquired_at, heartbeat_at, expires_at) "
            "VALUES('rgb', 'owner', ?, '2026-12-26T10:00:00+00:00', '2026-12-26T10:00:00+00:00', '2026-12-26T10:02:00+00:00')",
            (run_id,),
        )
        self.conn.execute(
            "INSERT INTO connector_schedules(source, schedule_enabled, interval_seconds) VALUES('rgb', 0, 3600)"
        )
        self.conn.commit()
        self.assertEqual(migrations.rollback_to(self.conn, 4), [5])
        self.conn.commit()
        self.assertNotIn("connector_run_leases", self._tables())
        self.assertNotIn("connector_schedules", self._tables())
        self.assertNotIn("started_at", self._columns("agent_runs"))
        preserved = dict(self.conn.execute("SELECT * FROM agent_runs WHERE id=?", (run_id,)).fetchone())
        for key, value in before.items():
            self.assertEqual(preserved[key], value)
        self.assertEqual(migrations.apply_pending(self.conn), [5])
        self.conn.commit()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM agent_runs").fetchone()[0], 1)


# ---------------------------------------------------------------------------
# Fetch reliability tests: robots.txt, retries/backoff, rate limiting and
# per-page / per-detail / per-source failure isolation. Fully offline.
# ---------------------------------------------------------------------------


class _ScriptedClient:
    """Per-URL queued fake HTTP client used by the reliability tests.

    Routes may map a URL to a response/exception, a list of responses (the
    last one repeats), or a callable returning a response. Unrouted
    ``/robots.txt`` returns a simple allow-all policy.
    """

    def __init__(self, routes=None, default_text="<html></html>"):
        self.routes = dict(routes or {})
        self.default_text = default_text
        self.urls = []
        self._queues = {
            url: list(value)
            for url, value in self.routes.items()
            if isinstance(value, list)
        }

    async def get(self, url):
        self.urls.append(url)
        if url in self._queues:
            queue = self._queues[url]
            value = queue.pop(0) if len(queue) > 1 else queue[0]
        elif url in self.routes:
            value = self.routes[url]
        elif str(url).endswith("/robots.txt"):
            value = _FakeResponse(200, "User-agent: *\nAllow: /\n")
        else:
            value = _FakeResponse(200, self.default_text)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, _FakeResponse):
            return value
        if isinstance(value, (dict, list)):
            return _FakeResponse(200, payload=value)
        if callable(value):
            value = value(url)
            if hasattr(value, "__await__"):
                value = await value
            return value
        return _FakeResponse(200, str(value))


class _FakeClock:
    """Deterministic monotonic clock whose async sleep advances time."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        seconds = float(seconds)
        self.sleeps.append(round(seconds, 6))
        self.now += seconds


class FetchReliabilityTests(unittest.TestCase):
    def setUp(self):
        _common.clear_robots_cache()

    def tearDown(self):
        _common.clear_robots_cache()

    def _session(self, client, *, clock=None, sleep=None, **policy_kwargs):
        policy = _common.FetchPolicy(**policy_kwargs)
        if clock is not None:
            return _common.FetchSession(client, policy=policy, clock=clock, sleep=clock.sleep)
        return _common.FetchSession(client, policy=policy, sleep=sleep)

    def test_parse_robots_allow_disallow_wildcards_and_agent_groups(self):
        policy = _common.parse_robots(
            "User-agent: *\n"
            "Disallow: /private/\n"
            "Allow: /private/public/\n"
            "Disallow: /*?*\n"
            "Allow: /projects$\n"
            "Crawl-delay: 2\n",
            origin="https://example.test",
        )
        self.assertTrue(policy.allows("https://example.test/"))
        self.assertFalse(policy.allows("https://example.test/private/x"))
        self.assertTrue(policy.allows("https://example.test/private/public/x"))
        self.assertTrue(policy.allows("https://example.test/projects"))
        self.assertFalse(policy.allows("https://example.test/projects?page=2"))
        self.assertFalse(policy.allows("https://example.test/other?page=2"))
        self.assertEqual(policy.crawl_delay, 2.0)
        # Allow wins a same-length tie, and an empty Disallow means allow-all.
        tie = _common.parse_robots(
            "User-agent: *\nDisallow: /items\nAllow: /items\n",
            origin="https://tie.test",
        )
        self.assertTrue(tie.allows("https://tie.test/items/1"))
        open_policy = _common.parse_robots(
            "User-agent: *\nDisallow:\n", origin="https://open.test"
        )
        self.assertTrue(open_policy.allows("https://open.test/anything"))
        # A group naming our crawler overrides the '*' group.
        specific = _common.parse_robots(
            "User-agent: *\nDisallow: /\n\n"
            "User-agent: ProjectXConnector\n"
            "Disallow: /secret\n"
            "Allow: /\n",
            origin="https://specific.test",
        )
        self.assertFalse(specific.allows("https://specific.test/secret/x"))
        self.assertTrue(specific.allows("https://specific.test/public"))

    def test_robots_enforced_and_cached_by_origin(self):
        origin = "https://robots-enforce.example"
        robots = (
            "User-agent: *\n"
            "Disallow: /private/\n"
            "Allow: /private/ok\n"
            "Disallow: /*?page=\n"
        )
        client = _ScriptedClient(routes={
            origin + "/robots.txt": robots,
            origin + "/private/ok": "ok",
            origin + "/private/no": "secret",
            origin + "/list?page=2": "blocked",
            origin + "/list": "public",
        })

        async def scenario():
            session = self._session(client, min_interval=0, max_attempts=1)
            with self.assertRaises(_common.RobotsBlocked):
                await session.get(origin + "/private/no")
            with self.assertRaises(_common.RobotsBlocked):
                await session.get(origin + "/list?page=2")
            self.assertEqual((await session.get(origin + "/private/ok")).text, "ok")
            self.assertEqual((await session.get(origin + "/list")).text, "public")
            # A second session for the same host reuses the cached policy.
            second = self._session(client, min_interval=0, max_attempts=1)
            with self.assertRaises(_common.RobotsBlocked):
                await second.get(origin + "/private/other")
            return session, second

        session, second = asyncio.run(scenario())
        self.assertEqual(client.urls, [
            origin + "/robots.txt", origin + "/private/ok", origin + "/list",
        ])
        self.assertEqual(client.urls.count(origin + "/robots.txt"), 1)
        self.assertEqual(session.stats["robots_fetched"], 1)
        self.assertEqual(session.stats["robots_cache_hits"], 3)
        self.assertEqual(session.stats["robots_blocked"], 2)
        self.assertEqual(session.stats["http_requests"], 3)
        self.assertEqual(second.stats["robots_fetched"], 0)
        self.assertEqual(second.stats["robots_cache_hits"], 1)
        self.assertEqual(second.stats["robots_blocked"], 1)
        self.assertEqual(second.stats["http_requests"], 0)

    def test_robots_unavailable_or_html_is_conservative_and_404_allows(self):
        down = "https://robots-down.example"
        html = "https://robots-html.example"
        missing = "https://robots-404.example"
        client = _ScriptedClient(routes={
            down + "/robots.txt": [
                _FakeResponse(503, "down"), _FakeResponse(503, "down"),
            ],
            down + "/projects": "should-not-be-requested",
            html + "/robots.txt": _FakeResponse(
                200, "<!doctype html><html><body>soft 404</body></html>"
            ),
            html + "/projects": "should-not-be-requested",
            missing + "/robots.txt": _FakeResponse(404, "not found"),
            missing + "/projects": "allowed page",
        })

        async def scenario():
            session = self._session(client, min_interval=0, max_attempts=2)
            for origin in (down, html):
                with self.assertRaises(_common.RobotsBlocked) as caught:
                    await session.get(origin + "/projects")
                self.assertIn("robots.txt", str(caught.exception))
            response = await session.get(missing + "/projects")
            return session, response

        session, response = asyncio.run(scenario())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "allowed page")
        self.assertEqual(session.stats["robots_fetched"], 3)
        self.assertEqual(session.stats["robots_blocked"], 2)
        self.assertEqual(session.stats["retry_5xx"], 1)
        self.assertEqual(session.stats["fetch_errors"], 1)
        self.assertNotIn(down + "/projects", client.urls)
        self.assertNotIn(html + "/projects", client.urls)
        self.assertIn(missing + "/projects", client.urls)

    def test_make_client_has_bounded_timeouts_and_crawler_headers(self):
        async def inspect():
            client = _common.make_client()
            try:
                timeout = client.timeout
                return (
                    timeout.connect, timeout.read, timeout.write, timeout.pool,
                    client.headers.get("user-agent", ""),
                )
            finally:
                await client.aclose()

        connect, read, write, pool, agent = asyncio.run(inspect())
        self.assertEqual(connect, _common.CONNECT_TIMEOUT)
        self.assertEqual(read, _common.DEFAULT_TIMEOUT)
        self.assertEqual(write, _common.DEFAULT_TIMEOUT)
        self.assertEqual(pool, _common.DEFAULT_TIMEOUT)
        self.assertIn("ProjectXConnector", agent)

    def test_robots_cache_is_isolated_between_independent_clients(self):
        origin = "https://robots-isolated.example"
        blocking = _ScriptedClient(routes={
            origin + "/robots.txt": "User-agent: *\nDisallow: /page\n",
            origin + "/page": "should not be requested",
        })
        allowing = _ScriptedClient(routes={
            origin + "/robots.txt": "User-agent: *\nAllow: /\n",
            origin + "/page": "allowed",
        })

        async def scenario():
            blocked_session = self._session(
                blocking, min_interval=0, max_attempts=1
            )
            with self.assertRaises(_common.RobotsBlocked):
                await blocked_session.get(origin + "/page")
            allowed_session = self._session(
                allowing, min_interval=0, max_attempts=1
            )
            response = await allowed_session.get(origin + "/page")
            return blocked_session, allowed_session, response

        blocked_session, allowed_session, response = asyncio.run(scenario())
        self.assertEqual(blocking.urls, [origin + "/robots.txt"])
        self.assertEqual(allowing.urls, [origin + "/robots.txt", origin + "/page"])
        self.assertEqual(response.text, "allowed")
        self.assertEqual(blocked_session.stats["robots_blocked"], 1)
        self.assertEqual(allowed_session.stats["robots_fetched"], 1)
        self.assertEqual(allowed_session.stats["robots_cache_hits"], 0)

    def test_robots_blocked_is_recorded_as_crawl_stop_reason(self):
        origin = "https://robots-crawl.example"
        client = _ScriptedClient(routes={
            origin + "/robots.txt": "User-agent: *\nDisallow: /projects\n",
        })
        calls = []

        def parse_page(text, url):
            calls.append(url)
            return {"items": [{"url": url, "title": "never"}]}

        items, error = asyncio.run(_common.crawl(
            page_url=lambda page: origin + "/projects",
            parse_page=parse_page,
            limit=10, max_days=21, max_pages=2, delay=0, client=client,
        ))
        self.assertEqual(len(items), 0)
        self.assertEqual(calls, [])
        self.assertEqual(client.urls, [origin + "/robots.txt"])
        self.assertEqual(items.stats["stop_reason"], "robots_disallowed")
        self.assertEqual(items.stats["robots_blocked"], 1)
        self.assertEqual(items.stats["pages_fetched"], 0)
        self.assertIn("robots.txt", error)

    def test_429_retry_after_is_honored(self):
        url = "https://retry-429.example/data"
        client = _ScriptedClient(routes={
            url: [
                _FakeResponse(429, "slow down", headers={"Retry-After": "2"}),
                _FakeResponse(200, "ok"),
            ],
        })
        sleeps = []

        async def fake_sleep(seconds):
            sleeps.append(round(float(seconds), 6))

        session = self._session(
            client, sleep=fake_sleep, min_interval=0, max_attempts=3,
            base_backoff=0.5, max_backoff=8, max_retry_after=60,
        )
        response = asyncio.run(session.get(url))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "ok")
        self.assertEqual(sleeps, [2.0])  # exact Retry-After, not backoff
        self.assertEqual(client.urls.count(url), 2)
        self.assertEqual(session.stats["retry_429"], 1)
        self.assertEqual(session.stats["retries"], 1)
        self.assertEqual(session.stats["fetch_errors"], 0)
        self.assertEqual(session.stats["http_requests"], 3)  # robots + 2 attempts

    def test_429_retry_after_over_cap_stops_without_waiting_or_retrying(self):
        url = "https://retry-cap.example/data"
        client = _ScriptedClient(routes={
            url: [
                _FakeResponse(429, "slow down", headers={"Retry-After": "120"}),
                _FakeResponse(200, "should not be requested"),
            ],
        })
        sleeps = []

        async def fake_sleep(seconds):
            sleeps.append(seconds)

        session = self._session(
            client, sleep=fake_sleep, min_interval=0, max_attempts=4,
            base_backoff=0.5, max_backoff=8, max_retry_after=60,
        )
        response = asyncio.run(session.get(url))
        self.assertEqual(response.status_code, 429)
        self.assertEqual(sleeps, [])
        self.assertEqual(client.urls.count(url), 1)
        self.assertEqual(session.stats["retry_429"], 0)
        self.assertEqual(session.stats["retries"], 0)
        self.assertEqual(session.stats["fetch_errors"], 1)
        self.assertIn("exceeds cap", session.stats["last_error"])

    def test_5xx_backoff_is_exponential_capped_and_attempts_bounded(self):
        url = "https://retry-5xx.example/data"
        client = _ScriptedClient(routes={
            url: [
                _FakeResponse(500, "one"),
                _FakeResponse(502, "two"),
                _FakeResponse(503, "three"),
            ],  # shortest list's last response repeats
        })
        sleeps = []

        async def fake_sleep(seconds):
            sleeps.append(round(float(seconds), 6))

        session = self._session(
            client, sleep=fake_sleep, min_interval=0, max_attempts=5,
            base_backoff=0.5, max_backoff=1.5,
        )
        response = asyncio.run(session.get(url))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(sleeps, [0.5, 1.0, 1.5, 1.5])  # capped at max_backoff
        self.assertEqual(client.urls.count(url), 5)  # hard attempt bound
        self.assertEqual(session.stats["retry_5xx"], 4)
        self.assertEqual(session.stats["retries"], 4)
        self.assertEqual(session.stats["fetch_errors"], 1)

    def test_transient_5xx_and_network_errors_recover(self):
        url_5xx = "https://recover.example/data"
        url_net = "https://recover-net.example/data"
        client = _ScriptedClient(routes={
            url_5xx: [
                _FakeResponse(502, "bad"),
                _FakeResponse(503, "busy"),
                _FakeResponse(200, "ok"),
            ],
            url_net: [
                ConnectionError("reset"),
                TimeoutError("slow"),
                "ok",
            ],
        })
        sleeps = []

        async def fake_sleep(seconds):
            sleeps.append(round(float(seconds), 6))

        session = self._session(
            client, sleep=fake_sleep, min_interval=0, max_attempts=3,
            base_backoff=0.25, max_backoff=1,
        )

        async def scenario():
            first = await session.get(url_5xx)
            second = await session.get(url_net)
            return first, second

        first, second = asyncio.run(scenario())
        self.assertEqual((first.status_code, first.text), (200, "ok"))
        self.assertEqual((second.status_code, second.text), (200, "ok"))
        self.assertEqual(sleeps, [0.25, 0.5, 0.25, 0.5])
        self.assertEqual(session.stats["retry_5xx"], 2)
        self.assertEqual(session.stats["retry_network"], 2)
        self.assertEqual(session.stats["retries"], 4)
        self.assertEqual(session.stats["fetch_errors"], 0)

    def test_network_errors_are_retried_bounded_then_reported(self):
        url = "https://net-fail.example/data"
        client = _ScriptedClient(routes={
            url: [ConnectionError("reset one"), ConnectionError("reset two")],
        })
        sleeps = []

        async def fake_sleep(seconds):
            sleeps.append(round(float(seconds), 6))

        session = self._session(
            client, sleep=fake_sleep, min_interval=0, max_attempts=2,
            base_backoff=0.1, max_backoff=0.1,
        )
        with self.assertRaises(_common.FetchError) as caught:
            asyncio.run(session.get(url))
        self.assertEqual(caught.exception.reason, "network_error")
        self.assertIn("ConnectionError", str(caught.exception))
        self.assertEqual(sleeps, [0.1])
        self.assertEqual(client.urls.count(url), 2)
        self.assertEqual(session.stats["retry_network"], 1)
        self.assertEqual(session.stats["fetch_errors"], 1)
        self.assertIn("network error", session.stats["last_error"])

    def test_per_host_rate_limit_spaces_requests(self):
        origin = "https://pacing.example"
        client = _ScriptedClient(routes={
            origin + "/a": "a",
            origin + "/b": "b",
        })
        clock = _FakeClock()
        session = self._session(
            client, clock=clock, min_interval=0.5, max_attempts=1,
            base_backoff=0, max_backoff=0,
        )

        async def scenario():
            await session.get(origin + "/a")
            await session.get(origin + "/b")
            await session.get(origin + "/a")

        asyncio.run(scenario())
        # robots.txt at t=0, then each request is spaced by min_interval.
        self.assertEqual(clock.sleeps, [0.5, 0.5, 0.5])
        self.assertEqual(session.stats["rate_limit_waits"], 3)
        self.assertAlmostEqual(session.stats["rate_limit_wait_seconds"], 1.5)
        self.assertEqual(session.stats["http_requests"], 4)

    def test_crawl_delay_from_robots_raises_per_host_interval(self):
        origin = "https://crawl-delay.example"
        client = _ScriptedClient(routes={
            origin + "/robots.txt": "User-agent: *\nAllow: /\nCrawl-delay: 2\n",
            origin + "/page": "ok",
        })
        clock = _FakeClock()
        session = self._session(
            client, clock=clock, min_interval=0.2, max_attempts=1,
            base_backoff=0, max_backoff=0,
        )
        response = asyncio.run(session.get(origin + "/page"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(clock.sleeps, [2.0])  # robots fetched at t=0; page waits 2s

    def test_crawl_page_failure_is_isolated_and_reported(self):
        origin = "https://crawl-pages.example"
        client = _ScriptedClient(routes={
            origin + "/robots.txt": "User-agent: *\nAllow: /\n",
            origin + "/page/1": [
                _FakeResponse(503, "down"),
                _FakeResponse(503, "down"),
                _FakeResponse(503, "down"),
            ],
            origin + "/page/2": "<html>two</html>",
            origin + "/page/3": "<html>three</html>",
        })

        def parse_page(text, url):
            return {
                "items": [{"url": url + "#item", "title": "item"}],
                "total_pages": 3,
                "notes": [],
            }

        items, error = asyncio.run(_common.crawl(
            page_url=lambda page: f"{origin}/page/{page}",
            parse_page=parse_page,
            limit=10, max_days=21, max_pages=3, delay=0, client=client,
        ))
        self.assertEqual([item["url"] for item in items], [
            origin + "/page/2#item", origin + "/page/3#item",
        ])
        self.assertIn("HTTP 503", error)
        self.assertEqual(items.stats["pages_fetched"], 2)
        self.assertEqual(items.stats["retry_5xx"], 2)  # bounded retries on page 1
        self.assertEqual(items.stats["fetch_errors"], 1)
        self.assertEqual(items.stats["stop_reason"], "last_page")
        self.assertEqual(client.urls.count(origin + "/page/1"), 3)

    def test_crawl_parse_failure_on_one_page_does_not_abort(self):
        origin = "https://parse-fail.example"
        client = _ScriptedClient(routes={
            origin + "/page/1": "<html>one</html>",
            origin + "/page/2": "<html>two</html>",
        })
        calls = []

        def parse_page(text, url):
            calls.append(url)
            if url.endswith("/1"):
                raise ValueError("broken card")
            return {
                "items": [{"url": origin + "/item-2", "title": "ok"}],
                "total_pages": 2,
            }

        items, error = asyncio.run(_common.crawl(
            page_url=lambda page: f"{origin}/page/{page}",
            parse_page=parse_page,
            limit=10, max_days=21, max_pages=2, delay=0, client=client,
        ))
        self.assertEqual([item["url"] for item in items], [origin + "/item-2"])
        self.assertIn("broken card", error)
        self.assertIn("ValueError", error)
        self.assertEqual(calls, [origin + "/page/1", origin + "/page/2"])
        self.assertEqual(items.stats["pages_fetched"], 2)
        self.assertEqual(items.stats["stop_reason"], "last_page")

    def test_detail_enrichment_enforces_robots_and_reports_failure(self):
        origin = "https://detail-robots.example"
        client = _ScriptedClient(routes={
            origin + "/robots.txt": "User-agent: *\nDisallow: /private/\n",
            origin + "/private/1": "detail should not be requested",
            origin + "/public/2": "<html>public detail</html>",
        })

        def parse_detail(text, item, url):
            return {"description": "توضیح کامل از صفحه جزئیات"}

        items = [
            {"url": origin + "/private/1", "description": "خلاصه"},
            {"url": origin + "/public/2", "description": "خلاصه"},
        ]
        notes, stats = asyncio.run(enrich.enrich_items(
            items, client=client, detail_url=lambda item: item["url"],
            parse_detail=parse_detail, max_items=10, concurrency=2, delay=0,
            detail_required_fields=("description",),
        ))
        self.assertEqual(stats["detail_fetched"], 1)
        self.assertEqual(stats["detail_failed"], 1)
        self.assertEqual(stats["robots_blocked"], 1)
        self.assertEqual(stats["robots_fetched"], 1)
        self.assertTrue(notes)
        self.assertIn("RobotsBlocked", items[0]["source_fields"]["detail_error"])
        self.assertEqual(
            items[0]["_issues"]["description"]["status"], "extraction_failed"
        )
        self.assertEqual(items[1]["description"], "توضیح کامل از صفحه جزئیات")
        self.assertNotIn(origin + "/private/1", client.urls)
        self.assertIn(origin + "/public/2", client.urls)


class PipelineReliabilityTests(_TempDBTestCase):
    def setUp(self):
        super().setUp()
        _common.clear_robots_cache()

    def tearDown(self):
        _common.clear_robots_cache()
        super().tearDown()

    def test_concurrent_same_source_run_is_blocked_but_other_source_runs(self):
        async def scenario():
            started = asyncio.Event()
            release = asyncio.Event()
            calls = []

            async def fake_fetch_source(key, **kwargs):
                calls.append(key)
                if key == "rgb":
                    started.set()
                    await release.wait()
                return [], "", {"pages_fetched": 1, "stop_reason": "completed"}

            with mock.patch.object(pipeline, "fetch_source", side_effect=fake_fetch_source):
                first_task = asyncio.create_task(pipeline.run_collectors(
                    "rgb", limit=5, max_days=100, trigger="test",
                ))
                try:
                    await asyncio.wait_for(started.wait(), timeout=2)
                    blocked = await asyncio.wait_for(pipeline.run_collectors(
                        "rgb", limit=5, max_days=100, trigger="test",
                    ), timeout=2)
                    other = await asyncio.wait_for(pipeline.run_collectors(
                        "termit", limit=5, max_days=100, trigger="test",
                    ), timeout=2)
                finally:
                    release.set()
                    first_batch = await asyncio.gather(first_task, return_exceptions=True)
                first = first_batch[0]
                if isinstance(first, BaseException):
                    raise first
                return first, blocked, other, calls

        first, blocked, other, calls = asyncio.run(scenario())
        self.assertEqual(calls, ["rgb", "termit"])
        self.assertEqual(first["results"][0]["status"], "success")
        self.assertGreater(first["results"][0]["run_id"], 0)
        blocked_result = blocked["results"][0]
        self.assertEqual(blocked_result["status"], "skipped")
        self.assertTrue(blocked_result["blocked"])
        self.assertEqual(
            blocked_result["stats"]["stop_reason"], "concurrent_run_blocked"
        )
        self.assertEqual(blocked_result["items_found"], 0)
        self.assertIsNone(blocked_result["run_id"])
        self.assertIn("هم‌زمان", blocked_result["error"])
        # A different source is not blocked by the in-flight source.
        self.assertEqual(other["results"][0]["status"], "success")
        self.assertGreater(other["results"][0]["run_id"], 0)
        self.assertEqual(pipeline.active_source_runs(), set())
        rgb_runs = self.conn.execute(
            "SELECT status FROM agent_runs WHERE source='rgb'"
        ).fetchall()
        self.assertEqual([row["status"] for row in rgb_runs], ["success"])
        self.assertEqual(
            self.conn.execute("SELECT COUNT(*) FROM agent_runs WHERE source='termit'").fetchone()[0],
            1,
        )

    def test_source_failure_does_not_stop_other_sources_and_is_recorded(self):
        async def boom(**kwargs):
            raise RuntimeError("site down")

        async def empty(**kwargs):
            return [], ""

        def fake_get_fetch(key):
            return boom if key == "rgb" else empty

        with mock.patch.object(pipeline, "enabled_sources", return_value=["rgb", "termit"]), \
                mock.patch.object(pipeline, "get_fetch", side_effect=fake_get_fetch):
            run = asyncio.run(pipeline.run_collectors(
                "all", limit=5, max_days=100, trigger="test",
            ))
        self.assertEqual([r["source"] for r in run["results"]], ["rgb", "termit"])
        failed, ok = run["results"]
        self.assertEqual(failed["status"], "warning")
        self.assertIn("site down", failed["error"])
        self.assertIn("خطای اجرای کانکتور", failed["error"])
        self.assertGreater(failed["run_id"], 0)
        self.assertEqual(ok["status"], "success")
        self.assertGreater(ok["run_id"], 0)
        rows = {
            row["source"]: row
            for row in self.conn.execute("SELECT * FROM agent_runs ORDER BY id").fetchall()
        }
        self.assertEqual(rows["rgb"]["status"], "warning")
        self.assertIn("site down", rows["rgb"]["error_message"])
        stats = json.loads(rows["rgb"]["run_stats_json"])
        self.assertEqual(stats["stop_reason"], "connector_error")
        self.assertIn("site down", stats["last_error"])
        self.assertEqual(rows["termit"]["status"], "success")

    def test_source_level_exception_is_isolated_and_records_stop_reason(self):
        async def fake_fetch_source(key, **kwargs):
            if key == "rgb":
                raise RuntimeError("unexpected orchestrator failure")
            return [], "", {"pages_fetched": 1, "stop_reason": "completed"}

        with mock.patch.object(pipeline, "enabled_sources", return_value=["rgb", "termit"]), \
                mock.patch.object(pipeline, "fetch_source", side_effect=fake_fetch_source):
            run = asyncio.run(pipeline.run_collectors(
                "all", limit=5, max_days=100, trigger="test",
            ))
        failed, ok = run["results"]
        self.assertEqual(failed["source"], "rgb")
        self.assertEqual(failed["status"], "failed")
        self.assertIn("unexpected orchestrator failure", failed["error"])
        self.assertEqual(failed["stats"]["stop_reason"], "source_error")
        self.assertEqual(ok["status"], "success")
        row = self.conn.execute(
            "SELECT * FROM agent_runs WHERE source='rgb'"
        ).fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertEqual(json.loads(row["run_stats_json"])["stop_reason"], "source_error")

    def test_run_stats_persist_fetch_stop_reason_and_last_error(self):
        async def fake_fetch_source(key, **kwargs):
            return [], "robots.txt مانع دسترسی است", {
                "stop_reason": "robots_disallowed",
                "last_error": "robots.txt blocks listing",
                "robots_blocked": 1,
                "fetch_errors": 0,
            }

        with mock.patch.object(pipeline, "fetch_source", side_effect=fake_fetch_source):
            result = asyncio.run(pipeline.run_source(
                "rgb", limit=5, max_days=100, trigger="test",
            ))
        self.assertEqual(result["status"], "warning")
        self.assertEqual(result["stats"]["stop_reason"], "robots_disallowed")
        self.assertEqual(result["stats"]["robots_blocked"], 1)
        row = self.conn.execute(
            "SELECT * FROM agent_runs WHERE id=?", (result["run_id"],)
        ).fetchone()
        stats = json.loads(row["run_stats_json"])
        self.assertEqual(stats["stop_reason"], "robots_disallowed")
        self.assertEqual(stats["last_error"], "robots.txt blocks listing")
        self.assertIn("robots.txt", row["error_message"])


if __name__ == "__main__":
    unittest.main()
