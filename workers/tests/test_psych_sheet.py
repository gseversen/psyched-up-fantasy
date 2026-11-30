"""Unit tests for psych sheet parsing and team normalization."""

import pytest

from workers.ingest_pdf import derive_team_key, team_display
from workers.parsers.ncaa_psych_sheet import parse_psych_sheet_lines


class TestDeriveTeamKey:
    @pytest.mark.parametrize(
        ("team", "expected"),
        [
            ("Arizona St", "ARIZONAST"),
            ("U.S. Navy", "USNAVY"),
            ("Air Force (M)", "AIRFORCE"),
            ("Texas A&M", "TEXASAM"),
            ("Missouri St. (M)", "MISSOURIST"),
            ("Loyola (MD)", "LOYOLAMD"),
        ],
    )
    def test_normalizes(self, team: str, expected: str):
        assert derive_team_key(team) == expected

    def test_alias_hit(self):
        assert derive_team_key("USC") == derive_team_key("Southern Cali") == "SOUTHERNCALI"

    def test_women_suffix_stripped(self):
        assert derive_team_key("Florida (W)") == "FLORIDA"

    def test_surrounding_whitespace_ignored(self):
        assert derive_team_key("  Arizona St  ") == "ARIZONAST"


class TestTeamDisplay:
    def test_strips_gender_suffix(self):
        assert team_display("Air Force (M)") == "Air Force"

    def test_keeps_non_gender_parenthetical(self):
        assert team_display("Loyola (MD)") == "Loyola (MD)"

    def test_keeps_plain_name(self):
        assert team_display("Texas A&M") == "Texas A&M"

    def test_suffix_only_at_end(self):
        assert team_display("(M) Something") == "(M) Something"


class TestNameCasing:
    HEADER = "Event 4 Men 100 Butterfly"

    def _parse_one(self, row_line: str):
        rows = parse_psych_sheet_lines([self.HEADER, row_line])
        assert len(rows) == 1
        return rows[0]

    def test_all_caps_last_name_title_cased(self):
        row = self._parse_one("2 JAOUADI, Ahmed FR Florida QS 14:25.14")
        assert row.athlete_last_name == "Jaouadi"
        assert row.athlete_first_name == "Ahmed"

    def test_mixed_case_kept_as_printed(self):
        row = self._parse_one("1 McDonald, Zalan SO Georgia QS 44.10")
        assert row.athlete_last_name == "McDonald"

    def test_all_caps_apostrophe_and_hyphen(self):
        row = self._parse_one("3 O'BRIEN-SMITH, JOHN JR Texas QS 44.50")
        assert row.athlete_last_name == "O'Brien-Smith"
        assert row.athlete_first_name == "John"

    def test_row_before_header_ignored(self):
        assert parse_psych_sheet_lines(["2 JAOUADI, Ahmed FR Florida QS 14:25.14"]) == []
