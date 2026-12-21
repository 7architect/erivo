"""Complete Dishka's generic classmethod and staticmethod parameters in provide()."""

from collections.abc import Callable
from typing import TypedDict, Unpack, overload

from dishka.async_container import AsyncContainer as AsyncContainer
from dishka.async_container import make_async_container as make_async_container
from dishka.container import Container as Container
from dishka.container import make_container as make_container
from dishka.dependency_source import CompositeDependencySource
from dishka.entities.component import DEFAULT_COMPONENT as DEFAULT_COMPONENT
from dishka.entities.component import Component as Component
from dishka.entities.depends_marker import FromDishka as FromDishka
from dishka.entities.key import DependencyKey as DependencyKey
from dishka.entities.key import FromComponent as FromComponent
from dishka.entities.marker import BaseMarker
from dishka.entities.marker import Has as Has
from dishka.entities.marker import Marker as Marker
from dishka.entities.provides_marker import AnyOf as AnyOf
from dishka.entities.scope import BaseScope as BaseScope
from dishka.entities.scope import Scope as Scope
from dishka.entities.scope import new_scope as new_scope
from dishka.entities.validation_settings import STRICT_VALIDATION as STRICT_VALIDATION
from dishka.entities.validation_settings import ValidationSettings as ValidationSettings
from dishka.entities.with_parents import WithParents as WithParents
from dishka.provider import Provider as Provider
from dishka.provider import activate as activate
from dishka.provider import alias as alias
from dishka.provider import collect as collect
from dishka.provider import decorate as decorate
from dishka.provider import from_context as from_context
from dishka.provider import provide_all as provide_all

class _Options(TypedDict, total=False):
    scope: BaseScope | None
    provides: object
    cache: bool
    recursive: bool
    override: bool
    when: BaseMarker | None
    allow_static_evaluation: bool

type _Factory = (
    Callable[..., object] | classmethod[object, ..., object] | staticmethod[..., object] | type
)

@overload
def provide(source: _Factory, **kwargs: Unpack[_Options]) -> CompositeDependencySource: ...
@overload
def provide(
    source: None = ..., **kwargs: Unpack[_Options]
) -> Callable[[Callable[..., object]], CompositeDependencySource]: ...
