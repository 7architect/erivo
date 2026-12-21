import re
from collections.abc import Iterator
from itertools import pairwise
from typing import ClassVar

from sqlglot import TokenType
from sqlglot.dialects.postgres import Postgres
from sqlglot.errors import TokenError

_MAX_SQL_LENGTH = 8192
_SQL_COMMANDS = frozenset({"select", "insert", "update", "delete", "replace", "merge", "with"})


# SDKs supply mixed SQL dialects and driver placeholders rather than a DB connection.
# PostgreSQL's lexer handles nested comments and dollar strings; also accept MySQL
# identifier quotes. Driver bind markers are normalized only at lexer token boundaries.
class _TelemetryTokenizer(Postgres.Tokenizer):
    IDENTIFIERS: ClassVar[list[str | tuple[str, str]]] = ['"', "`"]
    STRING_ESCAPES: ClassVar[list[str]] = ["'", "\\"]


_BIND = re.compile(r"\$[0-9]+|\?[0-9]*|%s|%\(\w+\)s|:[^\W\d]\w*|@[A-Za-z_]\w*")
_LITERAL_TYPES = frozenset(
    {
        TokenType.NUMBER,
        TokenType.STRING,
        TokenType.BIT_STRING,
        TokenType.HEX_STRING,
        TokenType.BYTE_STRING,
        TokenType.NATIONAL_STRING,
        TokenType.NATIONAL_RAW_STRING,
        TokenType.RAW_STRING,
        TokenType.HEREDOC_STRING,
        TokenType.UNICODE_STRING,
        TokenType.TRUE,
        TokenType.FALSE,
        TokenType.PLACEHOLDER,
    }
)


def _sql_tokens(sql: str) -> Iterator[str]:
    tokens = _TelemetryTokenizer().tokenize(sql)
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if token.token_type in {TokenType.UNKNOWN, TokenType.HINT} or any(
            comment.startswith(("+", "!", "M!")) for comment in token.comments
        ):
            raise ValueError("Unsupported SQL token or executable comment")
        if token.token_type in _LITERAL_TYPES and token.token_type != TokenType.PLACEHOLDER:
            yield "?"
            continue
        if token.token_type == TokenType.IDENTIFIER:
            yield sql[token.start : token.end + 1]
            continue
        # A driver parameter may consist of several adjacent SQLGlot tokens.
        # Never inspect text inside string literals or quoted identifiers.
        if match := _BIND.match(sql, token.start):
            end = match.end()
            while index < len(tokens) and tokens[index].end < end:
                index += 1
            if tokens[index - 1].end == end - 1:
                yield "?"
                continue
            raise ValueError("Unsupported SQL parameter")
        yield " ".join(sql[token.start : token.end + 1].lower().split())


def normalize_sql(sql: str) -> str | None:
    if len(sql) > _MAX_SQL_LENGTH or sql.rstrip().endswith(("...", "…")):
        return None
    try:
        tokens = list(_sql_tokens(sql))
    except (ValueError, TokenError):
        return None
    if tokens and tokens[-1] == ";":
        tokens.pop()
    if len(tokens) < 2 or tokens[0] not in _SQL_COMMANDS or tokens[-1] == "." or ";" in tokens:
        return None
    parts = [tokens[0]]
    for previous, token in pairwise(tokens):
        if previous not in {"(", "."} and token not in {")", ".", ","}:
            parts.append(" ")
        parts.append(token)
    return "".join(parts)
