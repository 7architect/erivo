import orjson
from dishka.integrations.fastapi import DishkaRoute, FromDishka
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ValidationError

from erivo.api.errors import DomainError
from erivo.domains.autofix.gateway import Gateway
from erivo.domains.autofix.gateway_schemas import Completion, Result

router = APIRouter(prefix="/internal/autofix", route_class=DishkaRoute, include_in_schema=False)
MAX_REQUEST = 2 * 1024 * 1024


async def _body[T: BaseModel](request: Request, model: type[T]) -> T:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_REQUEST:
            raise DomainError(413, "autofix_too_large", "Request too large")
        data.extend(chunk)
    try:
        return model.model_validate_json(data)
    except ValidationError:
        raise DomainError(422, "invalid_autofix_request", "Invalid request") from None


def _response(body: bytes) -> Response:
    return Response(body, media_type="application/json", headers={"Cache-Control": "no-store"})


@router.get("/{run_id}/{execution_id}/input")
async def autofix_input(
    request: Request, run_id: int, execution_id: str, gateway: FromDishka[Gateway]
) -> Response:
    auth = request.headers.get("authorization", "")
    session = await gateway.authorize(auth, run_id, execution_id)
    return _response(gateway.input(session))


@router.post("/{run_id}/{execution_id}/result")
async def autofix_result(
    request: Request, run_id: int, execution_id: str, gateway: FromDishka[Gateway]
) -> Response:
    auth = request.headers.get("authorization", "")
    session = await gateway.authorize(auth, run_id, execution_id)
    await gateway.submit(session, auth, await _body(request, Result))
    return Response(status_code=204)


@router.post("/{run_id}/{execution_id}/v1/chat/completions")
async def autofix_completion(
    request: Request, run_id: int, execution_id: str, gateway: FromDishka[Gateway]
) -> Response:
    auth = request.headers.get("authorization", "")
    session = await gateway.authorize(auth, run_id, execution_id)
    completion = await _body(request, Completion)
    return _response(orjson.dumps(await gateway.complete(session, completion)))
