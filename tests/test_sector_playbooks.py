from backend.core.sectors.playbooks import all_playbooks, detect_sector, get_sector


def test_all_playbooks_have_required_fields():
    assert len(all_playbooks()) >= 4
    for p in all_playbooks():
        assert p.slug and p.label
        assert p.cpv_roots
        assert p.onboarding_questions
        assert p.gate_examples


def test_detect_construction_and_energy():
    assert detect_sector(["45200000-9"]).slug == "construction"
    assert detect_sector(["09100000-9"]).slug == "energy"
    assert detect_sector(["33141100-1"]).slug == "medical"
    assert detect_sector(["48200000-0"]).slug == "ict"


def test_get_sector_case_insensitive():
    assert get_sector("CONSTRUCTION").slug == "construction"
    assert get_sector("nope") is None
