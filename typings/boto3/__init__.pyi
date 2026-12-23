"""Subset of the S3 client used by storage and attachment cleanup."""

from collections.abc import Iterable
from datetime import datetime
from typing import Literal, TypedDict, Unpack

class _Body:
    def read(self) -> bytes: ...
    def close(self) -> None: ...

class _GetObject(TypedDict):
    Body: _Body

class _Object(TypedDict):
    Key: str
    LastModified: datetime

class _Page(TypedDict, total=False):
    Contents: list[_Object]

class _ListRequest(TypedDict):
    Bucket: str
    Prefix: str

class _ObjectRequest(TypedDict):
    Bucket: str
    Key: str

class _PutRequest(_ObjectRequest):
    Body: bytes

class _Paginator:
    def paginate(self, **kwargs: Unpack[_ListRequest]) -> Iterable[_Page]: ...

class _Exceptions:
    NoSuchKey: type[Exception]

class _S3:
    exceptions: _Exceptions
    def get_object(self, **kwargs: Unpack[_ObjectRequest]) -> _GetObject: ...
    def put_object(self, **kwargs: Unpack[_PutRequest]) -> dict[str, object]: ...
    def delete_object(self, **kwargs: Unpack[_ObjectRequest]) -> dict[str, object]: ...
    def get_paginator(self, operation_name: Literal["list_objects_v2"]) -> _Paginator: ...

def client(
    service_name: Literal["s3"],
    *,
    endpoint_url: str | None = ...,
    aws_access_key_id: str | None = ...,
    aws_secret_access_key: str | None = ...,
) -> _S3: ...
