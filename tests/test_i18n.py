"""Полнота переводов основного интерфейса (раздел «Память» — в test_memory_i18n)."""

from __future__ import annotations

import re
import unittest
from unittest import mock

from app.utils import i18n

CYRILLIC = re.compile("[А-Яа-яЁё]")  # русские буквы (украинские і/ї/є/ґ допустимы в uk)


class TestTranslations(unittest.TestCase):
    def test_same_keys_in_all_languages(self):
        ru = set(i18n.RU)
        for name in ("uk", "en"):
            self.assertEqual(set(i18n.LANGS[name]) ^ ru, set(), name)

    def test_same_placeholders(self):
        for key, text in i18n.RU.items():
            want = set(re.findall(r"{(\w+)}", text))
            for name in ("uk", "en"):
                self.assertEqual(set(re.findall(r"{(\w+)}", i18n.LANGS[name][key])), want, f"{name}:{key}")

    def test_no_russian_in_english(self):
        bad = [k for k, v in i18n.EN.items() if CYRILLIC.search(v)]
        self.assertEqual(bad, [])

    def test_fallback_is_english_not_russian(self):
        with mock.patch.dict(i18n.UK, {}, clear=False):
            i18n.UK.pop("btn.cancel", None)
            old = i18n.current_language()
            try:
                i18n.set_language("uk")
                self.assertEqual(i18n.tr("btn.cancel"), i18n.EN["btn.cancel"])
            finally:
                i18n.set_language(old)

    def test_system_language_mapping(self):
        import ctypes

        for langid, expected in ((0x0419, "ru"), (0x0422, "uk"), (0x0409, "en"), (0x0407, "en")):
            fake = mock.Mock()
            fake.kernel32.GetUserDefaultUILanguage.return_value = langid
            with mock.patch.object(ctypes, "windll", fake, create=True):
                self.assertEqual(i18n.system_language(), expected)

    def test_empty_setting_uses_system_language(self):
        from app.utils.settings_store import Settings

        with mock.patch.object(i18n, "system_language", return_value="uk"):
            self.assertEqual(Settings().validate().language, "uk")
        self.assertEqual(Settings(language="ru").validate().language, "ru")


if __name__ == "__main__":
    unittest.main()
