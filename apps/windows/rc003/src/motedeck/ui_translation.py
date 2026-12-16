"""ButtonPoint's offline catalog for Qt Quick interface text."""
from __future__ import annotations

import json
from pathlib import Path
import re

from PySide6.QtCore import QCoreApplication, QTranslator

_CONFIG_BANNER = (
    " 原文件已保留，当前仅供查看；未读出的内容使用临时显示值。"
    "保存和遥控器服务已暂停，可在设备页导出日志；修复配置后请重新打开。"
)


class UiTranslator(QTranslator):
    def __init__(self, engine, catalog_path: Path) -> None:
        super().__init__(engine)
        self._engine = engine
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        self._messages: dict[str, str] = catalog["messages"]
        # Prefer complete messages over generic prefixes such as "Open {}".
        template_items = sorted(
            catalog.get("templates", {}).items(),
            key=lambda item: len(item[0].replace("{}", "")),
            reverse=True,
        )
        self._template_sources = dict(template_items)
        self._templates = [
            (re.compile(re.escape(source).replace(r"\{\}", r"(.+?)"), re.DOTALL), target)
            for source, target in template_items
        ]

    def isEmpty(self) -> bool:
        return False

    def translate(self, context, sourceText, disambiguation=None, n=-1) -> str:
        if self._engine.uiLanguage().split("-")[0] != "en":
            return sourceText
        return self._english(sourceText)

    def _english(self, sourceText: str) -> str:
        translated = self._messages.get(sourceText)
        if translated is not None:
            return translated
        banner = self._translate_configuration_banner(sourceText)
        if banner is not None:
            return banner
        if sourceText.isascii():
            return sourceText
        for pattern, template in self._templates:
            match = pattern.fullmatch(sourceText)
            if match is not None:
                groups = tuple(self._english(group) for group in match.groups())
                return template.format(*groups)
        return sourceText

    def _translate_configuration_banner(self, sourceText: str) -> str | None:
        if _CONFIG_BANNER not in sourceText:
            return None
        head, _, tail = sourceText.partition(_CONFIG_BANNER)
        details = []
        for item in head.split("；"):
            if not item:
                continue
            if "：" in item:
                filename, message = item.split("：", 1)
                details.append(f"{filename}: {self._english(message)}")
            else:
                details.append(self._english(item))
        suffix_template = self._template_sources.get("{}" + _CONFIG_BANNER)
        if suffix_template is None:
            suffix_template = (
                "{} The original file was kept. Unreadable fields show temporary "
                "values. Saving and the remote service are paused. Export logs, "
                "repair the file, and reopen ButtonPoint."
            )
        result = suffix_template.format("; ".join(details))
        flush = tail.strip()
        if flush:
            result = f"{result} {self._english(flush)}"
        return result


def translate_user_text(source: str) -> str:
    """Translate a Chinese source string through the installed UI catalog.

    Returns the source unchanged when no QApplication is running, the
    interface language is not English, or the catalog has no entry.
    """
    text = str(source or "")
    if not text:
        return text
    app = QCoreApplication.instance()
    if app is None:
        return text
    return app.translate("ButtonPoint", text)


def install_ui_translator(app, engine, qml_directory: Path) -> UiTranslator:
    translator = UiTranslator(engine, qml_directory / "i18n" / "en.json")
    app.installTranslator(translator)
    engine.uiLanguageChanged.connect(engine.retranslate)
    return translator
