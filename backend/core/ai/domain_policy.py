"""LLM-generated catalog domain policy.

The matcher needs a cheap domain firewall before the expensive compatibility
gate, but that firewall must be domain-agnostic. This module asks DeepSeek to
read the user's catalog together with the full local CPV taxonomy and produce a
compact CPV/term policy. The policy never decides product-vs-tender
compatibility; it only defines the broad procurement domain worth sending to
the compatibility gate.
"""
from __future__ import annotations

import json
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import orjson
from bson import ObjectId
from loguru import logger
from pydantic import ValidationError

from backend.config import get_settings
from backend.core.ai.llm_client import THINKING_ENABLED, estimate_cost_eur, get_llm_client
from backend.db.mongo import get_db
from backend.db.repositories import catalog_profile_repo
from backend.models.catalog import CatalogProduct
from backend.models.catalog_profile import CatalogProfile, DomainPolicy
from backend.models.base import utcnow


_SYSTEM_PROMPT = """\
You are TenderSense's domain-agnostic CPV policy architect for EU public procurement.

Goal: infer the seller catalog's intended procurement domain and rewrite that
domain into a compact CPV filtering policy. The policy is only a domain firewall
used to reduce candidate tenders before a separate DeepSeek compatibility gate.
It must never decide whether a specific product satisfies a specific tender.

Rules:
1. Use the catalog products as the source of truth for the seller's domain.
2. Use the CPV taxonomy supplied by the user message. It contains every top-level
    CPV division plus catalog-relevant branches selected from the full local CPV file.
    Do not invent CPV codes.
3. Produce domain-specific prefixes. Avoid broad 2-digit divisions when a 3/4/5+
   digit prefix better captures the domain without admitting unrelated tenders.
4. Include broad parent prefixes only when tenders in that domain are commonly
   published at the parent level and the text terms can keep the firewall safe.
5. Put cross-domain/general categories in ambiguous_cpv_prefixes with required
   terms, instead of making them unconditional allowed prefixes.
6. Put obviously unrelated high-volume CPV divisions/classes in blocked_cpv_prefixes.
7. Return only valid JSON. No markdown.
8. Return the JSON object immediately. Do not write analysis, chain-of-thought,
   explanations, or a long audit trail.

JSON schema:
{
  "target_domain": "short human domain name",
  "policy_summary": "short Greek summary of what this policy admits and rejects",
  "allowed_cpv_prefixes": ["CPV prefixes, 2 to 8 digits"],
  "blocked_cpv_prefixes": ["CPV prefixes, 2 to 8 digits"],
  "ambiguous_cpv_prefixes": [
    {"prefix": "CPV prefix", "required_terms": ["terms that must appear"], "excluded_terms": ["terms that reject"], "reason": "short reason"}
  ],
  "positive_domain_terms": ["Greek/English words or phrases that prove the target domain"],
  "negative_domain_terms": ["Greek/English words or phrases that indicate a different procurement domain"],
  "evidence_cpv_codes": ["catalog/product CPV codes or taxonomy codes that support the policy"],
  "confidence": 0.0
}
"""


def _digits(value: str | None) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _clip(value: str, limit: int) -> str:
    value = (value or "").strip()
    if len(value) <= limit:
        return value
    return value[: limit - 16].rstrip() + " ...[truncated]"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


@lru_cache(maxsize=1)
def _load_cpv_taxonomy_from_file() -> tuple[list[dict[str, Any]], str]:
    path = _repo_root() / "data" / "cpv.json"
    raw = path.read_text(encoding="utf-8-sig")
    rows = json.loads(raw)
    normalized: list[dict[str, Any]] = []
    for row in rows:
        code = _digits(str(row.get("code") or ""))[:8]
        if len(code) < 2:
            continue
        normalized.append(
            {
                "code": code,
                "parent_code": _digits(str(row.get("parent_code") or ""))[:8] or None,
                "description_el": str(row.get("description_el") or "").strip(),
                "description_en": str(row.get("description_en") or "").strip(),
            }
        )
    return normalized, str(path)


def _taxonomy_prefix_set(rows: list[dict[str, Any]]) -> set[str]:
    prefixes: set[str] = set()
    for row in rows:
        code = str(row.get("code") or "")
        for length in range(2, min(8, len(code)) + 1):
            prefixes.add(code[:length])
    return prefixes


def _render_cpv_taxonomy(rows: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for row in rows:
        code = str(row.get("code") or "")
        parent = str(row.get("parent_code") or "-")
        english = _clip(str(row.get("description_en") or ""), 96)
        greek = _clip(str(row.get("description_el") or ""), 96)
        lines.append(f"{code}|parent={parent}|en={english}|el={greek}")
    return "\n".join(lines)


def _is_top_level_division(code: str) -> bool:
    return len(code) == 8 and code[2:] == "000000"


def _ancestor_codes(code: str, known_codes: set[str]) -> set[str]:
    ancestors: set[str] = set()
    for length in range(2, min(8, len(code)) + 1):
        candidate = code[:length] + "0" * (8 - length)
        if candidate in known_codes:
            ancestors.add(candidate)
    return ancestors


def _catalog_terms(products: list[CatalogProduct], *, limit: int = 80) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for product in products:
        raw_values = [
            product.name,
            product.category or "",
            product.manufacturer or "",
            *product.effective_synonyms,
            *product.ai_generated_keywords,
        ]
        for raw in raw_values:
            for term in normalize_for_taxonomy(raw).split():
                if len(term) < 5 or term.isdigit() or term in seen:
                    continue
                seen.add(term)
                out.append(term)
                if len(out) >= limit:
                    return out
    return out


def normalize_for_taxonomy(value: str | None) -> str:
    from backend.utils.greek_text import normalize

    return normalize(value or "")


def _select_taxonomy_rows(
    *,
    profile: CatalogProfile,
    products: list[CatalogProduct],
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_code = {str(row.get("code") or ""): row for row in rows}
    known_codes = set(by_code)
    selected_codes: set[str] = {
        code for code in known_codes if _is_top_level_division(code)
    }

    product_codes: set[str] = set()
    product_prefixes: set[str] = set()
    for product in products:
        for raw_code in product.ai_generated_cpv or []:
            code = _digits(raw_code)[:8]
            if len(code) < 2:
                continue
            product_codes.add(code)
            for length in (2, 3, 4, 5):
                if len(code) >= length:
                    product_prefixes.add(code[:length])
    for root in profile.cpv_roots or []:
        if len(root) == 2 and root.isdigit():
            product_prefixes.add(root)

    for code in product_codes:
        selected_codes.update(_ancestor_codes(code, known_codes))
        if code in known_codes:
            selected_codes.add(code)

    for row in rows:
        code = str(row.get("code") or "")
        if any(code.startswith(prefix) for prefix in product_prefixes if len(prefix) >= 3):
            selected_codes.add(code)

    terms = _catalog_terms(products)
    lexical_added = 0
    for row in rows:
        if lexical_added >= 250:
            break
        text = normalize_for_taxonomy(
            f"{row.get('description_el') or ''} {row.get('description_en') or ''}"
        )
        if any(term in text for term in terms):
            code = str(row.get("code") or "")
            selected_codes.add(code)
            selected_codes.update(_ancestor_codes(code, known_codes))
            lexical_added += 1

    selected = [by_code[code] for code in sorted(selected_codes) if code in by_code]
    if len(selected) > 3500:
        top_level = [row for row in selected if _is_top_level_division(str(row.get("code") or ""))]
        product_branch = [
            row for row in selected
            if any(str(row.get("code") or "").startswith(prefix) for prefix in product_prefixes if len(prefix) >= 3)
        ]
        selected = (top_level + product_branch)[:3500]
    return selected


def _product_context(product: CatalogProduct) -> str:
    parts = [
        f"SKU: {product.sku}",
        f"Name: {_clip(product.name, 160)}",
    ]
    if product.category:
        parts.append(f"Category: {_clip(product.category, 120)}")
    if product.manufacturer:
        parts.append(f"Manufacturer: {_clip(product.manufacturer, 80)}")
    if product.description:
        parts.append(f"Description: {_clip(product.description, 260)}")
    if product.technical_specs:
        parts.append(f"Specs: {_clip(product.technical_specs, 260)}")
    if product.effective_synonyms:
        parts.append("Synonyms: " + ", ".join(product.effective_synonyms[:12]))
    if product.ai_generated_keywords:
        parts.append("Keywords: " + ", ".join(product.ai_generated_keywords[:12]))
    if product.ai_generated_cpv:
        parts.append("Catalog CPV: " + ", ".join(product.ai_generated_cpv[:12]))
    return " | ".join(parts)


def _render_catalog(profile: CatalogProfile, products: list[CatalogProduct]) -> str:
    settings = get_settings()
    sample_limit = max(1, int(settings.domain_policy_sample_products))
    sample = products[:sample_limit]
    lines = [
        f"Profile primary_label: {profile.primary_label or '-'}",
        f"Profile domain_labels: {', '.join(profile.domain_labels or []) or '-'}",
        f"Profile cpv_root_counts: {json.dumps(profile.cpv_root_counts or {}, ensure_ascii=False)}",
        f"Product count: {len(products)}",
        "Products:",
    ]
    lines.extend(f"- {_product_context(product)}" for product in sample)
    return "\n".join(lines)


def _parse_json_object(content: str) -> dict[str, Any]:
    content = (content or "").strip()
    if content.startswith("```"):
        content = content.strip("`").strip()
        if content.lower().startswith("json"):
            content = content[4:].strip()
    try:
        parsed = orjson.loads(content)
    except Exception:
        parsed = json.loads(content)
    if not isinstance(parsed, dict):
        raise ValueError("domain policy response is not a JSON object")
    nested = parsed.get("domain_policy") or parsed.get("policy")
    if isinstance(nested, dict):
        return nested
    return parsed


def _filter_prefixes(prefixes: list[str], valid_prefixes: set[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in prefixes:
        prefix = _digits(raw)[:8]
        if len(prefix) < 2 or prefix in seen or prefix not in valid_prefixes:
            continue
        seen.add(prefix)
        out.append(prefix)
    return out


def _sanitize_policy(policy: DomainPolicy, rows: list[dict[str, Any]], source: str, model: str) -> DomainPolicy:
    valid_prefixes = _taxonomy_prefix_set(rows)
    policy.allowed_cpv_prefixes = _filter_prefixes(policy.allowed_cpv_prefixes, valid_prefixes)
    policy.blocked_cpv_prefixes = _filter_prefixes(policy.blocked_cpv_prefixes, valid_prefixes)
    policy.evidence_cpv_codes = _filter_prefixes(policy.evidence_cpv_codes, valid_prefixes)

    ambiguous = []
    for item in policy.ambiguous_cpv_prefixes:
        prefix = _digits(item.prefix)[:8]
        if len(prefix) >= 2 and prefix in valid_prefixes:
            item.prefix = prefix
            ambiguous.append(item)
    policy.ambiguous_cpv_prefixes = ambiguous

    if not policy.allowed_cpv_prefixes and not policy.ambiguous_cpv_prefixes:
        raise ValueError("domain policy has no allowed or ambiguous CPV prefixes")

    policy.model = model
    policy.taxonomy_source = source
    policy.taxonomy_code_count = len(rows)
    policy.generated_at = utcnow()
    return policy


async def _load_active_products(user_id: ObjectId) -> list[CatalogProduct]:
    products: list[CatalogProduct] = []
    cursor = get_db().catalogs.find({"user_id": user_id, "active": True, "deleted_at": None})
    async for doc in cursor:
        try:
            products.append(CatalogProduct(**doc))
        except Exception as exc:  # noqa: BLE001
            logger.warning("domain_policy: skip malformed product {}: {}", doc.get("_id"), exc)
    return products


async def generate_domain_policy(
    *,
    profile: CatalogProfile,
    products: list[CatalogProduct],
) -> DomainPolicy:
    """Generate a domain CPV policy from the current catalog and full CPV taxonomy."""
    if not products:
        raise ValueError("cannot generate domain policy for an empty catalog")

    settings = get_settings()
    rows, source = _load_cpv_taxonomy_from_file()
    if not rows:
        raise RuntimeError("CPV taxonomy is empty; cannot generate domain policy")

    model = settings.llm_model_reasoner
    selected_rows = _select_taxonomy_rows(profile=profile, products=products, rows=rows)
    user_prompt = "\n\n".join(
        [
            "CATALOG PROFILE AND PRODUCTS",
            _render_catalog(profile, products),
            f"CPV TAXONOMY FROM FULL LOCAL FILE: selected {len(selected_rows)} of {len(rows)} rows",
            _render_cpv_taxonomy(selected_rows),
        ]
    )

    started = time.perf_counter()
    response = await get_llm_client().chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.05,
        max_tokens=int(settings.llm_max_tokens),
        extra_body=THINKING_ENABLED,
    )
    content = response.choices[0].message.content or ""
    finish_reason = response.choices[0].finish_reason
    if not content.strip():
        raise ValueError(f"empty domain policy response finish_reason={finish_reason}")
    raw = _parse_json_object(content)
    try:
        policy = DomainPolicy.model_validate(raw)
    except ValidationError as exc:
        raise ValueError(f"invalid domain policy response: {exc}") from exc

    policy = _sanitize_policy(policy, rows, source, model)
    usage = response.usage
    input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0) if usage else 0
    output_tokens = int(getattr(usage, "completion_tokens", 0) or 0) if usage else 0
    logger.info(
        "domain_policy: generated user={} domain={} allowed={} ambiguous={} blocked={} confidence={:.2f} model={} tokens={}/{} cost_eur={:.4f} dt={:.2f}s",
        profile.user_id,
        policy.target_domain,
        len(policy.allowed_cpv_prefixes),
        len(policy.ambiguous_cpv_prefixes),
        len(policy.blocked_cpv_prefixes),
        policy.confidence,
        model,
        input_tokens,
        output_tokens,
        estimate_cost_eur(model, input_tokens, output_tokens),
        time.perf_counter() - started,
    )
    return policy


async def ensure_catalog_domain_policy(
    *,
    user_id: ObjectId,
    profile: CatalogProfile,
    products: list[CatalogProduct] | None = None,
    force: bool = False,
) -> CatalogProfile:
    """Return a profile with a current LLM-generated domain policy when enabled."""
    settings = get_settings()
    if not settings.domain_policy_enabled or not profile.product_count:
        return profile

    existing = profile.domain_policy
    if (
        existing is not None
        and not force
        and existing.generated_at >= profile.computed_at
        and existing.confidence >= float(settings.domain_policy_min_confidence)
    ):
        return profile

    loaded_products = products if products is not None else await _load_active_products(user_id)
    if not loaded_products:
        return profile

    try:
        policy = await generate_domain_policy(profile=profile, products=loaded_products)
    except Exception as exc:  # noqa: BLE001
        logger.exception("domain_policy: generation failed user={}: {}", user_id, exc)
        return profile

    profile.domain_policy = policy
    profile.product_count = len(loaded_products)
    saved = await catalog_profile_repo.upsert_profile(profile)
    return saved