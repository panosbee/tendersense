"""ΜΙΑ πηγή αλήθειας για το domain scope ενός χρήστη.

Συμφιλιώνει τις αναπαραστάσεις του CatalogProfile σε ΜΙΑ μορφή:
- `manual_cpv_roots` (ρητή επιλογή χρήστη) → ΚΕΡΔΙΖΕΙ όλων.
- `domain_policy` (LLM prefixes) → επόμενο.
- `cpv_roots` (ντετερμινιστικός ταξινομητής) → τελευταίο.

ΟΛΟΙ οι καταναλωτές (matching retrieval, radar, feed, future opportunities,
capability, actions) πρέπει να διαβάζουν ΑΠΟ ΕΔΩ — έτσι «ποιος είναι ο
χρήστης» είναι το ίδιο σε κάθε οθόνη.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.models.catalog_profile import CatalogProfile


@dataclass
class DomainScope:
    user_id: Any
    roots: set[str] = field(default_factory=set)       # 2ψήφια roots
    prefixes: set[str] = field(default_factory=set)    # 2-8ψήφια για mongo regex
    is_ict: bool = False
    has_manual: bool = False
    has_policy: bool = False
    has_profile: bool = False


def _usable_policy(profile: CatalogProfile):
    """Policy με ελάχιστη εμπιστοσύνη — ίδιο κριτήριο με το firewall."""
    from backend.config import get_settings

    policy = profile.domain_policy
    if policy is None:
        return None
    if policy.confidence < float(get_settings().domain_policy_min_confidence):
        return None
    if not policy.allowed_cpv_prefixes and not policy.ambiguous_cpv_prefixes:
        return None
    return policy


def build_domain_scope(profile: CatalogProfile | None, user_id: Any) -> DomainScope:
    """Μία κανονική μορφή: manual > policy > detected."""
    from backend.core.ai.domain_detector import is_ict_domain

    scope = DomainScope(user_id=user_id)
    if profile is None:
        return scope
    scope.has_profile = True
    scope.is_ict = is_ict_domain(profile)

    manual = {str(r)[:2] for r in (profile.manual_cpv_roots or []) if len(str(r)) >= 2}
    if manual:
        scope.roots = manual
        scope.prefixes = set(manual)
        scope.has_manual = True
        return scope

    policy = _usable_policy(profile)
    if policy is not None:
        scope.has_policy = True
        roots: set[str] = set()
        prefixes: set[str] = set()
        for p in policy.allowed_cpv_prefixes:
            p = str(p)
            roots.add(p[:2])
            if len(p) >= 3:
                prefixes.add(p)
        for item in policy.ambiguous_cpv_prefixes:
            p = str(item.prefix)
            roots.add(p[:2])
            if len(p) >= 3:
                prefixes.add(p)
        scope.roots = roots
        scope.prefixes = prefixes or roots
        return scope

    scope.roots = {str(r)[:2] for r in (profile.cpv_roots or []) if len(str(r)) >= 2}
    scope.prefixes = set(scope.roots)
    return scope


async def effective_scope(user_id: Any) -> DomainScope:
    """Φορτώνει το profile και επιστρέφει το κανονικό scope."""
    from backend.db.repositories import catalog_profile_repo

    profile = await catalog_profile_repo.get_profile(user_id)
    return build_domain_scope(profile, user_id)
