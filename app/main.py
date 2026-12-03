"""Запуск приложения Smart Disk Cleaner."""

from __future__ import annotations

import logging
import os
import platform
import sys
import traceback


def _install_excepthook() -> None:
    """Необработанные исключения пишутся в лог и показываются, а не роняют программу молча."""
    from app.utils.logger import get_logger

    log = get_logger("crash")

    def hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log.error("Необработанное исключение:\n%s", "".join(traceback.format_exception(exc_type, exc, tb)))
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox

            from app.utils.i18n import tr

            if QApplication.instance() is not None:
                QMessageBox.critical(None, tr("error.title"), tr("error.unexpected", error=str(exc)))
        except Exception:  # noqa: BLE001
            pass

    sys.excepthook = hook


def _set_app_user_model_id() -> None:
    """Отдельная иконка в панели задач Windows (а не иконка python.exe)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SmartDiskCleaner.App")
    except (OSError, AttributeError):
        pass


def main() -> int:
    if "--selftest" in sys.argv:
        from app.selftest import run_selftest

        return run_selftest()
    if "--memory-report" in sys.argv:
        from app.memory.report import run_report

        return run_report()

    from app import __app_id__, __app_name__, __version__
    from app.utils.i18n import set_language
    from app.utils.logger import get_logger, setup_logging
    from app.utils.paths import logs_dir
    from app.utils.permissions import is_admin
    from app.utils.settings_store import load_settings

    setup_logging(logs_dir())
    log = get_logger("main")
    log.info(
        "Запуск %s %s | Python %s | %s %s | admin=%s",
        __app_name__, __version__, platform.python_version(), platform.system(), platform.release(), is_admin(),
    )
    _install_excepthook()
    _set_app_user_model_id()

    from PySide6.QtWidgets import QApplication

    from app.utils.paths import data_dir
    from app.utils.single_instance import AFTER_ELEVATION_FLAG, SingleInstance

    app = QApplication(sys.argv)
    # Один экземпляр: до чтения настроек и очистки просроченного карантина.
    instance = SingleInstance(data_dir())
    wait_ms = 15_000 if AFTER_ELEVATION_FLAG in sys.argv else 0
    if not instance.acquire(wait_ms):
        if instance.notify_running():
            log.info("Программа уже запущена — показано существующее окно")
            return 0
        from PySide6.QtWidgets import QMessageBox

        from app.utils.i18n import tr

        set_language(load_settings().language)
        QMessageBox.information(None, __app_name__, tr("app.already_running"))
        return 0

    settings = load_settings()
    set_language(settings.language)
    try:
        from app.core import winapp2
        from app.core.categories import set_extra_categories

        set_extra_categories(winapp2.load_imported().categories)
    except Exception:  # noqa: BLE001 - повреждённый импорт не должен мешать запуску
        log.exception("Не удалось загрузить winapp2.ini")
    from PySide6.QtGui import QIcon

    from app.ui import theme
    from app.ui.main_window import MainWindow
    from app.utils.paths import resource_path

    app.setApplicationName(__app_id__)
    app.setApplicationDisplayName(__app_name__)
    app.setApplicationVersion(__version__)
    icon = resource_path("assets/icon.ico")
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    theme.apply_theme(app, settings.theme)

    window = MainWindow(settings)
    window.show()
    instance.listen(window.bring_to_front)
    window.start_quarantine_purge()
    from app.utils import settings_store

    if settings_store.LOAD_ERROR_BACKUP is not None:
        from PySide6.QtWidgets import QMessageBox

        from app.utils.i18n import tr

        QMessageBox.warning(
            window,
            tr("settings.corrupt_title"),
            tr("settings.corrupt_text", backup=str(settings_store.LOAD_ERROR_BACKUP)),
        )
    code = app.exec()
    log.info("Завершение работы, код %s", code)
    instance.release()
    from app.ui import workers

    if workers.any_running() and not workers.wait_all(3000, process_events=False):
        # Фоновый поток всё ещё занят (системный инструмент, зависший диск).
        # Обычное завершение интерпретатора уничтожило бы работающий QThread —
        # в Qt 6 это аварийное завершение. Выходим сразу: данные уже сохранены.
        log.warning("Выход с незавершёнными фоновыми задачами")
        logging.shutdown()
        os._exit(int(code))
    return int(code)


if __name__ == "__main__":
    raise SystemExit(main())
