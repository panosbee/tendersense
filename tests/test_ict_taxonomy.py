"""Tests — ICT taxonomy (ντετερμινιστική ταξινόμηση κλάδων)."""
from backend.core.ai.ict_taxonomy import classify_ict_sectors


def test_cybersecurity_siem_soc():
    out = classify_ict_sectors("Προμήθεια SIEM και υπηρεσίες SOC 24/7 με NIS2 συμμόρφωση")
    assert "cybersecurity" in out
    assert out[0] == "cybersecurity"


def test_cloud_azure():
    out = classify_ict_sectors("Μετάβαση σε Azure cloud με Kubernetes")
    assert "cloud" in out
    assert "cybersecurity" not in out


def test_ai_not_inside_aitisi():
    # Το «ΑΙ» ΔΕΝ πρέπει να πιάνει «αίτηση»
    out = classify_ict_sectors("αίτηση συμμετοχής σε διαγωνισμό προμηθειών")
    assert "ai" not in out


def test_cpv_hints():
    out = classify_ict_sectors("Γενική προμήθεια", cpv_codes=["35110000"])
    assert "cybersecurity" in out


def test_cameras():
    out = classify_ict_sectors("Προμήθεια καμερών CCTV για βιντεοεπιτήρηση")
    assert "cameras_monitoring" in out


def test_health_ict_pacs():
    out = classify_ict_sectors("Διασύνδεση PACS νοσοκομείου με ηλεκτρονικό φάκελο υγείας")
    assert "health_ict" in out
