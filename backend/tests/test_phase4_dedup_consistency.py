"""Offline Phase 4 tests: unified dedup consistency across pipeline/Search.

Every test uses a temporary SQLite file via ``database.DB_PATH``; the real
``backend/projectx.db`` is never opened or modified. No network calls are made.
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

_TMP_ROOT = Path(tempfile.mkdtemp(prefix="projectx_phase4_import_"))
os.environ.setdefault("PROJECTX_DB_PATH", str(_TMP_ROOT / "import_placeholder.db"))

import database  # noqa: E402
import main  # noqa: E402
import security  # noqa: E402
from connectors import dedup, pipeline  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


class _Phase4TestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="projectx_phase4_"))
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
                    "phase4@example.test",
                    "کاربر فاز چهار",
                    "",
                    datetime.now(timezone.utc).isoformat(),
                    "React,Python,Django,Next.js",
                    "پروژه,سایت,فروشگاه",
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
        self.write_headers = {**self.cookie, "Origin": "http://localhost:5173"}

    def tearDown(self):
        self.client.close()
        self.patcher.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- DB / API helpers ------------------------------------------------

    def _conn(self):
        return database.get_connection()

    def _insert(self, **fields):
        n = next(self._ids)
        seen = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        fields.setdefault("source", "ponisha")
        fields.setdefault("source_project_id", f"phase4-{n}")
        fields.setdefault("title", f"پروژه تست {n}")
        fields.setdefault("description", "")
        fields.setdefault("url", f"https://example.test/phase4/{n}")
        fields.setdefault("content_hash", f"phase4-hash-{n}")
        fields.setdefault("skills", "[]")
        fields.setdefault("proposal_count", 2)
        fields.setdefault("age_days", 1)
        fields.setdefault("first_seen_at", seen)
        fields.setdefault("last_seen_at", seen)
        fields.setdefault("updated_at", seen)
        for key in list(fields):
            value = fields[key]
            if (key == "skills" or key.endswith("_json")) and not isinstance(value, str):
                fields[key] = json.dumps(value, ensure_ascii=False)
        columns = ", ".join(fields)
        placeholders = ", ".join("?" for _ in fields)
        conn = self._conn()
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

    def _search(self, **params):
        return self._get("/api/opportunities", limit=50, **params)

    def _raw_item(self, source, pid, title, description, url, **overrides):
        raw = {
            "source": source,
            "source_project_id": pid,
            "title": title,
            "description": description,
            "url": url,
            "skills": ["React"],
            "currency": "IRT",
            "budget_min": 100_000,
            "budget_max": 600_000,
            "price_raw": "۱۰۰٬۰۰۰ تومان تا ۶۰۰٬۰۰۰ تومان",
            "proposal_count": 4,
            "age_days": 2,
            "raw_data": {"secret_payload": "PHASE4_RAW_CANARY_DEFAULT"},
        }
        raw.update(overrides)
        return raw

    def _process(self, source, items):
        conn = self._conn()
        try:
            result = pipeline.process_items(conn, source, items)
            conn.commit()
            return result
        finally:
            conn.close()

    def _rows(self, table="opportunities"):
        conn = self._conn()
        try:
            return conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
        finally:
            conn.close()

    def _links(self):
        return self._rows("opportunity_duplicate_links")

    def _set_state(self, opportunity_id, state):
        conn = self._conn()
        try:
            conn.execute(
                "INSERT INTO user_opportunity_states(user_id,opportunity_id,state,updated_at) "
                "VALUES(?,?,?,CURRENT_TIMESTAMP) "
                "ON CONFLICT(user_id,opportunity_id) DO UPDATE SET "
                "state=excluded.state,updated_at=CURRENT_TIMESTAMP",
                (self.user_id, opportunity_id, state),
            )
            conn.commit()
        finally:
            conn.close()

    def _state_snapshot(self):
        return [dict(row) for row in self._rows("user_opportunity_states")]

    def _patch_state(self, opportunity_id, state):
        response = self.client.patch(
            f"/api/opportunities/{opportunity_id}/state",
            json={"user_state": state},
            headers=self.write_headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _self_states(self, opportunity_ids=None):
        rows = self._conn()
        try:
            if opportunity_ids is None:
                records = rows.execute(
                    "SELECT * FROM user_opportunity_states WHERE user_id=? ORDER BY opportunity_id",
                    (self.user_id,),
                ).fetchall()
            else:
                ids = sorted(set(opportunity_ids))
                placeholders = ",".join("?" for _ in ids)
                records = rows.execute(
                    "SELECT * FROM user_opportunity_states "
                    f"WHERE user_id=? AND opportunity_id IN ({placeholders}) "
                    "ORDER BY opportunity_id",
                    (self.user_id, *ids),
                ).fetchall()
            return {row["opportunity_id"]: row["state"] for row in records}
        finally:
            rows.close()

    def _walk_keys(self, value, fn):
        if isinstance(value, dict):
            for key, nested in value.items():
                fn(key)
                self._walk_keys(nested, fn)
        elif isinstance(value, list):
            for nested in value:
                self._walk_keys(nested, fn)

    # -- tests -----------------------------------------------------------

    def test_multi_source_project_yields_one_search_result_and_keeps_records(self):
        title = "تولید صدای اختصاصی برای پروژه مشترک"
        description = "نیاز به ضبط صدا و طراحی صدای یکسان برای پروژه تست فاز چهار"
        result_rgb = self._process("rgb", [self._raw_item(
            "rgb", "p4-multi-rgb", title, description,
            "https://rgb.ir/projects/p4-multi-rgb/",
            raw_data={"secret_payload": "PHASE4_RGB_RAW_CANARY"},
        )])
        self.assertEqual(result_rgb["result"]["items_new"], 1)
        result_lancer = self._process("lancerify", [self._raw_item(
            "lancerify", "p4-multi-lan", title, description,
            "https://lancerify.com/project/p4-multi-lan",
            budget_min=200_000,
            budget_max=200_000,
            price_raw="۲۰۰٬۰۰۰ تومان",
            raw_data={"secret_payload": "PHASE4_LAN_RAW_CANARY"},
        )])
        self.assertEqual(result_lancer["result"]["items_new"], 1)
        self.assertEqual(result_lancer["result"]["items_duplicate"], 1)

        opportunities = self._rows()
        self.assertEqual(len(opportunities), 2)
        self.assertEqual(len(self._rows("raw_opportunities")), 2)
        self.assertEqual(self._rows("raw_opportunities")[0]["raw_json"].count("CANARY"), 1)
        by_source = {row["source"]: row for row in opportunities}
        self.assertEqual(set(by_source), {"rgb", "lancerify"})

        links = self._links()
        self.assertEqual(len(links), 1)
        link = links[0]
        self.assertEqual(link["primary_source"], "rgb")
        self.assertEqual(link["duplicate_source"], "lancerify")
        primary_id = link["primary_opportunity_id"]
        duplicate_id = link["duplicate_opportunity_id"]
        self.assertEqual(primary_id, by_source["rgb"]["id"])
        self.assertEqual(duplicate_id, by_source["lancerify"]["id"])
        self.assertEqual(link["reason"], "same_content_fingerprint")

        data = self._search()
        self.assertEqual(
            set(data), {"items", "total", "limit", "offset", "has_more", "unevaluated"}
        )
        self.assertEqual(data["total"], 1)
        self.assertEqual(len(data["items"]), 1)
        item = data["items"][0]
        self.assertEqual(item["id"], primary_id)
        self.assertEqual(item["canonical_id"], primary_id)
        self.assertEqual(item["duplicate_count"], 1)
        self.assertEqual(sorted(item["linked_sources"]), ["lancerify", "rgb"])
        linked = {entry["id"]: entry for entry in item["linked_opportunities"]}
        self.assertEqual(set(linked), {primary_id, duplicate_id})
        self.assertEqual(
            [entry_id for entry_id, entry in linked.items() if entry["is_canonical"]],
            [primary_id],
        )
        self.assertEqual(linked[duplicate_id]["source"], "lancerify")
        self.assertEqual(linked[primary_id]["source"], "rgb")
        urls_by_source = {entry["source"]: entry["url"] for entry in item["linked_opportunities"]}
        self.assertEqual(set(urls_by_source), {"rgb", "lancerify"})
        self.assertIn("rgb.ir", urls_by_source["rgb"])
        self.assertIn("lancerify.com", urls_by_source["lancerify"])
        self.assertNotEqual(urls_by_source["rgb"], urls_by_source["lancerify"])
        conflict_fields = {conflict["field"] for conflict in item["conflicts"]}
        self.assertIn("price", conflict_fields)
        price_conflict = next(c for c in item["conflicts"] if c["field"] == "price")
        self.assertEqual({value["record_id"] for value in price_conflict["values"]},
                         {primary_id, duplicate_id})

        # Search is deterministic and never leaks raw connector payloads.
        self.assertEqual(self._search()["items"][0]["id"], primary_id)
        blob = json.dumps(data, ensure_ascii=False)
        self.assertNotIn("PHASE4_RGB_RAW_CANARY", blob)
        self.assertNotIn("PHASE4_LAN_RAW_CANARY", blob)
        forbidden = {
            "raw_value", "raw_data_json", "source_fields_json", "raw_item_id",
            "field_issues_json", "source_skills_json", "canonical_skills_json",
        }
        self._walk_keys(data, lambda key: self.assertNotIn(key, forbidden))

        # Source filter/facets also match linked (non-canonical) sources.
        for src in ("rgb", "lancerify"):
            filtered = self._search(source=src)
            self.assertEqual(filtered["total"], 1)
            self.assertEqual(filtered["items"][0]["id"], primary_id)

        facets = self._get("/api/opportunities/facets")
        self.assertEqual(facets["total"], 1)
        self.assertEqual(facets["sources"], {"rgb": 1, "lancerify": 1})
        self.assertEqual(sum(facets["sources"].values()), 2)
        self.assertEqual(sum(facets["categories"].values()), 1)
        self.assertEqual(len(self._rows()), 2)
        self.assertEqual(len(self._rows("raw_opportunities")), 2)

    def test_updating_one_source_preserves_other_row_and_exposes_conflicts(self):
        title = "پروژه مشترک برای آزمون به‌روزرسانی"
        description = "توضیح کامل پروژه مشترک فاز چهار برای آزمون جداسازی منابع"
        self._process("rgb", [self._raw_item(
            "rgb", "p4-update-rgb", title, description,
            "https://rgb.ir/projects/p4-update-rgb/", status="open",
            proposal_count=3,
        )])
        self._process("lancerify", [self._raw_item(
            "lancerify", "p4-update-lan", title, description,
            "https://lancerify.com/project/p4-update-lan",
            status="open", proposal_count=5, budget_min=200_000, budget_max=200_000,
            price_raw="۲۰۰٬۰۰۰ تومان",
        )])
        before = {row["source"]: dict(row) for row in self._rows()}
        self.assertEqual(set(before), {"rgb", "lancerify"})
        before_links = [dict(row) for row in self._links()]
        self.assertEqual(len(before_links), 1)
        first_search = self._search()
        self.assertEqual(first_search["total"], 1)
        canonical_id = first_search["items"][0]["id"]
        self.assertEqual(canonical_id, before_links[0]["primary_opportunity_id"])

        # Re-fetch the same lancerify project with changed status/price/proposals.
        updated = self._process("lancerify", [self._raw_item(
            "lancerify", "p4-update-lan", title, description,
            "https://lancerify.com/project/p4-update-lan",
            status="closed", proposal_count=9, budget_min=400_000, budget_max=500_000,
            price_raw="۴۰۰٬۰۰۰ تا ۵۰۰٬۰۰۰ تومان",
            raw_data={"secret_payload": "PHASE4_UPDATE_RAW_CANARY"},
        )])
        self.assertEqual(updated["result"]["items_new"], 0)

        after = {row["source"]: dict(row) for row in self._rows()}
        self.assertEqual(len(after), 2)
        # The other source's row was not overwritten or touched at all.
        self.assertEqual(after["rgb"], before["rgb"])
        # Same-source update stays on its own row and keeps first_seen.
        self.assertEqual(after["lancerify"]["id"], before["lancerify"]["id"])
        self.assertEqual(after["lancerify"]["first_seen_at"],
                         before["lancerify"]["first_seen_at"])
        self.assertEqual(after["lancerify"]["title"], title)
        self.assertEqual(after["lancerify"]["description"], description)
        self.assertEqual(after["lancerify"]["source_status"], "closed")
        self.assertEqual(after["lancerify"]["proposal_count"], 9)
        self.assertEqual(len(self._rows("raw_opportunities")), 3)
        self.assertEqual(len(self._links()), 1)
        self.assertEqual(
            [(r["id"], r["primary_opportunity_id"], r["duplicate_opportunity_id"])
             for r in self._links()],
            [(r["id"], r["primary_opportunity_id"], r["duplicate_opportunity_id"])
             for r in before_links],
        )

        second_search = self._search()
        self.assertEqual(second_search["total"], 1)
        item = second_search["items"][0]
        self.assertEqual(item["id"], canonical_id)
        self.assertEqual(item["canonical_id"], canonical_id)
        conflicts = {conflict["field"]: conflict for conflict in item["conflicts"]}
        self.assertIn("status", conflicts)
        self.assertIn("proposal_count", conflicts)
        self.assertIn("price", conflicts)
        status_values = {entry["source"]: entry["value"] for entry in conflicts["status"]["values"]}
        self.assertEqual(status_values, {"rgb": "open", "lancerify": "closed"})
        proposal_values = {
            entry["source"]: entry["value"] for entry in conflicts["proposal_count"]["values"]
        }
        self.assertEqual(proposal_values, {"rgb": 3, "lancerify": 9})
        linked = {entry["source"]: entry for entry in item["linked_opportunities"]}
        self.assertEqual(linked["lancerify"]["status"], "closed")
        self.assertEqual(linked["rgb"]["status"], "open")

    def test_different_projects_with_similar_titles_or_same_source_text_not_merged(self):
        title = "عنوان بسیار مشابه برای پروژه‌های مستقل"
        desc_one = "شرح نخست پروژه برای آزمون عدم ادغام نادرست"
        self._process("rgb", [self._raw_item(
            "rgb", "p4-similar-a", title, desc_one,
            "https://rgb.ir/projects/p4-similar-a/",
        )])
        # Same source, identical title+description, different canonical URL/id:
        # must stay two separate projects (same-source text is not evidence).
        self._process("rgb", [self._raw_item(
            "rgb", "p4-similar-b", title, desc_one,
            "https://rgb.ir/projects/p4-similar-b/",
        )])
        # Different source, same title but different description: title alone
        # is never enough for a cross-source merge.
        self._process("lancerify", [self._raw_item(
            "lancerify", "p4-similar-c", title,
            "شرح کاملاً متفاوت پروژه برای آزمون عنوان مشابه",
            "https://lancerify.com/project/p4-similar-c",
        )])
        # Cross-source identical content is ambiguous because the same source
        # has two distinct rows with that fingerprint, so no guess is made.
        self._process("lancerify", [self._raw_item(
            "lancerify", "p4-similar-d", title, desc_one,
            "https://lancerify.com/project/p4-similar-d",
        )])
        opportunities = self._rows()
        self.assertEqual(len(opportunities), 4)
        self.assertEqual(len({row["id"] for row in opportunities}), 4)
        self.assertEqual(self._links(), [])
        data = self._search()
        self.assertEqual(data["total"], 4)
        self.assertEqual(len(data["items"]), 4)
        self.assertEqual({item["id"] for item in data["items"]},
                         {row["id"] for row in opportunities})
        self.assertTrue(all(item["duplicate_count"] == 0 for item in data["items"]))
        facets = self._get("/api/opportunities/facets")
        self.assertEqual(facets["total"], 4)
        self.assertEqual(sum(facets["sources"].values()), 4)

    def test_legacy_and_canonical_rows_group_once_with_deterministic_canonical_winner(self):
        title = "پروژه لگاسی و کانونیکال یکسان"
        description = "توضیح یکسان برای هر دو رکورد لگاسی و کانونیکال در آزمون فاز چهار"
        legacy_id = self._insert(
            source="karlancer",
            title=title,
            description=description,
            url="https://karlancer.com/project/p4-legacy",
            skills=["Python"],
            budget="۳۰۰٬۰۰۰ تومان",
            budget_min=300_000,
            budget_max=300_000,
            budget_type="fixed",
            proposal_count=3,
            age_days=2,
            raw_data_json={"secret": "PHASE4_LEGACY_RAW_CANARY"},
            source_fields_json={"secret": "PHASE4_LEGACY_SOURCE_CANARY"},
        )
        # Inserted later, but validated canonical row is the deterministic winner.
        canonical_id = self._insert(
            source="ponisha",
            title=title,
            description=description,
            url="https://ponisha.ir/project/p4-canonical",
            skills=["React"],
            canonical_skills_json=["React"],
            source_skills_json=["React"],
            canonical_category="web_development",
            price_type="fixed",
            price_min_irr=2_000_000,
            price_max_irr=2_000_000,
            currency="IRR",
            price_unit="project",
            source_status="open",
            normalized_schema_version="normalized_opportunity_v1",
            validation_status="valid",
            budget="۲۰۰٬۰۰۰ تومان",
            budget_min=200_000,
            budget_max=200_000,
            budget_type="fixed",
            proposal_count=3,
            age_days=2,
            raw_data_json={"secret": "PHASE4_CANONICAL_RAW_CANARY"},
            source_fields_json={"secret": "PHASE4_CANONICAL_SOURCE_CANARY"},
            features_json=[{
                "name": "priority", "type": "string", "source": "ponisha.ir",
                "value": "high", "extraction_method": "source_json_field",
                "validity": "valid", "raw_value": "PHASE4_FEATURE_RAW_CANARY",
            }],
        )
        self.assertGreater(canonical_id, legacy_id)
        self.assertEqual(self._links(), [])  # legacy rows may have no recorded link yet

        data = self._search()
        self.assertEqual(
            set(data), {"items", "total", "limit", "offset", "has_more", "unevaluated"}
        )
        self.assertEqual(data["total"], 1)
        item = data["items"][0]
        self.assertEqual(item["id"], canonical_id)
        self.assertEqual(item["canonical_id"], canonical_id)
        self.assertEqual(item["duplicate_count"], 1)
        self.assertEqual(
            {entry["id"] for entry in item["linked_opportunities"]},
            {legacy_id, canonical_id},
        )
        self.assertEqual(
            [entry["id"] for entry in item["linked_opportunities"] if entry["is_canonical"]],
            [canonical_id],
        )
        conflict_fields = {conflict["field"] for conflict in item["conflicts"]}
        self.assertIn("skills", conflict_fields)
        blob = json.dumps(data, ensure_ascii=False)
        for canary in (
            "PHASE4_LEGACY_RAW_CANARY", "PHASE4_LEGACY_SOURCE_CANARY",
            "PHASE4_CANONICAL_RAW_CANARY", "PHASE4_CANONICAL_SOURCE_CANARY",
            "PHASE4_FEATURE_RAW_CANARY",
        ):
            self.assertNotIn(canary, blob)
        forbidden = {
            "raw_value", "raw_data_json", "source_fields_json", "raw_item_id",
            "field_issues_json", "source_skills_json", "canonical_skills_json",
        }
        self._walk_keys(data, lambda key: self.assertNotIn(key, forbidden))

        for src in ("ponisha", "karlancer"):
            filtered = self._search(source=src)
            self.assertEqual(filtered["total"], 1)
            self.assertEqual(filtered["items"][0]["id"], canonical_id)
            self.assertEqual(
                {entry["id"] for entry in filtered["items"][0]["linked_opportunities"]},
                {legacy_id, canonical_id},
            )
        facets = self._get("/api/opportunities/facets")
        self.assertEqual(facets["total"], 1)
        self.assertEqual(facets["sources"], {"ponisha": 1, "karlancer": 1})
        self.assertEqual(sum(facets["categories"].values()), 1)
        self.assertEqual(len(self._rows()), 2)

    def test_canonical_url_evidence_groups_legacy_and_canonical_across_sources(self):
        legacy_id = self._insert(
            source="karlancer",
            title="عنوان متفاوت قدیمی",
            description="توضیح متفاوت قدیمی",
            url="https://www.example.com/project/URL-77/?utm_source=legacy",
            skills=["Python"],
            budget="۱۰۰٬۰۰۰ تومان",
            budget_min=100_000,
            budget_max=100_000,
            budget_type="fixed",
        )
        canonical_id = self._insert(
            source="ponisha",
            title="عنوان ذخیره‌شده کانونیکال",
            description="توضیح ذخیره‌شده کانونیکال",
            url="https://example.com/project/URL-77",
            skills=["React"],
            canonical_skills_json=["React"],
            canonical_category="web_development",
            price_type="fixed",
            price_min_irr=1_000_000,
            price_max_irr=1_000_000,
            currency="IRR",
            price_unit="project",
            source_status="open",
            normalized_schema_version="normalized_opportunity_v1",
            validation_status="valid",
            budget="۱۰۰٬۰۰۰ تومان",
            budget_min=100_000,
            budget_max=100_000,
            budget_type="fixed",
        )
        data = self._search()
        self.assertEqual(data["total"], 1)
        item = data["items"][0]
        self.assertEqual(item["id"], canonical_id)
        self.assertEqual({entry["id"] for entry in item["linked_opportunities"]},
                         {legacy_id, canonical_id})
        conflict_fields = {conflict["field"] for conflict in item["conflicts"]}
        self.assertTrue({"title", "description", "skills"} <= conflict_fields)

    def test_filters_facets_total_and_pagination_align_with_unique_canonical_results(self):
        shared_title = "پروژه مشترک گروه تکراری برای فیلترها"
        shared_desc = "توضیح یکسان گروه تکراری برای آزمون فیلتر و صفحه‌بندی"
        canonical_group_id = self._insert(
            source="ponisha",
            title=shared_title,
            description=shared_desc,
            url="https://ponisha.ir/project/p4-filter-group",
            skills=["React"],
            canonical_skills_json=["React"],
            source_skills_json=["React"],
            canonical_category="web_development",
            price_type="fixed",
            price_min_irr=1_000_000_000,
            price_max_irr=1_000_000_000,
            currency="IRR",
            price_unit="project",
            source_status="open",
            normalized_schema_version="normalized_opportunity_v1",
            validation_status="valid",
            budget="۱۰۰٬۰۰۰٬۰۰۰ تومان",
            budget_min=100_000_000,
            budget_max=100_000_000,
            budget_type="fixed",
            proposal_count=2,
            age_days=1,
        )
        duplicate_group_id = self._insert(
            source="karlancer",
            title=shared_title,
            description=shared_desc,
            url="https://karlancer.com/project/p4-filter-dup",
            skills=["Python"],
            canonical_category="web_development",
            source_status="closed",
            budget="۲۰۰٬۰۰۰٬۰۰۰ تومان",
            budget_min=200_000_000,
            budget_max=200_000_000,
            budget_type="fixed",
            proposal_count=8,
            age_days=5,
        )
        legacy_other_id = self._insert(
            source="karlancer",
            title="پروژه پایتون مستقل",
            description="توضیح مستقل دو برای آزمون فیلتر پایتون",
            url="https://karlancer.com/project/p4-python-other",
            skills=["Python"],
            canonical_category="web_development",
            source_status="closed",
            price_type="range",
            budget="۲۰٬۰۰۰٬۰۰۰ تا ۳۰٬۰۰۰٬۰۰۰ تومان",
            budget_min=20_000_000,
            budget_max=30_000_000,
            budget_type="range",
            proposal_count=7,
            age_days=10,
        )
        canonical_other_id = self._insert(
            source="ponisha",
            title="پروژه ری‌اکت دوم",
            description="توضیح مستقل سه برای آزمون فیلتر ری‌اکت",
            url="https://ponisha.ir/project/p4-react-other",
            skills=["React"],
            canonical_skills_json=["React"],
            source_skills_json=["React"],
            canonical_category="web_development",
            price_type="range",
            price_min_irr=500_000_000,
            price_max_irr=900_000_000,
            currency="IRR",
            price_unit="project",
            source_status="open",
            normalized_schema_version="normalized_opportunity_v1",
            validation_status="valid",
            budget="۵۰٬۰۰۰٬۰۰۰ تا ۹۰٬۰۰۰٬۰۰۰ تومان",
            budget_min=50_000_000,
            budget_max=90_000_000,
            budget_type="range",
            proposal_count=4,
            age_days=2,
        )
        self.assertGreater(duplicate_group_id, canonical_group_id)
        expected_ids = {canonical_group_id, legacy_other_id, canonical_other_id}

        all_data = self._search()
        self.assertEqual(all_data["total"], 3)
        self.assertEqual({item["id"] for item in all_data["items"]}, expected_ids)
        self.assertNotIn(duplicate_group_id, {item["id"] for item in all_data["items"]})
        group_item = next(i for i in all_data["items"] if i["id"] == canonical_group_id)
        self.assertEqual(group_item["duplicate_count"], 1)
        self.assertEqual(sorted(group_item["linked_sources"]), ["karlancer", "ponisha"])

        # Source filter matches linked sources too while returning one canonical
        # project; facets count each unique project once per present source.
        ponisha = self._search(source="ponisha")
        self.assertEqual(ponisha["total"], 2)
        self.assertEqual({i["id"] for i in ponisha["items"]},
                         {canonical_group_id, canonical_other_id})
        karlancer = self._search(source="karlancer")
        self.assertEqual(karlancer["total"], 2)
        self.assertEqual({i["id"] for i in karlancer["items"]},
                         {canonical_group_id, legacy_other_id})

        # Skill filter: hidden duplicate row's legacy Python skill does not make
        # the canonical React group match Python.
        react = self._search(skill="React")
        self.assertEqual(react["total"], 2)
        self.assertEqual({i["id"] for i in react["items"]},
                         {canonical_group_id, canonical_other_id})
        python = self._search(skill="Python")
        self.assertEqual(python["total"], 1)
        self.assertEqual(python["items"][0]["id"], legacy_other_id)
        skills_all = self._search(skills_all="React")
        self.assertEqual(skills_all["total"], 2)
        excluded = self._search(skills_excluded="React")
        self.assertEqual(excluded["total"], 1)
        self.assertEqual(excluded["items"][0]["id"], legacy_other_id)

        # Status/price-type/budget filters operate on the canonical rows.
        opened = self._search(status="open")
        self.assertEqual({i["id"] for i in opened["items"]},
                         {canonical_group_id, canonical_other_id})
        closed = self._search(status="closed")
        self.assertEqual([i["id"] for i in closed["items"]], [legacy_other_id])
        fixed = self._search(price_type="fixed")
        self.assertEqual([i["id"] for i in fixed["items"]], [canonical_group_id])
        ranged = self._search(price_type="range")
        self.assertEqual({i["id"] for i in ranged["items"]},
                         {legacy_other_id, canonical_other_id})
        high_budget = self._search(budget_min=60_000_000)
        self.assertEqual({i["id"] for i in high_budget["items"]},
                         {canonical_group_id, canonical_other_id})
        low_budget = self._search(budget_max=40_000_000)
        self.assertEqual([i["id"] for i in low_budget["items"]], [legacy_other_id])

        # User state filter also applies once per canonical result.
        conn = self._conn()
        try:
            conn.execute(
                "INSERT INTO user_opportunity_states(user_id,opportunity_id,state,updated_at) "
                "VALUES(?,?,?,CURRENT_TIMESTAMP)",
                (self.user_id, canonical_group_id, "saved"),
            )
            conn.commit()
        finally:
            conn.close()
        saved = self._search(state="saved")
        self.assertEqual(saved["total"], 1)
        self.assertEqual(saved["items"][0]["id"], canonical_group_id)

        # Search query relevance returns unique canonical results too.
        query = self._search(search="React")
        self.assertEqual(query["total"], 2)
        self.assertEqual(len({i["id"] for i in query["items"]}), 2)

        # Facets count unique projects; sources overlap for multi-source projects.
        facets = self._get("/api/opportunities/facets")
        self.assertEqual(facets["total"], 3)
        self.assertEqual(facets["sources"], {"ponisha": 2, "karlancer": 2})
        self.assertEqual(sum(facets["sources"].values()), 4)
        self.assertEqual(sum(facets["categories"].values()), facets["total"])
        self.assertEqual(facets["with_budget"], 3)
        self.assertEqual(facets["with_proposals"], 3)
        self.assertEqual(facets["with_age"], 3)

        # Pagination is applied after dedup/filtering, with stable total/keys.
        seen_ids = []
        for offset, has_more in ((0, True), (1, True), (2, False)):
            page = self._get("/api/opportunities", limit=1, offset=offset)
            self.assertEqual(page["total"], 3)
            self.assertEqual(page["limit"], 1)
            self.assertEqual(page["offset"], offset)
            self.assertEqual(page["has_more"], has_more)
            self.assertEqual(len(page["items"]), 1)
            seen_ids.append(page["items"][0]["id"])
        self.assertEqual(len(set(seen_ids)), 3)
        self.assertEqual(set(seen_ids), expected_ids)

        # Source-filtered totals/pages are also based on unique projects.
        karlancer_page_ids = []
        for offset, has_more in ((0, True), (1, False)):
            page = self._get("/api/opportunities", source="karlancer", limit=1, offset=offset)
            self.assertEqual(page["total"], 2)
            self.assertEqual(page["has_more"], has_more)
            self.assertEqual(len(page["items"]), 1)
            karlancer_page_ids.append(page["items"][0]["id"])
        self.assertEqual(set(karlancer_page_ids), {canonical_group_id, legacy_other_id})

    def test_three_source_shared_project_preserves_all_links_filters_and_facets(self):
        title = "پروژه مشترک سه منبع برای آزمون فاز چهار"
        description = "توضیح یکسان پروژه مشترک سه منبعه برای آزمون لینک‌ها و فیلترها"
        source_urls = {
            "rgb": "https://rgb.ir/projects/p4-three-rgb/",
            "lancerify": "https://lancerify.com/project/p4-three-lan",
            "termit": "https://termit.ir/project/p4-three-termit",
        }
        for source, url in source_urls.items():
            result = self._process(source, [self._raw_item(
                source, f"p4-three-{source}", title, description, url,
            )])
            self.assertEqual(result["result"]["items_new"], 1)
            if source != "rgb":
                self.assertEqual(result["result"]["items_duplicate"], 1)

        opportunities = self._rows()
        self.assertEqual(len(opportunities), 3)
        self.assertEqual(len(self._rows("raw_opportunities")), 3)
        self.assertEqual({row["source"] for row in opportunities},
                         {"rgb", "lancerify", "termit"})
        by_source = {row["source"]: row for row in opportunities}
        canonical_id = by_source["rgb"]["id"]
        links = self._links()
        self.assertEqual(len(links), 2)
        self.assertEqual({link["primary_opportunity_id"] for link in links}, {canonical_id})
        self.assertEqual({link["duplicate_opportunity_id"] for link in links},
                         {by_source["lancerify"]["id"], by_source["termit"]["id"]})
        self.assertEqual({link["primary_source"] for link in links}, {"rgb"})

        data = self._search()
        self.assertEqual(data["total"], 1)
        self.assertEqual(len(data["items"]), 1)
        item = data["items"][0]
        self.assertEqual(item["id"], canonical_id)
        self.assertEqual(item["canonical_id"], canonical_id)
        self.assertEqual(item["duplicate_count"], 2)
        self.assertEqual(sorted(item["linked_sources"]), ["lancerify", "rgb", "termit"])
        linked = item["linked_opportunities"]
        self.assertEqual(len(linked), 3)
        self.assertEqual(len({entry["id"] for entry in linked}), 3)
        linked_urls = {entry["source"]: entry["url"] for entry in linked}
        self.assertEqual(linked_urls, source_urls)
        self.assertEqual(
            [entry["source"] for entry in linked if entry["is_canonical"]], ["rgb"],
        )

        for source in source_urls:
            filtered = self._search(source=source)
            self.assertEqual(filtered["total"], 1)
            self.assertEqual(filtered["items"][0]["id"], canonical_id)
            self.assertEqual(
                {entry["source"]: entry["url"]
                 for entry in filtered["items"][0]["linked_opportunities"]},
                source_urls,
            )
            page = self._get("/api/opportunities", source=source, limit=1, offset=0)
            self.assertEqual(page["total"], 1)
            self.assertFalse(page["has_more"])

        facets = self._get("/api/opportunities/facets")
        self.assertEqual(facets["total"], 1)
        self.assertEqual(facets["sources"], {"rgb": 1, "lancerify": 1, "termit": 1})
        self.assertEqual(sum(facets["sources"].values()), 3)
        self.assertEqual(sum(facets["categories"].values()), 1)
        self.assertEqual(len(self._rows()), 3)
        self.assertEqual(len(self._rows("raw_opportunities")), 3)

    def test_user_states_on_noncanonical_and_mixed_rows_are_preserved(self):
        title = "پروژه مشترک برای حفظ وضعیت کاربر"
        description = "توضیح مشترک آزمون حفظ وضعیت کاربر روی رکوردهای پیوندشده فاز چهار"
        self._process("rgb", [self._raw_item(
            "rgb", "p4-state-rgb", title, description,
            "https://rgb.ir/projects/p4-state-rgb/",
        )])
        self._process("lancerify", [self._raw_item(
            "lancerify", "p4-state-lan", title, description,
            "https://lancerify.com/project/p4-state-lan",
        )])
        by_source = {row["source"]: row for row in self._rows()}
        canonical_id = by_source["rgb"]["id"]
        duplicate_id = by_source["lancerify"]["id"]
        standalone_id = self._insert(
            source="ponisha",
            title="پروژه مستقل آزمون وضعیت",
            description="توضیح مستقل برای وضعیت ذخیره‌شده",
            url="https://ponisha.ir/project/p4-state-standalone",
            skills=["React"],
            canonical_skills_json=["React"],
            canonical_category="web_development",
            source_status="open",
            price_type="fixed",
            price_min_irr=500_000_000,
            price_max_irr=500_000_000,
            currency="IRR",
            price_unit="project",
            budget="۵۰٬۰۰۰٬۰۰۰ تومان",
            budget_min=50_000_000,
            budget_max=50_000_000,
            budget_type="fixed",
            proposal_count=3,
            age_days=1,
        )

        # A saved state stored only on the non-canonical linked row survives.
        self._set_state(duplicate_id, "saved")
        self._set_state(standalone_id, "saved")
        before = self._state_snapshot()
        saved = self._search(state="saved")
        self.assertEqual(saved["total"], 2)
        self.assertEqual({item["id"] for item in saved["items"]},
                         {canonical_id, standalone_id})
        group_item = next(item for item in saved["items"] if item["id"] == canonical_id)
        self.assertEqual(group_item["user_state"], "saved")
        self.assertEqual(group_item["user_states"], ["new", "saved"])
        self.assertTrue(group_item["user_state_conflict"])
        linked_states = {
            entry["source"]: entry["user_state"]
            for entry in group_item["linked_opportunities"]
        }
        self.assertEqual(linked_states, {"rgb": "new", "lancerify": "saved"})
        # The default/new row's state is also still discoverable.
        self.assertEqual(self._state_snapshot(), before)
        new_rows = self._search(state="new")
        self.assertEqual(new_rows["total"], 1)
        self.assertEqual(new_rows["items"][0]["id"], canonical_id)

        # Add a conflicting explicit state on the canonical row without
        # deleting or replacing the saved state on the duplicate row.
        self._set_state(canonical_id, "rejected")
        mixed_before = self._state_snapshot()
        self.assertEqual(len(mixed_before), 3)
        saved_mixed = self._search(state="saved")
        self.assertEqual(saved_mixed["total"], 2)
        self.assertEqual({item["id"] for item in saved_mixed["items"]},
                         {canonical_id, standalone_id})
        rejected = self._search(state="rejected")
        self.assertEqual(rejected["total"], 1)
        rejected_item = rejected["items"][0]
        self.assertEqual(rejected_item["id"], canonical_id)
        self.assertEqual(rejected_item["user_states"], ["rejected", "saved"])
        self.assertTrue(rejected_item["user_state_conflict"])
        self.assertEqual(rejected_item["user_state"], "rejected")
        self.assertEqual(
            {entry["source"]: entry["user_state"]
             for entry in rejected_item["linked_opportunities"]},
            {"rgb": "rejected", "lancerify": "saved"},
        )
        # Source and user-state filters combine on the same unique group.
        combined = self._search(source="lancerify", state="rejected")
        self.assertEqual(combined["total"], 1)
        self.assertEqual(combined["items"][0]["id"], canonical_id)
        self.assertEqual(self._state_snapshot(), mixed_before)
        self.assertEqual(self._get("/api/opportunities/facets")["total"], 2)
        self.assertEqual(self._state_snapshot(), mixed_before)

    def test_patch_state_updates_all_linked_rows_atomically_for_this_user(self):
        title = "پروژه مشترک سه‌منبعی برای تغییر وضعیت گروهی"
        description = "توضیح مشترک آزمون انتشار اتمیک وضعیت کاربر روی همه ردیف‌های گروه"
        for source in ("rgb", "lancerify", "termit"):
            self._process(source, [self._raw_item(
                source, f"p4-patch-{source}", title, description,
                f"https://{source}.example.test/project/p4-patch-{source}",
            )])
        by_source = {row["source"]: row for row in self._rows()}
        group_ids = {by_source[src]["id"] for src in ("rgb", "lancerify", "termit")}
        canonical_id = by_source["rgb"]["id"]
        lancerify_id = by_source["lancerify"]["id"]
        termit_id = by_source["termit"]["id"]
        standalone_id = self._insert(
            source="ponisha",
            title="پروژه مستقل کنترل تغییر وضعیت",
            description="توضیح مستقل برای اطمینان از عدم اثر تغییر وضعیت گروه",
            url="https://ponisha.ir/project/p4-patch-standalone",
            skills=["React"],
            canonical_skills_json=["React"],
            canonical_category="web_development",
            source_status="open",
            price_type="fixed",
            price_min_irr=400_000_000,
            price_max_irr=400_000_000,
            currency="IRR",
            price_unit="project",
            budget="۴۰٬۰۰۰٬۰۰۰ تومان",
            budget_min=40_000_000,
            budget_max=40_000_000,
            budget_type="fixed",
            proposal_count=2,
            age_days=1,
        )
        conn = self._conn()
        try:
            cur = conn.execute(
                "INSERT INTO users(email,name,password_hash,email_verified_at,skills,keywords,specialty) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    "phase4-other@example.test", "کاربر دیگر", "",
                    datetime.now(timezone.utc).isoformat(),
                    "React", "پروژه", "برنامه‌نویس",
                ),
            )
            other_user_id = cur.lastrowid
            conn.execute(
                "INSERT INTO user_opportunity_states(user_id,opportunity_id,state,updated_at) "
                "VALUES(?,?,?,CURRENT_TIMESTAMP)",
                (other_user_id, canonical_id, "saved"),
            )
            conn.commit()
        finally:
            conn.close()

        # Conflicting pre-existing states must remain untouched until PATCH.
        self._set_state(canonical_id, "saved")
        self._set_state(lancerify_id, "rejected")
        self._set_state(standalone_id, "saved")
        # termit_id has no row yet, so it resolves to the default `new`.
        before = self._state_snapshot()
        self.assertEqual(self._self_states(group_ids),
                         {canonical_id: "saved", lancerify_id: "rejected"})
        initial = self._search()
        self.assertEqual(initial["total"], 2)
        group_item = next(i for i in initial["items"] if i["id"] == canonical_id)
        self.assertEqual(group_item["user_states"], ["new", "rejected", "saved"])
        self.assertTrue(group_item["user_state_conflict"])
        self.assertEqual(self._state_snapshot(), before)

        # PATCH through a non-canonical member updates every linked row for
        # the requesting user only.
        response = self._patch_state(lancerify_id, "completed")
        self.assertEqual(response, {"id": lancerify_id, "user_state": "completed"})
        self.assertEqual(self._self_states(group_ids), {
            canonical_id: "completed",
            lancerify_id: "completed",
            termit_id: "completed",
        })
        self.assertEqual(self._self_states([standalone_id]), {standalone_id: "saved"})
        conn = self._conn()
        try:
            other_state = conn.execute(
                "SELECT state FROM user_opportunity_states WHERE user_id=? AND opportunity_id=?",
                (other_user_id, canonical_id),
            ).fetchone()
            self.assertEqual(other_state["state"], "saved")
        finally:
            conn.close()
        completed = self._search(state="completed")
        self.assertEqual(completed["total"], 1)
        completed_item = completed["items"][0]
        self.assertEqual(completed_item["id"], canonical_id)
        self.assertEqual(completed_item["user_state"], "completed")
        self.assertEqual(completed_item["user_states"], ["completed"])
        self.assertFalse(completed_item["user_state_conflict"])
        self.assertEqual(
            {entry["user_state"] for entry in completed_item["linked_opportunities"]},
            {"completed"},
        )
        self.assertEqual(self._search(state="rejected")["total"], 0)
        self.assertEqual({i["id"] for i in self._search(state="saved")["items"]},
                         {standalone_id})

        # Any canonical/non-canonical entry point updates the whole group.
        self._patch_state(canonical_id, "saved")
        self.assertEqual(self._self_states(group_ids), {
            canonical_id: "saved", lancerify_id: "saved", termit_id: "saved",
        })
        self.assertEqual({i["id"] for i in self._search(state="saved")["items"]},
                         {canonical_id, standalone_id})

        # Selecting `new` clears saved/completed/rejected on every member.
        self._patch_state(termit_id, "new")
        self.assertEqual(self._self_states(group_ids), {
            canonical_id: "new", lancerify_id: "new", termit_id: "new",
        })
        self.assertEqual(self._self_states([standalone_id]), {standalone_id: "saved"})
        new_result = self._search(state="new")
        self.assertEqual(new_result["total"], 1)
        self.assertEqual(new_result["items"][0]["id"], canonical_id)
        self.assertEqual(new_result["items"][0]["user_state"], "new")
        self.assertEqual(new_result["items"][0]["user_states"], ["new"])
        self.assertFalse(new_result["items"][0]["user_state_conflict"])
        self.assertEqual({i["id"] for i in self._search(state="saved")["items"]},
                         {standalone_id})

        # Invalid states remain rejected and change nothing.
        snapshot = self._state_snapshot()
        bad = self.client.patch(
            f"/api/opportunities/{canonical_id}/state",
            json={"user_state": "hidden"},
            headers=self.write_headers,
        )
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(self._state_snapshot(), snapshot)

    def test_patch_state_rolls_back_whole_group_on_member_failure(self):
        title = "پروژه مشترک برای آزمون Rollback وضعیت"
        description = "توضیح مشترک آزمون بازگشت کل تراکنش وضعیت در صورت خطای یک ردیف"
        for source in ("rgb", "lancerify"):
            self._process(source, [self._raw_item(
                source, f"p4-rollback-{source}", title, description,
                f"https://{source}.example.test/project/p4-rollback-{source}",
            )])
        by_source = {row["source"]: row for row in self._rows()}
        canonical_id = by_source["rgb"]["id"]
        duplicate_id = by_source["lancerify"]["id"]
        self.assertLess(canonical_id, duplicate_id)
        self._set_state(canonical_id, "saved")
        self._set_state(duplicate_id, "rejected")
        before = self._state_snapshot()
        self.assertTrue(before)

        conn = self._conn()
        try:
            conn.execute(
                f"""CREATE TRIGGER phase4_fail_state_update
                    BEFORE UPDATE OF state ON user_opportunity_states
                    WHEN NEW.opportunity_id={duplicate_id} AND NEW.state='completed'
                    BEGIN SELECT RAISE(ABORT, 'forced_state_failure'); END"""
            )
            conn.execute(
                f"""CREATE TRIGGER phase4_fail_state_insert
                    BEFORE INSERT ON user_opportunity_states
                    WHEN NEW.opportunity_id={duplicate_id} AND NEW.state='completed'
                    BEGIN SELECT RAISE(ABORT, 'forced_state_failure'); END"""
            )
            conn.commit()
        finally:
            conn.close()

        # The canonical row update is executed first, then the duplicate row
        # fails; the transaction must roll back both.
        with self.assertRaises(Exception):
            self.client.patch(
                f"/api/opportunities/{canonical_id}/state",
                json={"user_state": "completed"},
                headers=self.write_headers,
            )
        self.assertEqual(self._state_snapshot(), before)
        self.assertEqual(self._self_states([canonical_id, duplicate_id]),
                         {canonical_id: "saved", duplicate_id: "rejected"})
        self.assertEqual(self._search(state="completed")["total"], 0)

        # Removing the fault allows the same atomic group update to succeed.
        conn = self._conn()
        try:
            conn.execute("DROP TRIGGER phase4_fail_state_update")
            conn.execute("DROP TRIGGER phase4_fail_state_insert")
            conn.commit()
        finally:
            conn.close()
        self._patch_state(canonical_id, "completed")
        self.assertEqual(self._self_states([canonical_id, duplicate_id]),
                         {canonical_id: "completed", duplicate_id: "completed"})
        conflicted = self._search(state="completed")["items"][0]
        self.assertFalse(conflicted["user_state_conflict"])
        self.assertEqual(conflicted["user_states"], ["completed"])

    def test_rerunning_pipeline_creates_no_new_rows_or_duplicate_links(self):
        title = "پروژه تکرارشونده برای آزمون اجرای مجدد"
        description = "توضیح کامل پروژه برای آزمون بی‌اثر بودن اجرای مجدد خط لوله"
        rgb_item = self._raw_item(
            "rgb", "p4-rerun-rgb", title, description,
            "https://rgb.ir/projects/p4-rerun-rgb/",
        )
        lan_item = self._raw_item(
            "lancerify", "p4-rerun-lan", title, description,
            "https://lancerify.com/project/p4-rerun-lan",
            budget_min=200_000, budget_max=200_000,
            price_raw="۲۰۰٬۰۰۰ تومان",
        )
        self._process("rgb", [rgb_item])
        self._process("lancerify", [lan_item])
        before_opps = [dict(row) for row in self._rows()]
        before_raw = [dict(row) for row in self._rows("raw_opportunities")]
        before_links = [dict(row) for row in self._links()]
        self.assertEqual(len(before_opps), 2)
        self.assertEqual(len(before_raw), 2)
        self.assertEqual(len(before_links), 1)

        rerun_rgb = self._process("rgb", [rgb_item])
        rerun_lan = self._process("lancerify", [lan_item])
        self.assertEqual(rerun_rgb["result"]["items_new"], 0)
        self.assertEqual(rerun_lan["result"]["items_new"], 0)
        self.assertEqual(rerun_lan["result"]["items_duplicate"], 1)
        self.assertEqual([dict(row) for row in self._rows()], before_opps)
        self.assertEqual([dict(row) for row in self._rows("raw_opportunities")], before_raw)
        self.assertEqual([dict(row) for row in self._links()], before_links)

        conn = self._conn()
        try:
            reprocessed = pipeline.reprocess_raw(conn, limit=10)
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(reprocessed["new"], 0)
        self.assertEqual(len(self._rows()), 2)
        self.assertEqual(len(self._links()), 1)
        self.assertEqual(self._search()["total"], 1)


if __name__ == "__main__":
    unittest.main()
