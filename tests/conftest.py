"""Общая настройка тестов."""

from app.utils import paths

# Тесты не должны переносить настоящую папку %LOCALAPPDATA%\DiskCleaner пользователя:
# перенос проверяется отдельно на временных папках (TestLegacyDataMigration).
paths._MIGRATED = True
