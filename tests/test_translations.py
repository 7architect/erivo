import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

LANGUAGES = {"en", "ru", "es", "de", "fr", "zh-CN", "pt-BR"}


def entries(data: dict, prefix: str = "") -> Iterator[tuple[str, str]]:
    for key, value in data.items():
        name = f"{prefix}.{key}"
        if isinstance(value, dict):
            yield from entries(value, name)
        else:
            assert isinstance(value, str) and value.strip(), name
            yield name, value


@pytest.mark.parametrize("app", ["frontend", "landing"])
def test_languages(app: str) -> None:
    folder = Path(app, "src/shared/i18n")
    catalogues = {
        file.stem: dict(entries(json.loads(file.read_text()))) for file in folder.glob("*.json")
    }
    assert catalogues.keys() == LANGUAGES
    english = catalogues["en"]
    for lang, strings in catalogues.items():
        assert english.keys() <= strings.keys(), (lang, english.keys() - strings.keys())
        for key, value in strings.items():
            key = re.sub(r"_(few|many)$", "_other", key) if key not in english else key
            template = r"{{[^{}]+}}"
            assert sorted(re.findall(template, value)) == sorted(
                re.findall(template, english[key])
            ), (lang, key)
