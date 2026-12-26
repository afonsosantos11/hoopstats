import inspect
from collections.abc import Callable, Coroutine
from contextvars import ContextVar
from functools import wraps
from typing import Any, get_type_hints

from fastapi import APIRouter, Request
from fastapi.datastructures import DefaultPlaceholder
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.utils import is_body_allowed_for_status_code
from starlette.responses import Response

_DIRECT_JSON: ContextVar[bool] = ContextVar("_DIRECT_JSON", default=False)


def _unwrap_response_class(value: Any) -> Any:
    return value.value if isinstance(value, DefaultPlaceholder) else value


def _dependant_injects_response(dependant: Any) -> bool:
    stack = [dependant] if dependant is not None else []
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        if getattr(current, "response_param_name", None):
            return True
        stack.extend(getattr(current, "dependencies", ()) or ())
    return False


def _direct_json_request(request: Request, route: APIRoute) -> bool:
    fastapi_scope = request.scope.get("fastapi")
    context = fastapi_scope.get("effective_route_context") if isinstance(fastapi_scope, dict) else None
    scope_route = request.scope.get("route")
    if context is not None:
        response_class = _unwrap_response_class(getattr(context, "response_class", None))
        dependant = getattr(context, "dependant", None)
    else:
        response_class = None
        dependant = None
    if response_class is None and scope_route is not None:
        response_class = _unwrap_response_class(getattr(scope_route, "response_class", None))
        dependant = getattr(scope_route, "dependant", dependant)
    if response_class is None:
        response_class = _unwrap_response_class(route.response_class)
    if dependant is None:
        dependant = route.dependant
    return response_class is JSONResponse and not _dependant_injects_response(dependant)


class _JSONRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def direct_json_handler(request: Request) -> Response:
            token = _DIRECT_JSON.set(_direct_json_request(request, self))
            try:
                return await handler(request)
            finally:
                _DIRECT_JSON.reset(token)

        return direct_json_handler


def _has_response_param(endpoint: Callable[..., Any], signature: inspect.Signature) -> bool:
    try:
        hints = get_type_hints(endpoint)
    except Exception:
        hints = {}
    for name, parameter in signature.parameters.items():
        annotation = hints.get(name, parameter.annotation)
        if annotation is inspect.Signature.empty:
            continue
        if isinstance(annotation, type) and issubclass(annotation, Response):
            return True
        if isinstance(annotation, str) and "Response" in annotation:
            return True
    return False


def _wrap_endpoint(endpoint: Callable[..., Any], status_code: int) -> Callable[..., Any]:
    body_allowed = is_body_allowed_for_status_code(status_code)

    def to_response(result: Any) -> Any:
        if not _DIRECT_JSON.get() or isinstance(result, Response):
            return result
        try:
            response = JSONResponse(content=result, status_code=status_code)
        except TypeError:
            # Non-plain values (for example dates or pydantic models) stay on FastAPI's default encoder.
            return result
        if not body_allowed:
            response.body = b""
        return response

    if inspect.iscoroutinefunction(endpoint):

        @wraps(endpoint)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            return to_response(await endpoint(*args, **kwargs))

        return async_wrapper

    @wraps(endpoint)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        return to_response(endpoint(*args, **kwargs))

    return wrapper


class JSONAPIRouter(APIRouter):
    """Return plain JSON payloads without routing them through FastAPI's jsonable_encoder.

    direct JSON serialization keeps dict keys beginning with ``_sa`` that
    jsonable_encoder would strip; no current endpoint returns such keys.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("route_class", _JSONRoute)
        super().__init__(*args, **kwargs)

    def add_api_route(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        signature = inspect.signature(endpoint)
        response_model = kwargs.get("response_model")
        response_class = kwargs.get("response_class")
        direct_json = (
            (response_model is None or isinstance(response_model, DefaultPlaceholder))
            and (response_class is None or isinstance(response_class, DefaultPlaceholder))
            and signature.return_annotation is inspect.Signature.empty
            and not inspect.isgeneratorfunction(endpoint)
            and not inspect.isasyncgenfunction(endpoint)
            and not _has_response_param(endpoint, signature)
        )
        if direct_json:
            status_code = kwargs.get("status_code")
            endpoint = _wrap_endpoint(endpoint, 200 if status_code is None else int(status_code))
        super().add_api_route(path, endpoint, **kwargs)
