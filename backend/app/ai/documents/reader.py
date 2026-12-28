"""Reads the text of an uploaded document with Sarvam Document AI (Parse).

Document AI works as a job: the file is submitted, the job is polled until it is finished,
and the result is downloaded as a ZIP that holds the text as Markdown.
"""

import asyncio
import io
import logging
import re
import time
import zipfile
from dataclasses import dataclass
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)

API = "https://api.sarvam.ai/doc-ai/v1/job"
MEDIA_TYPES = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg"}
_FINISHED = {"completed", "partially_completed", "failed", "rejected"}
_READ = {"completed", "partially_completed"}
# Seconds one call to Sarvam may take. The whole job has its own, longer limit.
_CALL_TIMEOUT = 30.0
# The text of twenty pages is far smaller than this. A result that unpacks to more is not used.
_MAX_TEXT_BYTES = 5 * 1024 * 1024

_CELL = re.compile(r"</t[dh]>\s*<t[dh][^>]*>", re.IGNORECASE)
_ROW = re.compile(r"</tr>", re.IGNORECASE)
_TAG = re.compile(r"</?(table|thead|tbody|tr|td|th)[^>]*>", re.IGNORECASE)


class DocumentError(Exception):
    """The document could not be used. The message is written for the person who uploaded
    it; the status code is what the API answers with."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class ReadDocument:
    text: str
    pages: int


class DocumentReader(Protocol):
    async def read(self, name: str, content: bytes, file_type: str) -> ReadDocument:
        """The text of the document. Raises DocumentError when it cannot be read."""


def plain_tables(markdown: str) -> str:
    """Document AI writes tables as HTML. One line a row, cells apart with " | ", is shorter
    and reads the same to a model."""
    text = _CELL.sub(" | ", markdown)
    text = _ROW.sub("\n", text)
    return _TAG.sub("", text)


def _unreadable() -> DocumentError:
    return DocumentError(
        "This file could not be read. Upload a clear PDF, PNG or JPG of up to 20 pages.", 422
    )


class SarvamDocumentReader:
    def __init__(
        self,
        api_key: str,
        *,
        language: str,
        timeout_seconds: float,
        poll_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._headers = {"api-subscription-key": api_key}
        self._language = language
        self._timeout = timeout_seconds
        self._poll = poll_seconds
        self._transport = transport  # tests pass a fake one

    async def read(self, name: str, content: bytes, file_type: str) -> ReadDocument:
        deadline = time.monotonic() + self._timeout
        try:
            async with httpx.AsyncClient(
                headers=self._headers, timeout=_CALL_TIMEOUT, transport=self._transport
            ) as client:
                job_id = await self._submit(client, name, content, file_type)
                pages = await self._wait(client, job_id, deadline)
                return ReadDocument(await self._text(client, job_id), pages)
        except httpx.HTTPError as exc:
            # Logged by type only: the message can hold a signed link.
            logger.warning("Document AI could not be reached: %s", type(exc).__name__)
            raise DocumentError(
                "The document reader could not be reached just now. Please try again in a minute.", 503
            ) from exc

    async def _submit(self, client: httpx.AsyncClient, name: str, content: bytes, file_type: str) -> str:
        response = await client.post(
            f"{API}/parse",
            files={"file": (name, content, MEDIA_TYPES[file_type])},
            data={"language": self._language, "output_format": "md"},
        )
        if response.status_code == 413:
            raise DocumentError("This file is too large to be read.", 413)
        if response.status_code == 429:
            raise DocumentError("The document reader is busy. Please try again in a minute.", 503)
        if response.status_code in (400, 415, 422):
            raise _unreadable()
        if response.status_code >= 400:
            logger.warning("Document AI refused the upload with status %s", response.status_code)
            raise DocumentError("The document reader is not available just now.", 503)
        return response.json()["job_id"]

    async def _wait(self, client: httpx.AsyncClient, job_id: str, deadline: float) -> int:
        """Polls until the job is finished. Returns the number of pages read."""
        while True:
            response = await client.get(f"{API}/{job_id}/status")
            response.raise_for_status()
            job = response.json()
            if job.get("status") in _FINISHED:
                break
            if time.monotonic() + self._poll > deadline:
                raise DocumentError(
                    "Reading this document is taking too long. Please try again, or upload fewer pages.", 504
                )
            await asyncio.sleep(self._poll)
        pages = int((job.get("usage") or {}).get("pages_succeeded") or 0)
        if job["status"] not in _READ or not pages:
            logger.warning("Document AI job ended as %s", job["status"])
            raise _unreadable()
        return pages

    async def _text(self, client: httpx.AsyncClient, job_id: str) -> str:
        link = await client.get(f"{API}/{job_id}/download-url")
        link.raise_for_status()
        url = str(link.json().get("url", ""))
        if not url.startswith("https://"):
            raise _unreadable()
        # The link is to Sarvam's file store and is signed, so the API key is not sent with it.
        async with httpx.AsyncClient(timeout=_CALL_TIMEOUT, transport=self._transport) as store:
            archive = await store.get(url)
        archive.raise_for_status()
        try:
            with zipfile.ZipFile(io.BytesIO(archive.content)) as files:
                pages = sorted((info for info in files.infolist() if info.filename.endswith(".md")), key=lambda i: i.filename)
                if sum(info.file_size for info in pages) > _MAX_TEXT_BYTES:
                    raise _unreadable()
                text = "\n\n".join(files.read(info).decode("utf-8", errors="replace") for info in pages)
        except zipfile.BadZipFile as exc:
            raise _unreadable() from exc
        return plain_tables(text).strip()
