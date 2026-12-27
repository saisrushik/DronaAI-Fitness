"""Pinecone access over its HTTPS API, using httpx.

The official Pinecone package is not used because it depends on `orjson`, which has
published vulnerabilities with no fixed release.

Only handbook text is stored here. Customer data never goes into the vector database.
"""

import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from app.ai.config import AISettings
from app.ai.params import params

CONTROL_URL = "https://api.pinecone.io"
API_VERSION = "2026-10"
# Creating an index from a dimension and metric uses the request format of this version.
CREATE_API_VERSION = "2026-04"
# The free Starter plan only allows this cloud and region.
CLOUD, REGION = "aws", "us-east-1"
UPSERT_BATCH = 100
FETCH_BATCH = 50
TIMEOUT_SECONDS = 30.0


class PineconeError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(f"Pinecone returned HTTP {status_code}: {message[:300]}")
        self.status_code = status_code


@dataclass(frozen=True)
class Match:
    id: str
    score: float
    metadata: dict


class VectorStore(Protocol):
    def query(self, namespace: str, vector: list[float], top_k: int, where: dict | None) -> list[Match]: ...

    def existing_ids(self, namespace: str) -> set[str]: ...

    def fetch_metadata(self, namespace: str, ids: list[str]) -> dict[str, dict]: ...


class PineconeStore:
    def __init__(
        self, api_key: str, index_name: str, dimension: int, client: httpx.Client | None = None
    ) -> None:
        self._name = index_name
        self._dimension = dimension
        self._host = ""
        self._client = client or httpx.Client(timeout=TIMEOUT_SECONDS)
        self._headers = {"Api-Key": api_key, "X-Pinecone-Api-Version": API_VERSION}

    def _request(self, method: str, url: str, version: str = API_VERSION, **kwargs: Any) -> dict:
        headers = {**self._headers, "X-Pinecone-Api-Version": version}
        response = self._client.request(method, url, headers=headers, **kwargs)
        if response.status_code >= 400:
            raise PineconeError(response.status_code, response.text)
        return response.json() if response.content else {}

    def _data(self, method: str, path: str, **kwargs: Any) -> dict:
        if not self._host:
            self._host = self.describe()["host"]
        return self._request(method, f"https://{self._host}{path}", **kwargs)

    def describe(self) -> dict:
        return self._request("GET", f"{CONTROL_URL}/indexes/{self._name}")

    def index_exists(self) -> bool:
        try:
            self.describe()
        except PineconeError as error:
            if error.status_code == 404:
                return False
            raise
        return True

    def ensure_index(self, wait_seconds: float = 120.0) -> None:
        """Creates the index if it is missing, then waits until it is ready."""
        if not self.index_exists():
            try:
                self._request(
                    "POST",
                    f"{CONTROL_URL}/indexes",
                    version=CREATE_API_VERSION,
                    json={
                        "name": self._name,
                        "dimension": self._dimension,
                        "metric": "cosine",
                        "spec": {"serverless": {"cloud": CLOUD, "region": REGION}},
                    },
                )
            except PineconeError as error:
                raise RuntimeError(
                    f"Could not create the Pinecone index automatically ({error}). Create it in "
                    f"the Pinecone console instead: name `{self._name}`, a dense vector index "
                    f"with your own vectors, {self._dimension} dimensions, metric cosine, "
                    f"serverless on AWS {REGION}. Then run this again."
                ) from error

        deadline = time.monotonic() + wait_seconds
        while True:
            description = self.describe()
            if (description.get("status") or {}).get("ready", False):
                break
            if time.monotonic() > deadline:
                raise TimeoutError(f"Pinecone index {self._name} was not ready in time")
            time.sleep(2)
        actual = description.get("dimension")
        if actual is not None and actual != self._dimension:
            raise ValueError(
                f"Pinecone index {self._name} has {actual} dimensions but the embeddings have "
                f"{self._dimension}. Use a new index name or the matching embeddings.dimensions in params.yaml."
            )
        self._host = description["host"]

    def existing_ids(self, namespace: str) -> set[str]:
        ids: set[str] = set()
        token: str | None = None
        while True:
            params = {"namespace": namespace, "limit": 100}
            if token:
                params["paginationToken"] = token
            page = self._data("GET", "/vectors/list", params=params)
            ids.update(v["id"] for v in page.get("vectors") or [])
            token = (page.get("pagination") or {}).get("next")
            if not token:
                return ids

    def fetch_metadata(self, namespace: str, ids: list[str]) -> dict[str, dict]:
        found: dict[str, dict] = {}
        for start in range(0, len(ids), FETCH_BATCH):
            params = [("namespace", namespace), *(("ids", i) for i in ids[start : start + FETCH_BATCH])]
            response = self._data("GET", "/vectors/fetch", params=params)
            for vector_id, vector in (response.get("vectors") or {}).items():
                found[vector_id] = dict(vector.get("metadata") or {})
        return found

    def upsert(self, namespace: str, vectors: list[dict]) -> None:
        for start in range(0, len(vectors), UPSERT_BATCH):
            batch = vectors[start : start + UPSERT_BATCH]
            self._data("POST", "/vectors/upsert", json={"vectors": batch, "namespace": namespace})

    def update_metadata(self, namespace: str, vector_id: str, metadata: dict) -> None:
        body = {"id": vector_id, "setMetadata": metadata, "namespace": namespace}
        self._data("POST", "/vectors/update", json=body)

    def delete(self, namespace: str, ids: list[str]) -> None:
        for start in range(0, len(ids), UPSERT_BATCH):
            batch = ids[start : start + UPSERT_BATCH]
            self._data("POST", "/vectors/delete", json={"ids": batch, "namespace": namespace})

    def query(self, namespace: str, vector: list[float], top_k: int, where: dict | None) -> list[Match]:
        body: dict[str, Any] = {
            "namespace": namespace,
            "vector": vector,
            "topK": top_k,
            "includeMetadata": True,
        }
        if where:
            body["filter"] = where
        response = self._data("POST", "/query", json=body)
        return [
            Match(id=m["id"], score=float(m.get("score", 0.0)), metadata=dict(m.get("metadata") or {}))
            for m in response.get("matches") or []
        ]


def build_store(settings: AISettings) -> PineconeStore | None:
    """None when no Pinecone key is configured."""
    key = settings.PINECONE_API_KEY.get_secret_value().strip() if settings.PINECONE_API_KEY else ""
    if not key:
        return None
    return PineconeStore(key, settings.PINECONE_INDEX, params.embeddings.dimensions)
