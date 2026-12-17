"""Stop obsolete media reads as soon as a scrub abandons its HTTP request."""
import anyio
from starlette.responses import FileResponse
from starlette.types import Receive, Scope, Send


class MediaFileResponse(FileResponse):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await super().__call__(scope, receive, send)
            return
        # FileResponse otherwise reads a range all the way to EOF, even after
        # Uvicorn stops sending to a disconnected browser. Several scrubs can
        # leave gigabytes of obsolete reads competing with the NEW seek.
        async with anyio.create_task_group() as tasks:
            async def disconnected() -> None:
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        tasks.cancel_scope.cancel()
                        return

            tasks.start_soon(disconnected)
            try:
                await super().__call__(scope, receive, send)
            finally:
                tasks.cancel_scope.cancel()
