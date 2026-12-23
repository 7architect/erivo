from collections.abc import Mapping

class CodeIDToken:
    def __init__(
        self,
        claims: Mapping[str, object],
        header: Mapping[str, object],
        options: dict[str, dict[str, object]] | None = ...,
        params: dict[str, object] | None = ...,
    ) -> None: ...
    def validate(self, now: int | None = ..., leeway: int = ...) -> None: ...
