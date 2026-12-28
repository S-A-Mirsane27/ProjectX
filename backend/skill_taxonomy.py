"""Central three-level skill taxonomy for ProjectX.

Level 1: languages / foundational technologies
Level 2: frameworks / tools (optionally with a parent technology)
Level 3: work domains / professional specialties

The taxonomy is additive to the legacy ``search_parser.SKILLS`` vocabulary:
every canonical skill known to the search layer has an explicit taxonomy id,
level, parent technology and work-domain, and additional Persian/English tags
seen on public Iranian marketplaces can be mapped without changing search.
Unknown source tags are never guessed: they are preserved with
``canonical_skill_id = None`` and flagged as unmatched.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Iterable

import search_parser

LEVEL_NAMES = {
    1: "languages_technologies",
    2: "frameworks_tools",
    3: "work_domains",
}

# canonical_name -> (taxonomy_id, level, parent_technology, domain)
# parent_technology is a canonical technology name or None.
_EXISTING_SPECS: dict[str, tuple[str, int, str | None, str]] = {
    # Level 1 — languages / foundational technologies
    "JavaScript": ("lang.javascript", 1, None, "web_development"),
    "TypeScript": ("lang.typescript", 1, "JavaScript", "web_development"),
    "Python": ("lang.python", 1, None, "web_development"),
    "PHP": ("lang.php", 1, None, "web_development"),
    "HTML": ("lang.html", 1, None, "web_development"),
    "CSS": ("lang.css", 1, None, "web_development"),
    "SQL": ("lang.sql", 1, None, "data_analytics"),
    "Java": ("lang.java", 1, None, "web_development"),
    "Swift": ("lang.swift", 1, None, "mobile_app"),
    "Kotlin": ("lang.kotlin", 1, None, "mobile_app"),
    "C#/.NET": ("lang.csharp_dotnet", 1, None, "web_development"),
    "MATLAB": ("lang.matlab", 1, None, "data_analytics"),
    "Linux": ("tech.linux", 1, None, "hosting_cloud"),
    # Level 2 — frameworks / tools
    "React": ("framework.react", 2, "JavaScript", "web_development"),
    "Next.js": ("framework.nextjs", 2, "React", "web_development"),
    "Vue.js": ("framework.vue", 2, "JavaScript", "web_development"),
    "Angular": ("framework.angular", 2, "JavaScript", "web_development"),
    "Node.js": ("framework.nodejs", 2, "JavaScript", "web_development"),
    "Express": ("framework.express", 2, "Node.js", "web_development"),
    "NestJS": ("framework.nestjs", 2, "Node.js", "web_development"),
    "Django": ("framework.django", 2, "Python", "web_development"),
    "FastAPI": ("framework.fastapi", 2, "Python", "web_development"),
    "Flask": ("framework.flask", 2, "Python", "web_development"),
    "Laravel": ("framework.laravel", 2, "PHP", "web_development"),
    "WordPress": ("framework.wordpress", 2, "PHP", "wordpress"),
    "WooCommerce": ("framework.woocommerce", 2, "PHP", "ecommerce"),
    "Elementor": ("framework.elementor", 2, "PHP", "wordpress"),
    "Tailwind CSS": ("framework.tailwind", 2, "CSS", "web_development"),
    "Bootstrap": ("framework.bootstrap", 2, "CSS", "web_development"),
    "SQLite": ("tool.sqlite", 2, "SQL", "web_development"),
    "MySQL": ("tool.mysql", 2, "SQL", "web_development"),
    "PostgreSQL": ("tool.postgresql", 2, "SQL", "web_development"),
    "MongoDB": ("tool.mongodb", 2, None, "data_analytics"),
    "Docker": ("tool.docker", 2, None, "hosting_cloud"),
    "Kubernetes": ("tool.kubernetes", 2, None, "hosting_cloud"),
    "Git": ("tool.git", 2, None, "web_development"),
    "Figma": ("tool.figma", 2, None, "ui_ux"),
    "Photoshop": ("tool.photoshop", 2, None, "graphic_design"),
    "Illustrator": ("tool.illustrator", 2, None, "graphic_design"),
    "CorelDRAW": ("tool.coreldraw", 2, None, "graphic_design"),
    "Flutter": ("framework.flutter", 2, None, "mobile_app"),
    "React Native": ("framework.react_native", 2, "JavaScript", "mobile_app"),
    "Android": ("platform.android", 2, None, "mobile_app"),
    "iOS": ("platform.ios", 2, None, "mobile_app"),
    "Spring": ("framework.spring", 2, "Java", "web_development"),
    "ASP.NET": ("framework.aspnet", 2, "C#/.NET", "web_development"),
    "TensorFlow": ("tool.tensorflow", 2, "Python", "artificial_intelligence"),
    "PyTorch": ("tool.pytorch", 2, "Python", "artificial_intelligence"),
    "Pandas": ("library.pandas", 2, "Python", "data_analytics"),
    "NumPy": ("library.numpy", 2, "Python", "data_analytics"),
    "Unity": ("tool.unity", 2, None, "gaming"),
    "Excel": ("tool.excel", 2, None, "data_analytics"),
    "SPSS": ("tool.spss", 2, None, "data_analytics"),
    "AutoCAD": ("tool.autocad", 2, None, "architecture_interior"),
    "SolidWorks": ("tool.solidworks", 2, None, "industrial_manufacturing"),
    "Blender": ("tool.blender", 2, None, "3d_modeling"),
    "Arduino": ("platform.arduino", 2, None, "industrial_manufacturing"),
    "After Effects": ("tool.after_effects", 2, None, "video_editing"),
    "Premiere": ("tool.premiere", 2, None, "video_editing"),
    "Google Ads": ("tool.google_ads", 2, None, "digital_marketing"),
    "Telegram Bot": ("framework.telegram_bot", 2, None, "messaging_projects"),
    # Level 3 — work domains / professional specialties
    "UI/UX": ("domain.ui_ux", 3, None, "ui_ux"),
    "SEO": ("domain.seo", 3, None, "seo"),
    "Machine Learning": ("domain.machine_learning", 3, None, "artificial_intelligence"),
    "Artificial Intelligence": ("domain.artificial_intelligence", 3, None, "artificial_intelligence"),
    "Data Analysis": ("domain.data_analysis", 3, None, "data_analytics"),
    "Video Editing": ("domain.video_editing", 3, None, "video_editing"),
    "Translation": ("domain.translation", 3, None, "translation"),
    "Content Writing": ("domain.content_writing", 3, None, "content_writing"),
    "Copywriting": ("domain.copywriting", 3, None, "content_writing"),
    "Graphic Design": ("domain.graphic_design", 3, None, "graphic_design"),
    "Logo Design": ("domain.logo_design", 3, None, "graphic_design"),
    "Digital Marketing": ("domain.digital_marketing", 3, None, "digital_marketing"),
}

# Extra taxonomy entries for tags observed on public marketplaces. Aliases are
# matched only as whole phrases (Latin: word boundaries, Persian: letter
# boundaries) so they do not create substring-based false positives.
_EXTRA_SPECS: list[dict[str, Any]] = [
    {
        "taxonomy_id": "domain.programming",
        "canonical_name": "Programming",
        "level": 3,
        "parent_technology": None,
        "domain": "web_development",
        "aliases": ["برنامه نویسی", "برنامه‌نویسی", "programming", "کدنویسی", "کد نویسی"],
    },
    {
        "taxonomy_id": "domain.web_development",
        "canonical_name": "Web Development",
        "level": 3,
        "parent_technology": None,
        "domain": "web_development",
        "aliases": ["توسعه وب", "برنامه نویسی وب", "برنامه‌نویسی وب", "طراحی سایت", "طراحی وب", "web development"],
    },
    {
        "taxonomy_id": "domain.electronics",
        "canonical_name": "Electronics",
        "level": 3,
        "parent_technology": None,
        "domain": "industrial_manufacturing",
        "aliases": ["الکترونیک", "الكترونيك", "electronics", "طراحی مدار", "مدار الکترونیکی"],
    },
    {
        "taxonomy_id": "domain.persian_typing",
        "canonical_name": "Persian Typing",
        "level": 3,
        "parent_technology": None,
        "domain": "translation",
        "aliases": ["تایپ فارسی", "تایپ متون فارسی", "تایپ"],
    },
    {
        "taxonomy_id": "domain.data_entry",
        "canonical_name": "Data Entry",
        "level": 3,
        "parent_technology": None,
        "domain": "data_analytics",
        "aliases": ["ورود اطلاعات", "ورود داده", "data entry", "تایپ داده"],
    },
    {
        "taxonomy_id": "domain.accounting",
        "canonical_name": "Accounting",
        "level": 3,
        "parent_technology": None,
        "domain": "finance_accounting",
        "aliases": ["حسابداری", "accounting", "امور مالی"],
    },
    {
        "taxonomy_id": "domain.financial_reporting",
        "canonical_name": "Financial Reporting",
        "level": 3,
        "parent_technology": None,
        "domain": "finance_accounting",
        "aliases": ["گزارشگری مالی", "financial reporting", "گزارش مالی", "صورت مالی"],
    },
    {
        "taxonomy_id": "domain.architecture",
        "canonical_name": "Architecture",
        "level": 3,
        "parent_technology": None,
        "domain": "architecture_interior",
        "aliases": ["معماری", "architecture", "طراحی معماری", "طراحی پلان معماری", "طراحی پلان"],
    },
    {
        "taxonomy_id": "domain.product_design",
        "canonical_name": "Product Design",
        "level": 3,
        "parent_technology": None,
        "domain": "ui_ux",
        "aliases": ["طراحی محصول", "product design", "دیزاین محصول"],
    },
    {
        "taxonomy_id": "domain.qa",
        "canonical_name": "QA",
        "level": 3,
        "parent_technology": None,
        "domain": "web_development",
        "aliases": ["qa", "تضمین کیفیت", "کنترل کیفیت", "تست نرم افزار", "تست نرم‌افزار"],
    },
    {
        "taxonomy_id": "domain.project_management",
        "canonical_name": "Project Management",
        "level": 3,
        "parent_technology": None,
        "domain": "startup_business",
        "aliases": ["مدیریت پروژه", "project management"],
    },
    {
        "taxonomy_id": "domain.social_media_management",
        "canonical_name": "Social Media Management",
        "level": 3,
        "parent_technology": None,
        "domain": "messaging_projects",
        "aliases": [
            "ادمین اینستاگرام", "مدیریت پیج", "مدیریت اینستاگرام",
            "social media management", "رشد پیج اینستاگرام", "ادمینی",
        ],
    },
    {
        "taxonomy_id": "domain.data_visualization",
        "canonical_name": "Data Visualization",
        "level": 3,
        "parent_technology": None,
        "domain": "data_analytics",
        "aliases": ["data visualization", "مصورسازی داده", "تجسم داده"],
    },
    {
        "taxonomy_id": "domain.performance_optimization",
        "canonical_name": "Performance Optimization",
        "level": 3,
        "parent_technology": None,
        "domain": "web_development",
        "aliases": ["core web vitals", "بهینه سازی سرعت سایت", "بهینه‌سازی سرعت سایت", "performance optimization"],
    },
    {
        "taxonomy_id": "tool.3ds_max",
        "canonical_name": "3ds Max",
        "level": 2,
        "parent_technology": None,
        "domain": "3d_modeling",
        "aliases": ["3ds max", "3d max", "تری دی مکس", "تری‌دی‌مکس"],
    },
]

_EXTRA_ALIASES: dict[str, tuple[str, ...]] = {
    "Content Writing": ("مدیریت محتوا",),
    "Graphic Design": ("طراحی گرافیک",),
    "UI/UX": ("طراحی رابط کاربری",),
    "Video Editing": ("تدوین ویدیو", "ادیت ویدیو"),
}


def _build():
    entries: dict[str, dict[str, Any]] = {}
    by_name: dict[str, dict[str, Any]] = {}
    alias_to_id: dict[str, str] = {}
    alias_display: dict[str, str] = {}

    def add(entry: dict[str, Any]):
        entries[entry["id"]] = entry
        by_name[entry["canonical_name"]] = entry
        for alias in entry["aliases"]:
            norm = search_parser.normalize(alias)
            if norm and norm not in alias_to_id:
                alias_to_id[norm] = entry["id"]
                alias_display[norm] = alias

    for canonical_name, (tid, level, parent, domain) in _EXISTING_SPECS.items():
        if canonical_name not in search_parser.SKILLS:
            raise RuntimeError(f"taxonomy references unknown canonical skill: {canonical_name}")
        data = search_parser.SKILLS[canonical_name]
        aliases = [
            canonical_name,
            data.get("label") or canonical_name,
            *data.get("aliases", []),
            *_EXTRA_ALIASES.get(canonical_name, ()),
        ]
        add({
            "id": tid,
            "canonical_name": canonical_name,
            "label": data.get("label") or canonical_name,
            "level": level,
            "level_name": LEVEL_NAMES[level],
            "parent_technology": parent,
            "domain": domain,
            "aliases": tuple(dict.fromkeys(a for a in aliases if a)),
            "legacy_skill": True,
        })
    for spec in _EXTRA_SPECS:
        add({
            "id": spec["taxonomy_id"],
            "canonical_name": spec["canonical_name"],
            "label": spec["canonical_name"],
            "level": spec["level"],
            "level_name": LEVEL_NAMES[spec["level"]],
            "parent_technology": spec["parent_technology"],
            "domain": spec["domain"],
            # Include the canonical name itself as an alias for extra entries,
            # otherwise names such as "Persian Typing" are not resolvable.
            "aliases": tuple(dict.fromkeys([spec["canonical_name"], *spec["aliases"]])),
            "legacy_skill": False,
        })

    # Aliases handled by the extra matcher: every alias (including the
    # canonical display name) of non-legacy entries, plus the handful of extra
    # Persian aliases attached to legacy entries.
    extra_only_aliases: dict[str, str] = {}
    for entry in entries.values():
        if entry.get("legacy_skill"):
            continue
        for alias in entry["aliases"]:
            extra_only_aliases.setdefault(search_parser.normalize(alias), entry["id"])
    for canonical_name, aliases in _EXTRA_ALIASES.items():
        tid = _EXISTING_SPECS[canonical_name][0]
        for alias in aliases:
            extra_only_aliases.setdefault(search_parser.normalize(alias), tid)

    # Every legacy canonical skill must be represented, otherwise direct tag
    # detection would silently lose vocabulary.
    missing = [name for name in search_parser.SKILLS if name not in by_name]
    if missing:
        raise RuntimeError(f"skills missing from central taxonomy: {missing}")
    return entries, by_name, alias_to_id, alias_display, extra_only_aliases


ENTRIES, BY_CANONICAL_NAME, _ALIAS_TO_ID, _ALIAS_DISPLAY, _EXTRA_ONLY_ALIASES = _build()


def taxonomy_ids() -> list[str]:
    return list(ENTRIES)


def get(taxonomy_id: str) -> dict[str, Any] | None:
    return ENTRIES.get(taxonomy_id)


def lookup(name_or_alias: Any) -> dict[str, Any] | None:
    """Exact taxonomy entry for a source skill name/alias; None if unknown."""
    norm = search_parser.normalize(str(name_or_alias or ""))
    if not norm:
        return None
    tid = _ALIAS_TO_ID.get(norm)
    return ENTRIES.get(tid) if tid else None


def lookup_name(canonical_name: Any) -> dict[str, Any] | None:
    return BY_CANONICAL_NAME.get(str(canonical_name or ""))


def canonical_name(name_or_alias: Any) -> str | None:
    """Canonical taxonomy name for any known skill name/alias; None if unknown."""
    entry = lookup(name_or_alias)
    return entry["canonical_name"] if entry else None


def forms(skill: Any) -> tuple[str, ...]:
    """All normalized surface forms of a skill (canonical + every alias).

    Unknown skills keep their own normalized form so legacy free-form filters
    continue to work without guessing a taxonomy entry.
    """
    entry = lookup(skill)
    values = [entry["canonical_name"], entry.get("label"), *entry.get("aliases", ())] if entry else [skill]
    normalized = {search_parser.normalize(value) for value in values if str(value or "").strip()}
    normalized.discard("")
    return tuple(sorted(normalized, key=lambda item: (-len(item), item)))


def related_skills(skill: Any) -> tuple[str, ...]:
    """Canonical skill plus the controlled one-way family members."""
    canonical = canonical_name(skill)
    if canonical is None:
        key = search_parser.normalize(skill)
        return (key,) if key else ()
    members = tuple(
        member for member in search_parser.SKILL_FAMILIES.get(canonical, ())
        if member in BY_CANONICAL_NAME
    )
    return (canonical, *members)


def find_skill_spans(text: Any, *, _normalized: bool = False) -> list[tuple[int, int, str]]:
    """Find the longest non-overlapping skill mentions (legacy + extra aliases).

    Returned canonical names always come from the central taxonomy. The search
    parser keeps its legacy internals for backward compatibility while calling
    this single matcher for public detection.
    """
    norm = str(text or "") if _normalized else search_parser.normalize(text)
    if not norm:
        return []
    candidates: list[tuple[int, int, str, int]] = []
    for start, end, canonical in search_parser._find_legacy_skills(norm):
        candidates.append((start, end, canonical, 0))
    for start, end, tid, _phrase in _find_extra_aliases(norm):
        entry = ENTRIES.get(tid)
        if entry:
            candidates.append((start, end, entry["canonical_name"], 1))
    # Longest match wins; legacy vocabulary wins ties; deterministic ordering.
    candidates.sort(key=lambda item: (-(item[1] - item[0]), item[3], item[0], item[1]))
    occupied: list[tuple[int, int]] = []
    selected: list[tuple[int, int, str]] = []
    for start, end, canonical, _priority in candidates:
        if any(not (end <= left or start >= right) for left, right in occupied):
            continue
        occupied.append((start, end))
        selected.append((start, end, canonical))
    selected.sort(key=lambda item: item[0])
    return selected


def detect_skills(text: Any) -> list[tuple[int, int, str]]:
    return find_skill_spans(text)


def tag_mentions(raw_tag: Any) -> list[tuple[str, str]]:
    """Canonical skills detected inside an official source tag."""
    return [(entry["canonical_name"], phrase) for entry, phrase in _detect_tag(raw_tag)]


def free_text_mentions(text: Any) -> list[tuple[str, str]]:
    """Positive, non-ambiguous canonical skill mentions in free text."""
    import skill_extraction

    return skill_extraction._free_text_mentions(str(text or ""))


def free_text_skills(text: Any) -> set[str]:
    return {canonical for canonical, _ in free_text_mentions(text)}


def infer_parents(names: Iterable[Any]) -> dict[str, str]:
    """Deterministic parent-technology closure (for example Django -> Python).

    Returns ``{inferred_parent: immediate_source}`` for parents that were not
    already directly evidenced. Only explicit ``parent_technology`` links are
    followed; no domain or category based guessing is performed.
    """
    direct: list[str] = []
    for name in names or []:
        canonical = canonical_name(name)
        if canonical and canonical not in direct:
            direct.append(canonical)
    inferred: dict[str, str] = {}
    seen = set(direct)
    queue = sorted(direct)
    while queue:
        current = queue.pop(0)
        entry = BY_CANONICAL_NAME.get(current)
        parent_name = (entry or {}).get("parent_technology")
        if not parent_name:
            continue
        parent_entry = BY_CANONICAL_NAME.get(parent_name)
        if not parent_entry:
            continue
        parent = parent_entry["canonical_name"]
        if parent in seen:
            continue
        seen.add(parent)
        inferred[parent] = current
        queue.append(parent)
    return inferred


def _phrase_pattern(alias: str):
    import re

    escaped = re.escape(alias).replace(r"\ ", r"\s+")
    if re.search(r"[a-z0-9]", alias):
        return re.compile(r"(?<![a-z0-9])" + escaped + r"(?![a-z0-9])", re.IGNORECASE)
    return re.compile(r"(?<![\u0600-\u06FF])" + escaped + r"(?![\u0600-\u06FF])")


_PATTERN_CACHE: dict[str, Any] = {}


def _find_extra_aliases(text: str) -> list[tuple[int, int, str, str]]:
    """Find aliases that are not part of the legacy search vocabulary.

    Longest aliases are matched first and overlapping shorter matches are
    ignored, so «برنامه نویسی وب» is not also counted as «برنامه نویسی».
    """
    norm = search_parser.normalize(text)
    if not norm:
        return []
    candidates = list(_EXTRA_ONLY_ALIASES.items())
    # Longer aliases first; deterministic tie-breaker.
    candidates.sort(key=lambda item: (-len(item[0]), item[0]))
    found: list[tuple[int, int, str, str]] = []
    occupied: list[tuple[int, int]] = []
    for alias_norm, tid in candidates:
        lowered = norm.casefold()
        if alias_norm not in lowered:
            continue
        pattern = _PATTERN_CACHE.get(alias_norm)
        if pattern is None:
            pattern = _phrase_pattern(alias_norm)
            _PATTERN_CACHE[alias_norm] = pattern
        for match in pattern.finditer(norm):
            span = match.span()
            if any(not (span[1] <= a or span[0] >= b) for a, b in occupied):
                continue
            occupied.append(span)
            found.append((span[0], span[1], tid, match.group(0)))
    found.sort(key=lambda item: item[0])
    return found


def _find_legacy_aliases(text: str) -> list[str]:
    """Canonical names of legacy SKILLS found positively in free text."""
    import skill_extraction

    return [canonical for canonical, _ in skill_extraction._free_text_mentions(str(text or ""))]


def _meta_for(entry: dict[str, Any], *, source: str, evidence: str,
              source_skill_name: str, method: str, explicit: bool,
              confidence_label: str, confidence_score: float,
              detection_method: str, inferred_from: str | None = None) -> dict[str, Any]:
    return {
        # Legacy fields kept for search/scoring compatibility.
        "name": entry["canonical_name"],
        "source": source,
        "confidence": confidence_label,
        "explicit": explicit,
        "method": method,
        "evidence": str(evidence or "")[:80],
        # Explicitly required taxonomy contract fields.
        "canonical_skill_id": entry["id"],
        "canonical_name": entry["canonical_name"],
        "source_skill_name": str(source_skill_name or entry["canonical_name"]),
        "parent_technology": entry["parent_technology"],
        "detection_method": detection_method,
        "confidence_score": confidence_score,
        "taxonomy_level": entry["level"],
        "taxonomy_level_name": entry["level_name"],
        "domain": entry["domain"],
        "is_known": True,
        **({"inferred_from": inferred_from} if inferred_from else {}),
    }


def _unknown_meta(raw_tag: str) -> dict[str, Any]:
    raw = str(raw_tag or "").strip()
    return {
        "name": raw,
        "source": "tag",
        "confidence": "low",
        "explicit": True,
        "method": "unrecognized_source_tag",
        "evidence": raw[:80],
        "canonical_skill_id": None,
        "canonical_name": None,
        "source_skill_name": raw,
        "parent_technology": None,
        "detection_method": "unrecognized_source_tag",
        "confidence_score": 0.3,
        "taxonomy_level": None,
        "taxonomy_level_name": None,
        "domain": None,
        "is_known": False,
    }


def _detect_tag(raw_tag: Any) -> list[tuple[dict[str, Any], str]]:
    """Return [(taxonomy entry, matched phrase)] directly present in one tag."""
    text = str(raw_tag or "").strip()
    if not text:
        return []
    # Exact whole-tag match always wins and is the strongest direct signal.
    exact = lookup(text)
    if exact:
        return [(exact, text)]

    found: dict[str, tuple[dict[str, Any], str]] = {}
    for _start, _end, canonical in find_skill_spans(text):
        entry = BY_CANONICAL_NAME.get(canonical)
        if entry and entry["id"] not in found:
            found[entry["id"]] = (entry, text)
    return list(found.values())


def _detect_free(text: Any) -> list[tuple[dict[str, Any], str]]:
    raw = str(text or "")
    if not raw.strip():
        return []
    found: dict[str, tuple[dict[str, Any], str]] = {}
    # skill_extraction applies positive/negation, ambiguity and context rules;
    # its underlying positive mentions call the shared combined span matcher.
    for canonical, phrase in skill_extraction_mentions(raw):
        entry = BY_CANONICAL_NAME.get(canonical)
        if entry and entry["id"] not in found:
            found[entry["id"]] = (entry, phrase)
    return list(found.values())


def skill_extraction_mentions(text: str) -> list[tuple[str, str]]:
    import skill_extraction

    return skill_extraction._free_text_mentions(text)


def enrich(title: Any, description: Any, tags: Iterable[Any] | None = None) -> list[dict[str, Any]]:
    """Return taxonomy-enriched skills for one opportunity.

    * Direct evidence is read from official source tags, then title, then the
      first 1500 characters of the description.
    * Only deterministic parent technologies of directly evidenced frameworks/
      tools are inferred (for example Laravel -> PHP). No domain or skill is
      inferred from a category alone.
    * Unknown tags are preserved verbatim and never crash the pipeline.
    """
    found: dict[str, dict[str, Any]] = {}

    def add_direct(entry: dict[str, Any], source: str, evidence: str,
                   source_skill_name: str, confidence_label: str,
                   confidence_score: float):
        # Stronger evidence wins (tag > title > description).
        order = {"tag": 0, "title": 1, "description": 2}
        if source == "inferred":
            order["inferred"] = 3
        current = found.get(entry["id"])
        if current and current.get("source") != "inferred" and order[current.get("source", "description")] <= order[source]:
            return
        method = {
            "tag": "source_tag_alias",
            "title": "title_alias",
            "description": "description_alias",
        }[source]
        detection_method = {
            "tag": "direct_source_tag",
            "title": "direct_title_mention",
            "description": "direct_description_mention",
        }[source]
        found[entry["id"]] = _meta_for(
            entry, source=source, evidence=evidence,
            source_skill_name=source_skill_name, method=method,
            explicit=source in ("tag", "title"),
            confidence_label=confidence_label, confidence_score=confidence_score,
            detection_method=detection_method,
        )

    for raw_tag in tags or []:
        tag_text = str(raw_tag or "").strip()
        if not tag_text:
            continue
        hits = _detect_tag(tag_text)
        if not hits:
            # Preserve unknown raw skill tags verbatim (modulo trimming).
            if len(tag_text) <= 120:
                unknown = _unknown_meta(tag_text)
                key = f"unknown:{search_parser.normalize(tag_text)}"
                found.setdefault(key, unknown)
            continue
        for entry, phrase in hits:
            add_direct(entry, "tag", tag_text, tag_text, "high", 0.98)

    title_text = str(title or "")
    for entry, phrase in _detect_free(title_text):
        add_direct(entry, "title", phrase, phrase, "medium", 0.85)

    desc_text = str(description or "")[:1500]
    for entry, phrase in _detect_free(desc_text):
        add_direct(entry, "description", phrase, phrase, "low", 0.65)

    # Deterministic inference closure over parent_technology links only.
    # Process in rounds so Node.js -> JavaScript and Express -> Node.js -> JS
    # all appear, each with a stable chain and decaying confidence.
    changed = True
    while changed:
        changed = False
        current_entries = list(found.values())
        for meta in current_entries:
            if not meta.get("canonical_skill_id"):
                continue
            entry = ENTRIES.get(meta["canonical_skill_id"])
            parent_name = (entry or {}).get("parent_technology")
            if not parent_name:
                continue
            parent_entry = BY_CANONICAL_NAME.get(parent_name)
            if not parent_entry:
                continue
            parent_id = parent_entry["id"]
            existing = found.get(parent_id)
            # Never replace direct evidence, and don't duplicate inference.
            if existing and existing.get("source") != "inferred":
                continue
            if existing and existing.get("source") == "inferred":
                continue
            base_confidence = 0.8 if meta.get("source") != "inferred" else 0.64
            found[parent_id] = _meta_for(
                parent_entry,
                source="inferred",
                evidence=f"inferred from {meta.get('canonical_name') or meta.get('name')}",
                source_skill_name=meta.get("source_skill_name") or meta.get("canonical_name") or meta.get("name"),
                method="framework_implies_parent_technology",
                explicit=False,
                confidence_label="medium" if base_confidence >= 0.7 else "low",
                confidence_score=round(base_confidence, 2),
                detection_method="inferred_parent_technology",
                inferred_from=meta.get("canonical_name") or meta.get("name"),
            )
            changed = True

    source_order = {"tag": 0, "title": 1, "description": 2, "inferred": 3}
    return sorted(
        found.values(),
        key=lambda item: (
            source_order.get(item.get("source"), 9),
            0 if item.get("is_known") else 1,
            item.get("canonical_skill_id") or item.get("name") or "",
        ),
    )


def standard_names(meta: Iterable[dict[str, Any]] | None) -> list[str]:
    """Canonical names (unknown tags verbatim) for the legacy skills list."""
    out: list[str] = []
    seen: set[str] = set()
    for item in meta or []:
        name = item.get("canonical_name") or item.get("name")
        if not name:
            continue
        key = str(name).casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(str(name))
    return out


def stats(meta: Iterable[dict[str, Any]] | None) -> dict[str, int]:
    counts = {"total": 0, "direct": 0, "inferred": 0, "unknown": 0, "levels": 0}
    levels: set[int] = set()
    for item in meta or []:
        counts["total"] += 1
        if item.get("source") == "inferred":
            counts["inferred"] += 1
        elif item.get("is_known"):
            counts["direct"] += 1
        else:
            counts["unknown"] += 1
        if item.get("taxonomy_level") in (1, 2, 3):
            levels.add(item["taxonomy_level"])
    counts["levels"] = len(levels)
    return counts
