"""Reading a file that is sent as the body of a request (a medical document, a voice
recording), with its size checked as it arrives."""

from fastapi import HTTPException, Request, status


async def read_body(request: Request, limit_bytes: int, too_large: str) -> bytes:
    """The body of the request. Stops reading as soon as it is over the limit, whatever the
    request said about its own size."""
    received = bytearray()
    async for chunk in request.stream():
        received += chunk
        if len(received) > limit_bytes:
            raise HTTPException(413, too_large)
    if not received:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No file was sent.")
    return bytes(received)
