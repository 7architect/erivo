# /// script
# requires-python = ">=3.12"
# dependencies = ["mkdocs==1.6.1", "mkdocs-material==9.7.6"]
# ///
"""Build the English and Russian guides alongside the static landing pages."""

import logging
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urljoin

from mkdocs.commands.build import build
from mkdocs.config import load_config

logging.basicConfig(level=logging.INFO)
site = os.getenv("LANDING_URL", "https://yaroslavlky.github.io/erivo/").rstrip("/") + "/"
output = Path(".guides").resolve()
assets = Path("public/assets")
sections = [
    ("Get started", "Начало работы", ["index", "installation", "platforms", "migration"]),
    ("Investigate", "Разбор ошибок", ["features", "api"]),
    ("Operate", "Эксплуатация", ["production", "configuration", "troubleshooting"]),
    ("Reference", "Справочник", ["comparisons", "benchmarks", "changelog"]),
]


def build_guides(lang: str, prefix: str, source: Path) -> None:
    shutil.copytree(Path("content") / lang, source)
    shutil.copytree(assets / "screens", source / "screens")
    shutil.copy(assets / "img/icon.svg", source)
    shutil.copy(assets / "img/favicon-32.png", source / "favicon.png")
    shutil.copy("guide.css", source)
    target = output / prefix
    config = load_config(
        config_file="mkdocs.yml",
        strict=True,
        docs_dir=str(source),
        site_dir=str(target / "docs"),
        site_url=urljoin(site, prefix + "docs/"),
        nav=[
            {ru if lang == "ru" else en: [f"{slug}.md" for slug in pages]}
            for en, ru, pages in sections
        ]
        + [{"GitHub": "https://github.com/yaroslavlky/erivo"}],
        plugins=[{"search": {"lang": [lang]}}],
        extra={
            "homepage": urljoin(site, prefix),
            "alternate": [
                {"name": "English", "link": urljoin(site, "docs/"), "lang": "en"},
                {"name": "Русский", "link": urljoin(site, "ru/docs/"), "lang": "ru"},
            ],
        },
    )
    config.theme["language"] = lang
    build(config)
    # Keep bookmarks from the former guide renderer working.
    for slug in ("benchmarks", "changelog", "comparisons"):
        directory = target / slug
        directory.mkdir(exist_ok=True)
        href = f"../docs/{slug}/"
        (directory / "index.html").write_text(
            f'<!doctype html><meta charset="utf-8"><title>Erivo</title>'
            f'<script>location.replace("{href}"+location.search+location.hash)</script>'
            f'<a href="{href}">Erivo · {slug}</a>'
        )


with TemporaryDirectory() as work:
    build_guides("en", "", Path(work) / "en")
    build_guides("ru", "ru/", Path(work) / "ru")
