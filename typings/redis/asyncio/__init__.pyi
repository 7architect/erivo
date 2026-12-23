"""Refine redis-py's partially annotated async methods, retaining the client API."""

from collections.abc import Awaitable
from types import CoroutineType
from typing import Self

from redis.asyncio.client import Pipeline as _Pipeline
from redis.asyncio.client import PubSub as _PubSub
from redis.asyncio.client import Redis as _Redis
from redis.asyncio.cluster import RedisCluster as RedisCluster
from redis.asyncio.connection import BlockingConnectionPool as BlockingConnectionPool
from redis.asyncio.connection import Connection as Connection
from redis.asyncio.connection import ConnectionPool as ConnectionPool
from redis.asyncio.connection import SSLConnection as SSLConnection
from redis.asyncio.connection import UnixDomainSocketConnection as UnixDomainSocketConnection
from redis.asyncio.keyspace_notifications import (
    AsyncClusterKeyspaceNotifications as AsyncClusterKeyspaceNotifications,
)
from redis.asyncio.keyspace_notifications import (
    AsyncKeyspaceNotifications as AsyncKeyspaceNotifications,
)
from redis.asyncio.keyspace_notifications import (
    AsyncKeyspaceNotificationsInterface as AsyncKeyspaceNotificationsInterface,
)
from redis.asyncio.sentinel import Sentinel as Sentinel
from redis.asyncio.sentinel import SentinelConnectionPool as SentinelConnectionPool
from redis.asyncio.sentinel import SentinelManagedConnection as SentinelManagedConnection
from redis.asyncio.sentinel import SentinelManagedSSLConnection as SentinelManagedSSLConnection
from redis.asyncio.utils import from_url as from_url
from redis.backoff import default_backoff as default_backoff
from redis.exceptions import AuthenticationError as AuthenticationError
from redis.exceptions import (
    AuthenticationWrongNumberOfArgsError as AuthenticationWrongNumberOfArgsError,
)
from redis.exceptions import BusyLoadingError as BusyLoadingError
from redis.exceptions import ChildDeadlockedError as ChildDeadlockedError
from redis.exceptions import ConnectionError as ConnectionError
from redis.exceptions import DataError as DataError
from redis.exceptions import InvalidResponse as InvalidResponse
from redis.exceptions import OutOfMemoryError as OutOfMemoryError
from redis.exceptions import PubSubError as PubSubError
from redis.exceptions import ReadOnlyError as ReadOnlyError
from redis.exceptions import RedisError as RedisError
from redis.exceptions import ResponseError as ResponseError
from redis.exceptions import TimeoutError as TimeoutError
from redis.exceptions import WatchError as WatchError
from redis.typing import ChannelT, EncodableT
from redis.typing import Subscription as Subscription

class _Subscription(_PubSub):
    def get_message(
        self, ignore_subscribe_messages: bool = ..., timeout: float | None = ...
    ) -> CoroutineType[object, object, dict[str, str | bytes | int | None] | None]: ...

class _Batch(_Pipeline):
    def publish(
        self, channel: ChannelT, message: EncodableT, **kwargs: object
    ) -> Awaitable[int]: ...

class Redis(_Redis):
    @classmethod
    def from_url(
        cls,
        url: str,
        single_connection_client: bool = ...,
        auto_close_connection_pool: bool | None = ...,
        *,
        decode_responses: bool = ...,
        **kwargs: object,
    ) -> Self: ...
    def pipeline(self, transaction: bool = ..., shard_hint: str | None = ...) -> _Batch: ...
    def pubsub(self, **kwargs: object) -> _Subscription: ...
    def ping(self, **kwargs: object) -> Awaitable[bool]: ...
    def publish(
        self, channel: ChannelT, message: EncodableT, **kwargs: object
    ) -> Awaitable[int]: ...

StrictRedis = Redis
