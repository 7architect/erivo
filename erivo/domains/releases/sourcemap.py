from typing import Any

from symbolic.sourcemap import SourceMapView


class SourceMap:
    """Adapt Symbolic's zero-based positions to the event's one-based coordinates."""

    def __init__(self, raw: bytes) -> None:
        self._view = SourceMapView.from_json_bytes(raw)
        # Keep the existing conservative cache accounting for decoded mapping tokens.
        self.size = len(raw) + len(self._view) * 112

    def lookup(self, line: int, column: int) -> dict[str, Any] | None:
        if line < 1:
            return None
        token = self._view.lookup(line - 1, max(0, column - 1))
        if token is None or token.dst_line != line - 1 or token.src is None:
            return None
        result: dict[str, Any] = {
            "filename": token.src,
            "lineno": token.src_line + 1,
            "colno": token.src_col + 1,
        }
        if token.name is not None:
            result["function"] = token.name
        source = self._view.get_sourceview(token.src_id) if token.src_id is not None else None
        if source is not None and 0 <= token.src_line < len(source):
            index = token.src_line
            result.update(
                context_line=source[index],
                pre_context=source[max(0, index - 5) : index],
                post_context=source[index + 1 : min(len(source), index + 6)],
            )
        return result
