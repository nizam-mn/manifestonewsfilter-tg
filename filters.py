"""Edition filtering engine for evaluating PDF filenames and message captions against configurable rules."""

from dataclasses import dataclass
import os
import re
from typing import List, Optional, Pattern, Tuple
import unicodedata

from config import EditionRule


@dataclass
class MatchResult:
    """Represents a successful match between a document and an edition rule."""

    edition: EditionRule
    matched_on: str  # "filename" or "caption"
    matched_pattern: str

    @property
    def edition_name(self) -> str:
        return self.edition.name

    @property
    def edition_id(self) -> str:
        return self.edition.id


def is_pdf(filename: Optional[str], mime_type: Optional[str]) -> bool:
    """Verify whether a file is a PDF based on MIME type and/or filename extension."""
    if mime_type:
        cleaned_mime = mime_type.lower().strip()
        if cleaned_mime in {"application/pdf", "application/x-pdf", "binary/octet-stream"}:
            if cleaned_mime != "binary/octet-stream":
                return True
            # For octet-stream, rely on extension check below

    if filename:
        cleaned_name = filename.strip().lower()
        if cleaned_name.endswith(".pdf"):
            return True

    return False


def normalize_text(text: Optional[str], case_sensitive: bool = False) -> str:
    """Normalize unicode characters, trim excess whitespace, and handle case sensitivity."""
    if not text:
        return ""
    # Unicode NFKC normalization
    normalized = unicodedata.normalize("NFKC", text).strip()
    if not case_sensitive:
        normalized = normalized.lower()
    return normalized


def strip_pdf_extension(filename: str) -> str:
    """Strip trailing .pdf extension from filename if present."""
    if filename.lower().endswith(".pdf"):
        return filename[:-4]
    return filename


class FilterEngine:
    """Core filtering engine evaluating PDF documents against configured edition rules."""

    def __init__(self, rules: Optional[List[EditionRule]] = None) -> None:
        self.rules: List[EditionRule] = []
        self._compiled_regexes: dict[Tuple[str, str, bool], Pattern[str]] = {}
        if rules:
            self.load_rules(rules)

    def load_rules(self, rules: List[EditionRule]) -> None:
        """Load and sort rules by priority descending."""
        # Higher priority rules evaluated first
        self.rules = sorted(rules, key=lambda r: r.priority, reverse=True)
        self._compiled_regexes.clear()

        # Precompile regular expressions for regex rules
        for rule in self.rules:
            if rule.match_type == "regex":
                flags = 0 if rule.case_sensitive else re.IGNORECASE
                for pat in rule.patterns:
                    cache_key = (rule.id, pat, rule.case_sensitive)
                    self._compiled_regexes[cache_key] = re.compile(pat, flags)

    def _matches_keywords(
        self,
        text: str,
        include_keywords: List[str],
        exclude_keywords: List[str],
        case_sensitive: bool,
    ) -> bool:
        """Check whether text satisfies all include_keywords and contains no exclude_keywords."""
        norm_text = normalize_text(text, case_sensitive)

        # 1. Exclude keywords check: If any excluded keyword is present, disqualify immediately
        for excl in exclude_keywords:
            norm_excl = normalize_text(excl, case_sensitive)
            if norm_excl and norm_excl in norm_text:
                return False

        # 2. Include keywords check: All specified include keywords must be present
        for incl in include_keywords:
            norm_incl = normalize_text(incl, case_sensitive)
            if norm_incl and norm_incl not in norm_text:
                return False

        return True

    def _matches_patterns(
        self,
        text: str,
        rule: EditionRule,
    ) -> Optional[str]:
        """Test text against rule patterns according to match_type. Returns matched pattern or None."""
        if not text:
            return None

        norm_text = normalize_text(text, rule.case_sensitive)
        text_without_ext = normalize_text(strip_pdf_extension(text), rule.case_sensitive)

        if rule.match_type == "exact":
            for pat in rule.patterns:
                norm_pat = normalize_text(pat, rule.case_sensitive)
                pat_without_ext = normalize_text(strip_pdf_extension(pat), rule.case_sensitive)
                # Compare full filename or filename without .pdf extension
                if norm_text == norm_pat or text_without_ext == pat_without_ext:
                    return pat

        elif rule.match_type == "partial":
            for pat in rule.patterns:
                norm_pat = normalize_text(pat, rule.case_sensitive)
                if norm_pat and norm_pat in norm_text:
                    return pat

        elif rule.match_type == "regex":
            for pat in rule.patterns:
                cache_key = (rule.id, pat, rule.case_sensitive)
                compiled = self._compiled_regexes.get(cache_key)
                if compiled is None:
                    flags = 0 if rule.case_sensitive else re.IGNORECASE
                    compiled = re.compile(pat, flags)
                    self._compiled_regexes[cache_key] = compiled

                # Test regex against full text and text without extension
                if compiled.search(text) or compiled.search(strip_pdf_extension(text)):
                    return pat

        return None

    def match(
        self,
        filename: Optional[str],
        caption: Optional[str] = None,
        source_chat_id: Optional[int] = None,
    ) -> Optional[MatchResult]:
        """
        Evaluate a document against all enabled edition rules.

        Matching priority:
        1. Checks filename first against each rule.
        2. If filename doesn't match and match_caption is enabled, checks caption.
        3. Returns the highest priority matching EditionRule, or None if no match.
        """
        clean_filename = filename.strip() if filename else ""
        clean_caption = caption.strip() if caption else ""

        if not clean_filename and not clean_caption:
            return None

        for rule in self.rules:
            # Skip disabled rules
            if not rule.enabled:
                continue

            # Check source group restriction if configured
            if rule.source_groups and source_chat_id is not None:
                if source_chat_id not in rule.source_groups:
                    continue

            # 1. Match against filename first
            if clean_filename:
                # Check include/exclude keywords on filename
                if self._matches_keywords(
                    clean_filename,
                    rule.include_keywords,
                    rule.exclude_keywords,
                    rule.case_sensitive,
                ):
                    matched_pattern = self._matches_patterns(clean_filename, rule)
                    if matched_pattern is not None:
                        return MatchResult(
                            edition=rule,
                            matched_on="filename",
                            matched_pattern=matched_pattern,
                        )

            # 2. Match against caption if enabled for this rule and filename didn't match
            if rule.match_caption and clean_caption:
                if self._matches_keywords(
                    clean_caption,
                    rule.include_keywords,
                    rule.exclude_keywords,
                    rule.case_sensitive,
                ):
                    matched_pattern = self._matches_patterns(clean_caption, rule)
                    if matched_pattern is not None:
                        return MatchResult(
                            edition=rule,
                            matched_on="caption",
                            matched_pattern=matched_pattern,
                        )

        return None

