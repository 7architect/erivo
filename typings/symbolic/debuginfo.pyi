from collections.abc import Iterable, Iterator, Mapping

from symbolic.symcache import SymCache

class Archive:
    @classmethod
    def from_bytes(cls, data: bytes) -> Archive: ...
    def iter_objects(self) -> Iterator[Object]: ...

class Object:
    @property
    def file_format(self) -> str: ...
    def make_symcache(self) -> SymCache: ...

class ObjectRef:
    addr: int
    vmaddr: str | int | None
    debug_id: str | None
    arch: str | None

class ObjectLookup:
    def __init__(self, objects: Iterable[Mapping[str, object]]) -> None: ...
    def iter_debug_ids(self) -> Iterator[str | None]: ...
    def find_object(self, addr: str | int | None) -> ObjectRef | None: ...
