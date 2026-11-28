"""Unit tests for edition filtering engine, pattern matchers, and PDF detectors."""

import pytest
from config import EditionRule
from filters import FilterEngine, is_pdf, normalize_text


def test_is_pdf_detection():
    """Verify PDF detection via MIME type and file extension."""
    # Valid PDFs
    assert is_pdf("newspaper.pdf", "application/pdf") is True
    assert is_pdf("newspaper.PDF", "application/octet-stream") is True
    assert is_pdf("newspaper.pdf", None) is True
    assert is_pdf("edition_123.pdf", "") is True
    assert is_pdf("newspaper", "application/pdf") is True
    assert is_pdf("newspaper", "application/x-pdf") is True

    # Invalid files (non-PDF)
    assert is_pdf("image.jpg", "image/jpeg") is False
    assert is_pdf("document.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document") is False
    assert is_pdf("archive.zip", "application/zip") is False
    assert is_pdf(None, "image/png") is False
    assert is_pdf(None, None) is False
    assert is_pdf("", "") is False


def test_normalize_text():
    """Verify unicode NFKC normalization and case handling."""
    assert normalize_text("  Daily_News  ", case_sensitive=False) == "daily_news"
    assert normalize_text("  Daily_News  ", case_sensitive=True) == "Daily_News"
    # Unicode NFKC ligature normalization: 'ﬁ' -> 'fi'
    assert normalize_text("ﬁnancial", case_sensitive=False) == "financial"


def test_exact_filename_matching():
    """Test exact match type with and without .pdf extension."""
    rule = EditionRule(
        id="exact_test",
        name="Exact Edition",
        enabled=True,
        match_type="exact",
        patterns=["Morning_Post_2026.pdf", "Evening_Post_2026"],
        case_sensitive=False,
    )
    engine = FilterEngine([rule])

    # Matches exact name with extension
    res1 = engine.match(filename="Morning_Post_2026.pdf")
    assert res1 is not None
    assert res1.edition.id == "exact_test"

    # Matches exact name without extension in pattern
    res2 = engine.match(filename="Evening_Post_2026.pdf")
    assert res2 is not None
    assert res2.edition.id == "exact_test"

    # Should NOT match partial variant
    res3 = engine.match(filename="Sub_Morning_Post_2026.pdf")
    assert res3 is None


def test_case_insensitive_and_sensitive_matching():
    """Test case sensitivity options."""
    # Case-insensitive rule
    rule_ci = EditionRule(
        id="ci_test",
        name="CI Edition",
        enabled=True,
        match_type="partial",
        patterns=["TIMES_MUMBAI"],
        case_sensitive=False,
    )
    engine_ci = FilterEngine([rule_ci])
    assert engine_ci.match(filename="times_mumbai_city.pdf") is not None
    assert engine_ci.match(filename="Times_Mumbai_City.pdf") is not None

    # Case-sensitive rule
    rule_cs = EditionRule(
        id="cs_test",
        name="CS Edition",
        enabled=True,
        match_type="partial",
        patterns=["TIMES_MUMBAI"],
        case_sensitive=True,
    )
    engine_cs = FilterEngine([rule_cs])
    assert engine_cs.match(filename="TIMES_MUMBAI_18.pdf") is not None
    assert engine_cs.match(filename="times_mumbai_18.pdf") is None


def test_partial_matching():
    """Test substring / partial filename matching."""
    rule = EditionRule(
        id="partial_test",
        name="Partial Edition",
        enabled=True,
        match_type="partial",
        patterns=["HERALD_DELHI"],
        case_sensitive=False,
    )
    engine = FilterEngine([rule])

    assert engine.match(filename="DAILY_HERALD_DELHI_20261118.pdf") is not None
    assert engine.match(filename="2026_11_18_HERALD_DELHI_LATE.pdf") is not None
    assert engine.match(filename="HERALD_MUMBAI_2026.pdf") is None


def test_regex_matching():
    """Test regular expression pattern matching."""
    rule = EditionRule(
        id="regex_test",
        name="Regex Edition",
        enabled=True,
        match_type="regex",
        patterns=[r"^CHRONICLE_(MORN|EVE)_\d{8}\.pdf$"],
        case_sensitive=False,
    )
    engine = FilterEngine([rule])

    assert engine.match(filename="CHRONICLE_MORN_20261118.pdf") is not None
    assert engine.match(filename="chronicle_eve_20261118.pdf") is not None
    # Invalid date digits count
    assert engine.match(filename="CHRONICLE_MORN_2026.pdf") is None
    # Invalid edition code
    assert engine.match(filename="CHRONICLE_NOON_20261118.pdf") is None


def test_excluded_keywords():
    """Verify that presence of any excluded keyword disqualifies a match."""
    rule = EditionRule(
        id="excl_test",
        name="Standard Edition",
        enabled=True,
        match_type="partial",
        patterns=["NATIONAL_DAILY"],
        exclude_keywords=["Supplement", "Special", "Sunday_Mag"],
    )
    engine = FilterEngine([rule])

    # Matches normal file
    assert engine.match(filename="NATIONAL_DAILY_MAIN.pdf") is not None

    # Disqualified due to excluded keyword
    assert engine.match(filename="NATIONAL_DAILY_Supplement.pdf") is None
    assert engine.match(filename="NATIONAL_DAILY_Special_Edition.pdf") is None
    assert engine.match(filename="NATIONAL_DAILY_sunday_mag.pdf") is None


def test_included_keywords():
    """Verify that all included keywords must be present."""
    rule = EditionRule(
        id="incl_test",
        name="Final Edition Only",
        enabled=True,
        match_type="partial",
        patterns=["GLOBE"],
        include_keywords=["Final", "City"],
    )
    engine = FilterEngine([rule])

    # Has both "Final" and "City"
    assert engine.match(filename="GLOBE_City_Final_2026.pdf") is not None

    # Missing "Final"
    assert engine.match(filename="GLOBE_City_Early_2026.pdf") is None

    # Missing "City"
    assert engine.match(filename="GLOBE_Regional_Final_2026.pdf") is None


def test_avoid_accidental_similar_edition_matches():
    """Verify that similarly named editions do not collide when correctly configured."""
    rule_delhi = EditionRule(
        id="delhi_ed",
        name="Tribune Delhi",
        enabled=True,
        match_type="regex",
        patterns=[r"(?:^|_)TRIBUNE_DELHI(?:_|$)"],
        priority=10,
    )
    rule_delhi_rural = EditionRule(
        id="delhi_rural_ed",
        name="Tribune Delhi Rural",
        enabled=True,
        match_type="regex",
        patterns=[r"(?:^|_)TRIBUNE_DELHI_RURAL(?:_|$)"],
        priority=20,  # Higher priority to evaluate more specific first
    )
    engine = FilterEngine([rule_delhi, rule_delhi_rural])

    # Rural edition must match the rural rule
    res_rural = engine.match(filename="TRIBUNE_DELHI_RURAL_2026.pdf")
    assert res_rural is not None
    assert res_rural.edition.id == "delhi_rural_ed"

    # Main Delhi edition must match main Delhi rule
    res_delhi = engine.match(filename="TRIBUNE_DELHI_2026.pdf")
    assert res_delhi is not None
    assert res_delhi.edition.id == "delhi_ed"


def test_missing_filename_fallback_to_caption():
    """Verify matching works on Telegram caption when filename is generic or missing."""
    rule = EditionRule(
        id="caption_rule",
        name="Caption Edition",
        enabled=True,
        match_type="partial",
        patterns=["Morning Edition Delhi"],
        match_caption=True,
    )
    engine = FilterEngine([rule])

    # Missing or generic filename, matched on caption
    res = engine.match(filename="doc123.pdf", caption="Here is the Morning Edition Delhi for today")
    assert res is not None
    assert res.matched_on == "caption"
    assert res.edition.id == "caption_rule"

    # Neither matches
    assert engine.match(filename="doc123.pdf", caption="Here is something else") is None


def test_missing_caption_uses_filename():
    """Verify matching functions properly when caption is None or empty."""
    rule = EditionRule(
        id="fname_rule",
        name="Filename Edition",
        enabled=True,
        match_type="partial",
        patterns=["THE_TELEGRAPH"],
        match_caption=True,
    )
    engine = FilterEngine([rule])

    res = engine.match(filename="THE_TELEGRAPH_KOLKATA.pdf", caption=None)
    assert res is not None
    assert res.matched_on == "filename"


def test_source_group_specific_rules():
    """Verify rules constrained to specific source groups are only triggered there."""
    rule_g1 = EditionRule(
        id="g1_only",
        name="Group 1 Only Edition",
        enabled=True,
        match_type="partial",
        patterns=["FINANCIAL_EXPRESS"],
        source_groups=[-1001111111111],
    )
    engine = FilterEngine([rule_g1])

    # Match in specified group
    assert engine.match(filename="FINANCIAL_EXPRESS.pdf", source_chat_id=-1001111111111) is not None

    # Ignored in different source group
    assert engine.match(filename="FINANCIAL_EXPRESS.pdf", source_chat_id=-1002222222222) is None


def test_disabled_rules_are_ignored():
    """Verify that disabled rules never produce a match."""
    rule = EditionRule(
        id="disabled_rule",
        name="Archived Edition",
        enabled=False,
        match_type="partial",
        patterns=["ARCHIVED_DAILY"],
    )
    engine = FilterEngine([rule])
    assert engine.match(filename="ARCHIVED_DAILY.pdf") is None
