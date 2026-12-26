import inspect
from collections.abc import Callable
from functools import wraps
from typing import Any

from fastapi import APIRouter
from fastapi.datastructures import DefaultPlaceholder
from fastapi.responses import JSONResponse
from starlette.responses import Response


def _wrap_endpoint(endpoint: Callable[..., Any], status_code: int) -> Callable[..., Any]:
    def to_response(result: Any) -> Any:
        if result is None or isinstance(result, Response):
            return result
        try:
            return JSONResponse(content=result, status_code=status_code)
        except TypeError:
            # Non-plain values (for example dates or pydantic models) stay on FastAPI's default encoder.
            return result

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
    """Return plain JSON payloads without routing them through FastAPI's jsonable_encoder."""

    def add_api_route(self, path: str, endpoint: Callable[..., Any], **kwargs: Any) -> None:
        response_model = kwargs.get("response_model")
        response_class = kwargs.get("response_class")
        direct_json = (
            (response_model is None or isinstance(response_model, DefaultPlaceholder))
            and (response_class is None or isinstance(response_class, DefaultPlaceholder))
            and inspect.signature(endpoint).return_annotation is inspect.Signature.empty
            and not inspect.isgeneratorfunction(endpoint)
            and not inspect.isasyncgenfunction(endpoint)
        )
        if direct_json:
            endpoint = _wrap_endpoint(endpoint, kwargs.get("status_code") or 200)
        super().add_api_route(path, endpoint, **kwargs)
