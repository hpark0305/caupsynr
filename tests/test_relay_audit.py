"""Synthetic workbooks only. No network or production settings."""
import hashlib
import io
import unittest
from unittest.mock import Mock, patch

import openpyxl

import relay_audit as audit


class SourceTests(unittest.TestCase):
    def compare(self, group, book, portal):
        with io.BytesIO() as data:
            book.save(data)
            http = Mock()
            http.get.return_value.content = data.getvalue()
        with patch.dict(audit.APPROVED, {group: hashlib.sha256(b"example").hexdigest()}):
            output = audit.compare(group, ["example"], http, portal)
        self.assertEqual(http.get.call_args.kwargs["params"]["mimeType"],
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        return output

    def test_scope_drift_blocks_export(self):
        http = Mock()
        with self.assertRaises(ValueError):
            audit.compare("mindmate", ["new-file"], http, Mock())
        http.get.assert_not_called()

    def test_wardy_multiplicity(self):
        book = openpyxl.Workbook()
        book.active.title = "데이터"
        book.active.append(["header"])
        for _ in range(2):
            book.active.append(["a", "2026-01-01 00:00:01", "Open", 2])
        portal = Mock()
        portal._sb_get_paged.return_value = [
            dict(user_name="a", event_time="2026-01-01T00:00:01", state="open", game_level="2")]
        self.assertEqual(self.compare("wardy", book, portal), {"wardy": 1})
        portal.sb.assert_not_called()

    def test_mindmate_unique_keys(self):
        book = openpyxl.Workbook()
        for tab in ("일일데이터", "상시데이터"):
            sheet = book.create_sheet(tab)
            sheet.cell(3, 2, "날짜")
            for _ in range(2):
                sheet.append(["1234", "261215", "01:10:10"])
        portal = Mock()
        portal._participant_key.return_value = "synthetic"
        portal._deterministic_id.side_effect = lambda *parts: "-".join(parts)
        portal._sb_get_paged.side_effect = [[{"id": "daily-synthetic-261215"}], []]
        self.assertEqual(self.compare("mindmate", book, portal), {"daily": 0, "music": 1})
        portal.sb.assert_not_called()
