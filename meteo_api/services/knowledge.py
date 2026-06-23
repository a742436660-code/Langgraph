from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy.orm import Session

from meteo_api.core.config import Settings, get_settings
from meteo_api.core.env import describe_llm_env_path, load_llm_env
from meteo_api.core.errors import AppError
from meteo_api.models import KnowledgeChunk, KnowledgeDocument
from meteo_api.repositories import KnowledgeRepository


SUPPORTED_EXTENSIONS = {".txt", ".md", ".markdown"}
DEFAULT_CHUNK_SIZE = 800
DEFAULT_CHUNK_OVERLAP = 120


class EmbeddingService(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        ...


class VectorStore(Protocol):
    def add(
        self,
        *,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
    ) -> None:
        ...

    def query(self, *, embedding: list[float], top_k: int) -> list[dict[str, Any]]:
        ...

    def delete(self, ids: list[str]) -> None:
        ...

    def reset(self) -> None:
        ...


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _tokens(text: str) -> set[str]:
    tokens = {token.lower() for token in re.findall(r"[\w\-\.]+", text)}
    for phrase in re.findall(r"[\u4e00-\u9fff]+", text):
        lowered = phrase.lower()
        tokens.add(lowered)
        tokens.update(lowered[index : index + 2] for index in range(max(len(lowered) - 1, 0)))
        tokens.update(lowered[index : index + 3] for index in range(max(len(lowered) - 2, 0)))
    return {token for token in tokens if token}


def _decode_text(data: bytes, encoding: str | None) -> str:
    encodings = [encoding, "utf-8-sig", "utf-8", "gb18030"]
    last_error: UnicodeDecodeError | None = None
    for item in encodings:
        if not item:
            continue
        try:
            return data.decode(item)
        except UnicodeDecodeError as exc:
            last_error = exc
    raise AppError(
        f"Knowledge document encoding could not be detected: {last_error}",
        status_code=400,
        code="knowledge_encoding_error",
    )


def split_text(
    text: str,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n+", normalized) if part.strip()]
    chunks: list[str] = []
    current = ""

    def push(value: str) -> None:
        value = value.strip()
        if value:
            chunks.append(value)

    for paragraph in paragraphs:
        if len(paragraph) > chunk_size:
            if current:
                push(current)
                current = ""
            start = 0
            step = max(chunk_size - overlap, 1)
            while start < len(paragraph):
                push(paragraph[start : start + chunk_size])
                start += step
            continue

        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) <= chunk_size:
            current = candidate
            continue
        push(current)
        tail = current[-overlap:].strip() if overlap and current else ""
        current = f"{tail}\n\n{paragraph}".strip() if tail else paragraph

    push(current)
    return chunks


class DashScopeEmbeddingService:
    def __init__(
        self,
        *,
        model: str | None = None,
        dimension: int | None = None,
        batch_size: int = 10,
    ):
        settings = get_settings()
        self.model = model or settings.embedding_model
        self.dimension = dimension or settings.embedding_dimension
        self.batch_size = batch_size

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        load_llm_env()
        api_key = os.getenv("DASHSCOPE_API_KEY")
        if not api_key:
            raise AppError(
                "DASHSCOPE_API_KEY is not configured for knowledge embeddings. Set it in "
                f"{describe_llm_env_path()}.",
                status_code=503,
                code="embedding_not_configured",
            )
        try:
            import dashscope  # type: ignore
        except ImportError as exc:
            raise AppError(
                "DashScope SDK is not installed. Install dependencies with: pip install -r requirements.txt",
                status_code=503,
                code="embedding_sdk_missing",
            ) from exc

        dashscope.api_key = api_key
        embeddings: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            kwargs: dict[str, Any] = {
                "model": self.model,
                "input": batch,
            }
            if self.dimension:
                kwargs["dimension"] = self.dimension
            try:
                response = dashscope.TextEmbedding.call(**kwargs)
            except TypeError:
                kwargs.pop("dimension", None)
                response = dashscope.TextEmbedding.call(**kwargs)
            embeddings.extend(self._parse_response(response, len(batch)))
        return embeddings

    def _parse_response(self, response: Any, expected: int) -> list[list[float]]:
        status_code = getattr(response, "status_code", None)
        if status_code is None and isinstance(response, dict):
            status_code = response.get("status_code")
        if status_code is not None and int(status_code) >= 400:
            message = getattr(response, "message", None)
            if message is None and isinstance(response, dict):
                message = response.get("message")
            raise AppError(
                f"DashScope embedding request failed: {message or status_code}",
                status_code=502,
                code="embedding_request_failed",
            )

        output = getattr(response, "output", None)
        if output is None and isinstance(response, dict):
            output = response.get("output")
        records = []
        if isinstance(output, dict):
            records = output.get("embeddings") or []
        elif output is not None and hasattr(output, "get"):
            records = output.get("embeddings") or []

        records = list(records)
        records.sort(key=lambda item: item.get("text_index", item.get("index", 0)) if isinstance(item, dict) else 0)
        embeddings = [
            list(item.get("embedding"))
            for item in records
            if isinstance(item, dict) and item.get("embedding") is not None
        ]
        if len(embeddings) != expected:
            raise AppError(
                "DashScope embedding response did not match the input batch.",
                status_code=502,
                code="embedding_response_invalid",
            )
        return embeddings


class ChromaVectorStore:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        try:
            import chromadb  # type: ignore
        except ImportError as exc:
            raise AppError(
                "Chroma is not installed. Install dependencies with: pip install -r requirements.txt",
                status_code=503,
                code="vector_store_not_available",
            ) from exc
        self.settings.chroma_dir.mkdir(parents=True, exist_ok=True)
        self.client = chromadb.PersistentClient(path=str(self.settings.chroma_dir))
        self.collection = self.client.get_or_create_collection(name=self.settings.knowledge_collection)

    def add(
        self,
        *,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
    ) -> None:
        if not ids:
            return
        self.collection.add(
            ids=ids,
            embeddings=embeddings,
            documents=documents,
            metadatas=[_chroma_metadata(item) for item in metadatas],
        )

    def query(self, *, embedding: list[float], top_k: int) -> list[dict[str, Any]]:
        result = self.collection.query(
            query_embeddings=[embedding],
            n_results=top_k,
            include=["documents", "metadatas", "distances"],
        )
        ids = (result.get("ids") or [[]])[0]
        documents = (result.get("documents") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]
        hits: list[dict[str, Any]] = []
        for index, item_id in enumerate(ids):
            distance = float(distances[index]) if index < len(distances) else 0.0
            hits.append(
                {
                    "id": item_id,
                    "content": documents[index] if index < len(documents) else "",
                    "metadata": metadatas[index] if index < len(metadatas) else {},
                    "distance": distance,
                    "score": 1.0 / (1.0 + max(distance, 0.0)),
                }
            )
        return hits

    def delete(self, ids: list[str]) -> None:
        if ids:
            self.collection.delete(ids=ids)

    def reset(self) -> None:
        try:
            self.client.delete_collection(name=self.settings.knowledge_collection)
        except Exception:
            pass
        self.collection = self.client.get_or_create_collection(name=self.settings.knowledge_collection)


class KnowledgeService:
    def __init__(
        self,
        db: Session,
        *,
        embedding_service: EmbeddingService | None = None,
        vector_store: VectorStore | None = None,
    ):
        self.db = db
        self.repo = KnowledgeRepository(db)
        self.embedding_service = embedding_service
        self.vector_store = vector_store

    def ingest_bytes(
        self,
        *,
        data: bytes,
        file_name: str,
        title: str | None = None,
        source: str | None = None,
        tags: list[str] | None = None,
        encoding: str | None = None,
    ) -> dict[str, Any]:
        suffix = Path(file_name).suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            raise AppError(
                "Only txt/md knowledge documents are supported in this version.",
                status_code=400,
                code="unsupported_knowledge_file",
            )
        text = _decode_text(data, encoding)
        return self.ingest_text(
            text=text,
            title=title or Path(file_name).stem or file_name,
            source=source or file_name,
            tags=tags or [],
            metadata={"file_name": file_name, "size_bytes": len(data), "sha256": _sha256_bytes(data)},
        )

    def ingest_text(
        self,
        *,
        text: str,
        title: str,
        source: str | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        content_hash = _sha256_text(text)
        existing = self.repo.find_document_by_hash(content_hash)
        if existing:
            return self._document_response(existing, duplicate=True)

        chunks = split_text(text)
        if not chunks:
            raise AppError("Knowledge document is empty.", status_code=400, code="empty_knowledge_document")

        embeddings = self._embedding().embed_texts(chunks)
        document = self.repo.create_document(
            title=title,
            source=source,
            content_hash=content_hash,
            tags=tags or [],
            doc_metadata=metadata or {},
        )
        chroma_ids: list[str] = []
        metadatas: list[dict[str, Any]] = []
        for index, chunk_text in enumerate(chunks):
            chroma_id = f"knowledge:{document.id}:{index}"
            chroma_ids.append(chroma_id)
            chunk_metadata = {
                "title": title,
                "source": source,
                "tags": tags or [],
                "document_id": document.id,
                "chunk_index": index,
            }
            chunk = self.repo.create_chunk(
                document_id=document.id,
                chunk_index=index,
                chroma_id=chroma_id,
                content=chunk_text,
                content_hash=_sha256_text(chunk_text),
                char_count=len(chunk_text),
                chunk_metadata=chunk_metadata,
            )
            chunk_metadata["chunk_id"] = chunk.id
            metadatas.append(chunk_metadata)
        self.repo.update_chunk_count(document, len(chunks))
        self._vector_store().add(
            ids=chroma_ids,
            embeddings=embeddings,
            documents=chunks,
            metadatas=metadatas,
        )
        self.db.commit()
        return self._document_response(document, duplicate=False)

    def search(self, *, query: str, top_k: int = 5, strict: bool = True) -> dict[str, Any]:
        try:
            embedding = self._embedding().embed_texts([query])[0]
            hits = self._vector_store().query(embedding=embedding, top_k=top_k)
            results = [self._ref_from_hit(hit) for hit in hits]
            return {"query": query, "results": results, "degraded": False}
        except AppError as exc:
            if strict:
                raise
            return {
                "query": query,
                "results": self._lexical_search(query, top_k),
                "degraded": True,
                "error": {"code": exc.code, "message": exc.message},
            }

    def list_documents(self) -> dict[str, Any]:
        documents = self.repo.list_documents()
        return {"documents": [self._document_summary(document) for document in documents]}

    def delete_document(self, document_id: str) -> dict[str, Any]:
        document = self.repo.get_document(document_id)
        if not document:
            raise AppError("Knowledge document not found.", status_code=404, code="knowledge_document_not_found")
        chunks = self.repo.list_chunks_for_document(document_id)
        self._vector_store().delete([chunk.chroma_id for chunk in chunks])
        self.repo.delete_document(document)
        self.db.commit()
        return {"document_id": document_id, "deleted": True, "chunk_count": len(chunks)}

    def reindex(self) -> dict[str, Any]:
        chunks = self.repo.list_chunks()
        self._vector_store().reset()
        if not chunks:
            return {"reindexed": 0}
        texts = [chunk.content for chunk in chunks]
        embeddings = self._embedding().embed_texts(texts)
        self._vector_store().add(
            ids=[chunk.chroma_id for chunk in chunks],
            embeddings=embeddings,
            documents=texts,
            metadatas=[self._metadata_from_chunk(chunk) for chunk in chunks],
        )
        return {"reindexed": len(chunks)}

    def _embedding(self) -> EmbeddingService:
        if self.embedding_service is None:
            self.embedding_service = DashScopeEmbeddingService()
        return self.embedding_service

    def _vector_store(self) -> VectorStore:
        if self.vector_store is None:
            self.vector_store = ChromaVectorStore()
        return self.vector_store

    def _document_response(self, document: KnowledgeDocument, *, duplicate: bool) -> dict[str, Any]:
        chunks = self.repo.list_chunks_for_document(document.id)
        return {
            **self._document_summary(document),
            "duplicate": duplicate,
            "chunks": [
                {
                    "chunk_id": chunk.id,
                    "chroma_id": chunk.chroma_id,
                    "chunk_index": chunk.chunk_index,
                    "char_count": chunk.char_count,
                }
                for chunk in chunks
            ],
        }

    def _document_summary(self, document: KnowledgeDocument) -> dict[str, Any]:
        return {
            "document_id": document.id,
            "title": document.title,
            "source": document.source,
            "tags": document.tags or [],
            "chunk_count": document.chunk_count,
            "created_at": document.created_at.isoformat(),
            "updated_at": document.updated_at.isoformat(),
        }

    def _ref_from_hit(self, hit: dict[str, Any]) -> dict[str, Any]:
        metadata = hit.get("metadata") or {}
        return {
            "chunk_id": metadata.get("chunk_id") or hit.get("id"),
            "document_id": metadata.get("document_id"),
            "title": metadata.get("title"),
            "source": metadata.get("source"),
            "score": hit.get("score"),
            "content": hit.get("content") or "",
        }

    def _metadata_from_chunk(self, chunk: KnowledgeChunk) -> dict[str, Any]:
        document = chunk.document
        return {
            "chunk_id": chunk.id,
            "document_id": document.id,
            "title": document.title,
            "source": document.source,
            "tags": document.tags or [],
            "chunk_index": chunk.chunk_index,
        }

    def _lexical_search(self, query: str, top_k: int) -> list[dict[str, Any]]:
        query_tokens = _tokens(query)
        if not query_tokens:
            return []
        scored: list[tuple[KnowledgeChunk, float]] = []
        for chunk in self.repo.list_chunks():
            chunk_tokens = _tokens(chunk.content)
            document = chunk.document
            chunk_tokens |= _tokens(document.title)
            chunk_tokens |= _tokens(document.source)
            chunk_tokens |= {str(tag).lower() for tag in (document.tags or [])}
            score = float(len(query_tokens & chunk_tokens))
            if score > 0:
                scored.append((chunk, score))
        scored.sort(key=lambda item: (item[1], item[0].created_at), reverse=True)
        return [
            {
                "chunk_id": chunk.id,
                "document_id": chunk.document_id,
                "title": chunk.document.title,
                "source": chunk.document.source,
                "score": score,
                "content": chunk.content,
            }
            for chunk, score in scored[:top_k]
        ]


KnowledgeIngestService = KnowledgeService
KnowledgeSearchService = KnowledgeService


def _chroma_metadata(metadata: dict[str, Any]) -> dict[str, str | int | float | bool]:
    result: dict[str, str | int | float | bool] = {}
    for key, value in metadata.items():
        if value is None:
            continue
        if isinstance(value, (str, int, float, bool)):
            result[key] = value
        elif isinstance(value, list):
            result[key] = ",".join(str(item) for item in value)
        else:
            result[key] = str(value)
    return result
