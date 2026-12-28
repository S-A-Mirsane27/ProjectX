"""Offline Phase 3 tests: canonical API exposure and shared-taxonomy search/filters.

Every test uses a temporary SQLite file via ``database.DB_PATH`` and an
authenticated FastAPI ``TestClient``; the real ``backend/projectx.db`` is never
opened. No network calls are made.
"""

from __future__ import annotations

import itertools
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="projectx_phase3_tests_"))
os.environ.setdefault("PROJECTX_DB_PATH", str(_TMP_ROOT / "import_placeholder.db"))

import categories  # noqa: E402
import database  # noqa: E402
import main  # noqa: E402
import search_parser  # noqa: E402
import security  # noqa: E402
import skill_taxonomy  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


class _Phase3APITestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="projectx_phase3_"))
        self.db_path = self.tmp / "test.db"
        self.patcher = mock.patch.object(database, "DB_PATH", self.db_path)
        self.patcher.start()
        database.init_db()
        conn = database.get_connection()
        try:
            cur = conn.execute(
                "INSERT INTO users(email,name,password_hash,email_verified_at,skills,keywords,specialty) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    "phase3@example.test",
                    "کاربر تست",
                    "",
                    datetime.now(timezone.utc).isoformat(),
                    "React,Python,FastAPI,WordPress,JavaScript",
                    "وب,سایت,فروشگاه,API",
                    "برنامه‌نویس وب",
                ),
            )
            self.user_id = cur.lastrowid
            self.token = main.issue_session(conn, self.user_id)
            conn.commit()
        finally:
            conn.close()
        self._ids = itertools.count(1)
        self.client = TestClient(main.app)
        self.cookie = {"Cookie": f"{security.COOKIE_NAME}={self.token}"}

    def tearDown(self):
        self.client.close()
        self.patcher.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- fixtures ---------------------------------------------------------

    def _insert(self, **fields):
        n = next(self._ids)
        fields.setdefault("source", "ponisha")
        fields.setdefault("source_project_id", f"phase3-{n}")
        fields.setdefault("title", f"پروژه تست {n}")
        fields.setdefault("description", "")
        fields.setdefault("url", f"https://example.test/phase3/{n}")
        fields.setdefault("content_hash", f"phase3-hash-{n}")
        fields.setdefault("skills", "[]")
        fields.setdefault("proposal_count", 2)
        fields.setdefault("age_days", 1)
        fields.setdefault("first_seen_at", "2026-12-26T10:00:00")
        fields.setdefault("last_seen_at", "2026-12-26T10:00:00")
        fields.setdefault("updated_at", "2026-12-26T10:00:00")
        for key in list(fields):
            value = fields[key]
            if (key == "skills" or key.endswith("_json")) and not isinstance(value, str):
                fields[key] = json.dumps(value, ensure_ascii=False)
        columns = ", ".join(fields)
        placeholders = ", ".join("?" for _ in fields)
        conn = database.get_connection()
        try:
            cur = conn.execute(
                f"INSERT INTO opportunities({columns}) VALUES({placeholders})",
                tuple(fields.values()),
            )
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def _get(self, path, **params):
        response = self.client.get(path, params=params, headers=self.cookie)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _ids_for(self, **params):
        data = self._get("/api/opportunities", limit=50, **params)
        return data, [item["id"] for item in data["items"]]

    def _seed_shared_taxonomy_rows(self):
        django_title = "پروژه بک‌اند فروشگاه با جنگو"
        django_desc = "نیاز به توسعه API فروشگاه با Django"
        django_tags = ["جنگو (Django)"]
        django_id = self._insert(
            source="ponisha",
            title=django_title,
            description=django_desc,
            url="https://ponisha.ir/project/301",
            skills=["Django"],
            canonical_skills_json=["Django"],
            source_skills_json=django_tags,
            skills_meta_json=skill_taxonomy.enrich(django_title, django_desc, django_tags),
            canonical_category="web_development",
            price_type="fixed",
            price_min_irr=150_000_000,
            price_max_irr=150_000_000,
            currency="IRR",
            price_unit="project",
            source_status="open",
            normalized_schema_version="normalized_opportunity_v1",
            validation_status="valid",
            budget="۱۵,۰۰۰,۰۰۰ تومان",
            budget_min=15_000_000,
            budget_max=15_000_000,
            budget_type="fixed",
        )

        react_id = self._insert(
            source="karlancer",
            title="پروژه فرانت‌اند با ری‌اکت",
            description="توسعه رابط کاربری با React",
            url="https://karlancer.com/project/302",
            skills=["ری‌اکت", "UI/UX"],
            budget="۲۰۰,۰۰۰ تومان",
            budget_min=200_000,
            budget_max=200_000,
            budget_type="fixed",
        )

        nextjs_title = "پروژه وب‌سایت با Next.js"
        nextjs_desc = "طراحی سایت با نکست جی اس"
        nextjs_tags = ["نکست جی اس"]
        nextjs_id = self._insert(
            source="ponisha",
            title=nextjs_title,
            description=nextjs_desc,
            url="https://ponisha.ir/project/303",
            skills=["Next.js"],
            canonical_skills_json=["Next.js"],
            source_skills_json=nextjs_tags,
            skills_meta_json=skill_taxonomy.enrich(nextjs_title, nextjs_desc, nextjs_tags),
            canonical_category="web_development",
            price_type="fixed",
            price_min_irr=80_000_000,
            price_max_irr=80_000_000,
            currency="IRR",
            price_unit="project",
            source_status="open",
            normalized_schema_version="normalized_opportunity_v1",
            validation_status="valid",
            budget="۸,۰۰۰,۰۰۰ تومان",
            budget_min=8_000_000,
            budget_max=8_000_000,
            budget_type="fixed",
        )

        typing_id = self._insert(
            source="ponisha",
            title="پروژه تایپ متون فارسی",
            description="نیاز به تایپ فارسی دقیق برای اسناد",
            url="https://ponisha.ir/project/304",
            skills=["تایپ فارسی"],
            budget="۳۰۰,۰۰۰ تومان",
            budget_min=300_000,
            budget_max=300_000,
            budget_type="fixed",
        )

        react_native_id = self._insert(
            source="parscoders",
            title="پروژه اپ موبایل React Native",
            description="توسعه اپلیکیشن با React Native",
            url="https://parscoders.com/project/305",
            skills=["React Native"],
            budget="۴۰۰,۰۰۰ تومان",
            budget_min=400_000,
            budget_max=400_000,
            budget_type="fixed",
        )

        return {
            "django": django_id,
            "react": react_id,
            "nextjs": nextjs_id,
            "typing": typing_id,
            "react_native": react_native_id,
        }


class CanonicalAPITests(_Phase3APITestCase):
    def test_canonical_and_legacy_rows_expose_contract_without_raw_leaks(self):
        features = [
            {
                "name": "priority", "type": "string", "source": "ponisha.ir",
                "value": "high", "extraction_method": "source_json_field",
                "validity": "valid",
            },
            {
                "name": "meta", "type": "json", "source": "ponisha.ir",
                "value": {"x": 1, "raw_value": "NESTED_RAW_CANARY"},
                "extraction_method": "source_json_field", "validity": "valid",
            },
            {
                "name": "approved_ms", "type": "integer", "source": "ponisha.ir",
                "value": 1796750839000, "extraction_method": "source_json_field",
                "validity": "valid", "raw_value": "VALID_RAW_CANARY",
            },
            {
                "name": "salary", "type": "integer", "source": "ponisha.ir",
                "value": "not-a-number", "extraction_method": "source_json_field",
                "validity": "invalid", "raw_value": "INVALID_RAW_CANARY",
            },
            {
                "name": "hours", "type": "string", "source": "ponisha.ir",
                "value": "HOUR", "extraction_method": "source_json_field",
                "validity": "unvalidated", "raw_value": "UNVALIDATED_RAW_CANARY",
            },
        ]
        completeness = {
            "fields": {
                "title": {
                    "status": "present", "provenance": "direct",
                    "raw_value": "COMPLETENESS_RAW_CANARY",
                },
                "price": {"status": "present", "provenance": "extracted"},
                "description": {
                    "status": "extraction_failure", "provenance": "unavailable",
                    "detail": "body missing",
                },
                "location": {"status": "uninterpretable", "provenance": "unavailable"},
                "deadline": {"status": "site_lacks_data", "provenance": "unavailable"},
            },
            "counts": {"present": 2, "extraction_failure": 1, "site_lacks_data": 1},
            "score": 0.1,
        }
        provenance = {
            "title": "direct",
            "price": "extracted",
            "skills": "inferred",
            "location": "unavailable",
            "bogus": "PROVENANCE_RAW_CANARY",
            "raw_value": "PROVENANCE_KEY_RAW_CANARY",
        }
        title = "پروژه فروشگاه با جنگو و ری‌اکت"
        description = "توسعه فروشگاه با Django و React"
        source_tags = ["جنگو (Django)", "ری‌اکت"]
        canonical_id = self._insert(
            source="ponisha",
            title=title,
            description=description,
            url="https://ponisha.ir/project/101",
            skills=["Django", "React"],
            canonical_skills_json=["Django", "React"],
            source_skills_json=source_tags,
            skills_meta_json=skill_taxonomy.enrich(title, description, source_tags),
            canonical_category="web_development",
            price_type="range",
            price_min_irr=1_000_000_000,
            price_max_irr=2_000_000_000,
            currency="IRR",
            price_unit="project",
            source_status="open",
            budget="۱۰۰ تا ۲۰۰ میلیون تومان",
            budget_min=100_000_000,
            budget_max=200_000_000,
            budget_type="range",
            proposal_count=4,
            age_days=1,
            normalized_schema_version="normalized_opportunity_v1",
            validation_status="valid",
            features_json=features,
            completeness_json=completeness,
            provenance_json=provenance,
            raw_data_json={"secret_raw_payload": "RAW_CANARY_123", "raw_value": "TOP_RAW_CANARY"},
            source_fields_json={"secret_source": "SOURCE_CANARY_456"},
        )
        legacy_id = self._insert(
            source="karlancer",
            title="پروژه وردپرس ساده",
            description="طراحی سایت با وردپرس",
            url="https://karlancer.com/project/202",
            skills=["وردپرس", "طراحی سایت"],
            skills_meta_json=[{
                "name": "WordPress", "source": "tag", "confidence": "high",
                "explicit": True, "method": "source_tag_alias", "evidence": "وردپرس",
            }],
            budget="۵۰۰,۰۰۰ تومان",
            budget_min=500_000,
            budget_max=500_000,
            budget_type="fixed",
            proposal_count=2,
            age_days=2,
            raw_data_json={"legacy_raw": "LEGACY_RAW_CANARY_789"},
            source_fields_json={"legacy_source": "LEGACY_SOURCE_CANARY_000"},
        )

        data = self._get("/api/opportunities", limit=50)
        self.assertEqual(
            set(data), {"items", "total", "limit", "offset", "has_more", "unevaluated"}
        )
        self.assertEqual(data["total"], 2)
        items = {item["id"]: item for item in data["items"]}
        self.assertEqual(set(items), {canonical_id, legacy_id})
        canonical = items[canonical_id]
        legacy = items[legacy_id]

        legacy_fields = {
            "id", "source", "title", "description", "url", "skills", "skills_meta",
            "budget", "budget_min", "budget_max", "budget_type", "proposal_count",
            "proposal_known", "age_days", "source_created_at", "deadline", "project_type",
            "score", "fit_score", "freshness_score", "competition_score",
            "score_components", "score_reasons", "match_score", "match_reasons",
            "user_state", "first_seen_at", "last_seen_at", "updated_at", "category",
            "budget_value", "effective_age_days",
        }
        self.assertTrue(legacy_fields <= set(canonical))
        self.assertTrue(legacy_fields <= set(legacy))
        self.assertNotIn("_ts", canonical)
        self.assertNotIn("_title_hit", canonical)

        # Canonical row: all Phase 3 fields exposed with stored/transparent values.
        self.assertEqual(canonical["price_type"], "range")
        self.assertEqual(canonical["price_min_irr"], 1_000_000_000)
        self.assertEqual(canonical["price_max_irr"], 2_000_000_000)
        self.assertEqual(canonical["currency"], "IRR")
        self.assertEqual(canonical["price_unit"], "project")
        self.assertEqual(canonical["status"], "open")
        self.assertEqual(canonical["skills"], ["Django", "React"])
        self.assertTrue(any(m.get("source") == "inferred" and m.get("canonical_name") == "Python"
                            for m in canonical["skills_meta"]))
        self.assertEqual(canonical["budget"], "۱۰۰ تا ۲۰۰ میلیون تومان")
        self.assertEqual(canonical["budget_min"], 100_000_000)
        self.assertEqual(canonical["budget_max"], 200_000_000)
        self.assertEqual(canonical["budget_type"], "range")
        self.assertEqual(canonical["category"], "web_development")
        self.assertEqual(canonical["quality_score"], canonical["score"])
        self.assertIsNone(canonical["match_score"])
        self.assertIsNone(canonical["relevance_score"])

        # Only valid features; raw_value is stripped recursively.
        self.assertEqual([f["name"] for f in canonical["features"]],
                         ["priority", "meta", "approved_ms"])
        self.assertEqual(canonical["features"][1]["value"], {"x": 1})
        self.assertTrue(all("raw_value" not in f for f in canonical["features"]))
        self.assertEqual(canonical["provenance"], {
            "title": "direct", "price": "extracted",
            "skills": "inferred", "location": "unavailable",
        })
        self.assertEqual(canonical["completeness"]["fields"]["title"]["status"], "available")
        self.assertEqual(canonical["completeness"]["fields"]["price"]["status"], "available")
        self.assertEqual(canonical["completeness"]["fields"]["description"]["status"],
                         "extraction_failed")
        self.assertEqual(canonical["completeness"]["fields"]["description"]["detail"],
                         "body missing")
        self.assertEqual(canonical["completeness"]["fields"]["location"]["status"],
                         "unparseable")
        self.assertEqual(canonical["completeness"]["fields"]["deadline"]["status"],
                         "site_lacks_data")
        self.assertEqual(canonical["completeness"]["counts"]["available"], 2)
        self.assertEqual(canonical["completeness"]["counts"]["extraction_failed"], 1)
        self.assertEqual(canonical["completeness"]["counts"]["unparseable"], 1)
        self.assertEqual(canonical["completeness"]["counts"]["site_lacks_data"], 1)
        self.assertEqual(canonical["completeness"]["score"], 0.4)

        # Legacy row: legacy values preserved; canonical fields use safe defaults.
        self.assertEqual(legacy["skills"], ["وردپرس", "طراحی سایت"])
        self.assertEqual(legacy["skills_meta"], [{
            "name": "WordPress", "source": "tag", "confidence": "high",
            "explicit": True, "method": "source_tag_alias", "evidence": "وردپرس",
        }])
        self.assertEqual(legacy["budget"], "۵۰۰,۰۰۰ تومان")
        self.assertEqual(legacy["budget_min"], 500_000)
        self.assertEqual(legacy["budget_max"], 500_000)
        self.assertEqual(legacy["budget_type"], "fixed")
        self.assertIn(legacy["category"], categories.SLUGS)
        self.assertEqual(legacy["price_type"], "unknown")
        self.assertIsNone(legacy["price_min_irr"])
        self.assertIsNone(legacy["price_max_irr"])
        self.assertEqual(legacy["currency"], "IRR")
        self.assertEqual(legacy["price_unit"], "unknown")
        self.assertEqual(legacy["status"], "unknown")
        self.assertEqual(legacy["features"], [])
        self.assertEqual(legacy["completeness"], {})
        self.assertEqual(legacy["provenance"], {})
        self.assertEqual(legacy["quality_score"], legacy["score"])
        self.assertIsNone(legacy["match_score"])
        self.assertIsNone(legacy["relevance_score"])

        # No raw connector payload, raw_value key, or raw column keys anywhere.
        forbidden_keys = {
            "raw_value", "raw_data_json", "source_fields_json", "raw_item_id",
            "field_issues_json", "source_skills_json", "canonical_skills_json",
        }

        def walk(value):
            if isinstance(value, dict):
                for key, nested in value.items():
                    self.assertNotIn(key, forbidden_keys)
                    walk(nested)
            elif isinstance(value, list):
                for nested in value:
                    walk(nested)

        walk(data)
        blob = json.dumps(data, ensure_ascii=False)
        for canary in (
            "RAW_CANARY_123", "TOP_RAW_CANARY", "SOURCE_CANARY_456",
            "NESTED_RAW_CANARY", "VALID_RAW_CANARY", "INVALID_RAW_CANARY",
            "UNVALIDATED_RAW_CANARY", "COMPLETENESS_RAW_CANARY",
            "PROVENANCE_RAW_CANARY", "PROVENANCE_KEY_RAW_CANARY",
            "LEGACY_RAW_CANARY_789", "LEGACY_SOURCE_CANARY_000",
        ):
            self.assertNotIn(canary, blob)

        facets_response = self.client.get("/api/opportunities/facets", headers=self.cookie)
        self.assertEqual(facets_response.status_code, 200, facets_response.text)
        facets = facets_response.json()
        self.assertEqual(facets["total"], 2)
        self.assertEqual(facets["categories"].get("web_development", 0) >= 1, True)
        self.assertEqual(facets["sources"]["karlancer"], 1)

    def test_legacy_unknown_skill_filter_still_matches_parenthetical_tag(self):
        wid = self._insert(
            source="ponisha",
            title="ویرایش فایل ورد",
            description="یک پروژه ساده",
            url="https://ponisha.ir/project/299",
            skills=["ورد (Word)"],
            budget="۱۰۰,۰۰۰ تومان",
            budget_min=100_000,
            budget_max=100_000,
            budget_type="fixed",
        )
        data, ids = self._ids_for(skill="Word")
        self.assertEqual(ids, [wid])
        item = data["items"][0]
        self.assertEqual(item["match_reasons"][0]["type"], "skill")
        self.assertIsNone(item["match_score"])
        self.assertIsNone(item["relevance_score"])


class SharedTaxonomySearchTests(_Phase3APITestCase):
    def test_shared_taxonomy_detects_extra_canonical_names_and_aliases(self):
        self.assertEqual(
            [canonical for _, _, canonical in skill_taxonomy.detect_skills("Persian Typing")],
            ["Persian Typing"],
        )
        self.assertIn("Persian Typing",
                      skill_taxonomy.free_text_skills("نیاز به تایپ فارسی داریم"))
        self.assertNotIn("Persian Typing",
                         skill_taxonomy.free_text_skills("بدون تایپ فارسی"))
        self.assertEqual(
            [canonical for _, _, canonical in skill_taxonomy.detect_skills("Django")],
            ["Django"],
        )
        self.assertEqual(skill_taxonomy.related_skills("React"), ("React",))
        self.assertEqual(skill_taxonomy.infer_parents(["Django"]), {"Python": "Django"})
        parents = skill_taxonomy.infer_parents(["Next.js"])
        self.assertEqual(parents.get("React"), "Next.js")
        self.assertEqual(parents.get("JavaScript"), "React")

    def test_persian_english_alias_and_inferred_skill_search(self):
        ids = self._seed_shared_taxonomy_rows()

        for query in ("Django", "جنگو"):
            data, found = self._ids_for(search=query)
            self.assertEqual(set(found), {ids["django"]}, query)
            self.assertEqual(found, [ids["django"]], query)  # no duplicates
            self.assertIsNotNone(data["items"][0]["match_score"])
            self.assertEqual(data["items"][0]["relevance_score"],
                             data["items"][0]["match_score"])

        # Django deterministically implies Python; plain Python matches it.
        for query in ("Python", "پایتون"):
            _, found = self._ids_for(search=query)
            self.assertEqual(set(found), {ids["django"]}, query)
            self.assertEqual(len(found), 1, query)

        # React matches the tag alias and the inferred React from Next.js,
        # never React Native or Django.
        for query in ("React", "ری‌اکت"):
            data, found = self._ids_for(search=query)
            self.assertEqual(set(found), {ids["react"], ids["nextjs"]}, query)
            self.assertEqual(len(found), len(set(found)), query)
            for item in data["items"]:
                self.assertEqual(item["relevance_score"], item["match_score"])

        for query in ("Next.js", "نکست جی اس"):
            _, found = self._ids_for(search=query)
            self.assertEqual(set(found), {ids["nextjs"]}, query)

        for query in ("Persian Typing", "تایپ فارسی"):
            _, found = self._ids_for(search=query)
            self.assertEqual(set(found), {ids["typing"]}, query)
            self.assertEqual(len(found), 1, query)

        # Combined Persian/English query terms are ANDed but a row appears once
        # even when both its direct Django and inferred Python evidence match.
        data, found = self._ids_for(search="Django پایتون")
        self.assertEqual(found, [ids["django"]])
        self.assertEqual(data["total"], 1)
        text_reasons = [r for r in data["items"][0]["match_reasons"] if r["type"] == "text"]
        self.assertEqual(len(text_reasons), 2)

    def test_canonical_skill_filters_aliases_inference_and_no_duplicates(self):
        ids = self._seed_shared_taxonomy_rows()

        _, found = self._ids_for(skill="پایتون")
        self.assertEqual(found, [ids["django"]])

        data, found = self._ids_for(skill="React")
        self.assertEqual(set(found), {ids["react"], ids["nextjs"]})
        self.assertEqual(len(found), len(set(found)))
        by_id = {item["id"]: item for item in data["items"]}
        inferred_reasons = by_id[ids["nextjs"]]["match_reasons"]
        self.assertTrue(any("استنتاج قطعی از Next.js" in r.get("details", "")
                            for r in inferred_reasons))

        # exact_skills only accepts official tag evidence, not inference.
        _, found = self._ids_for(skill="React", exact_skills="true")
        self.assertEqual(found, [ids["react"]])

        data, found = self._ids_for(skills_all="React")
        self.assertEqual(set(found), {ids["react"], ids["nextjs"]})
        self.assertEqual(len(found), len(set(found)))
        _, found_exact = self._ids_for(skills_all="React", exact_skills="true")
        self.assertEqual(found_exact, [ids["react"]])

        data, found = self._ids_for(skills_any="Persian Typing,React")
        self.assertEqual(set(found), {ids["typing"], ids["react"], ids["nextjs"]})
        self.assertEqual(len(found), len(set(found)))

        # OR filters where both values match one row still yield that row once.
        data, found = self._ids_for(skill="Python,Django")
        self.assertEqual(found, [ids["django"]])
        self.assertEqual(data["total"], 1)

        # Exclusion also uses shared inference: both explicit and inferred React
        # rows disappear; unrelated rows remain.
        _, found = self._ids_for(skills_excluded="React")
        self.assertEqual(set(found),
                         {ids["django"], ids["typing"], ids["react_native"]})

    def test_multi_word_skill_alias_in_mixed_query_is_not_split(self):
        ids = self._seed_shared_taxonomy_rows()
        for query in ("پروژه React Native", "پروژه ری‌اکت"):
            if "Native" in query:
                _, found = self._ids_for(search=query)
                self.assertEqual(found, [ids["react_native"]], query)
            else:
                _, found = self._ids_for(search=query)
                self.assertEqual(set(found), {ids["react"], ids["nextjs"]}, query)
        self.assertEqual(main._search_terms("پروژه React Native"),
                         [("word", "پروژه"), ("skill", "React Native")])
        self.assertEqual(main._search_terms("پروژه Tailwind CSS"),
                         [("word", "پروژه"), ("skill", "Tailwind CSS")])

    def test_search_parse_endpoint_exposes_canonical_alias_skills(self):
        origin = "http://localhost:5173"
        if security.ALLOWED_ORIGINS:
            origin = sorted(security.ALLOWED_ORIGINS)[0]
        headers = {**self.cookie, "Origin": origin}
        response = self.client.post(
            "/api/search/parse",
            json={"query": "پروژه تایپ فارسی با ری‌اکت"},
            headers=headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(set(body["filters"]["skills_all"]), {"Persian Typing", "React"})
        self.assertIn("Persian Typing", body["skill_labels"])
        self.assertIn("React", body["skill_labels"])

        direct = search_parser.parse("پروژه Django با پایتون")
        self.assertIn("Django", direct["filters"]["skills_all"])
        self.assertIn("Python", direct["filters"]["skills_all"])


if __name__ == "__main__":
    unittest.main()
