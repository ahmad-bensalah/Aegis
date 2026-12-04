"""Azure AI Search vector store.

Uses one index for all tenants, with ``tenant_id`` and ``document_id`` as filterable fields.
Every query carries an OData filter built by the server:
``tenant_id eq '<tenant>' and search.in(document_id, '<ids>', ',')``.

Azure AI Search runs keyword (BM25) and vector search in one request and fuses them with
RRF, and can rerank with its semantic ranker. So with this store Aegis skips its own BM25 and
fusion (``supports_native_hybrid = True``).

Score normalisation: with the semantic ranker, ``@search.reranker_score`` is in [0, 4] and is
divided by 4. Without it, the hybrid RRF ``@search.score`` is small and only meaningful
relative to other results in the same response, so it is divided by the best score in the
response. Thresholds therefore mean slightly different things per store; see docs/RAG_PIPELINE.md.

Requires the ``azure`` extra. Not exercised in CI (no Azure subscription in this project);
validate with docs/AZURE_DEPLOYMENT.md before relying on it.
"""

from __future__ import annotations

from typing import Any

from app.core.config import AzureSearchSettings
from app.core.exceptions import ConfigurationError, ProviderError
from app.rag.models import ChunkRecord
from app.rag.retrieval.vector_store import VectorHit

VECTOR_PROFILE = "aegis-hnsw-profile"
VECTOR_ALGORITHM = "aegis-hnsw"


def _odata_str(value: str) -> str:
    return value.replace("'", "''")


def _key(chunk_id: str) -> str:
    # Document keys allow letters, digits, '_', '-' and '='.
    return chunk_id.replace(":", "_")


class AzureSearchVectorStore:
    name = "azure_search"
    supports_native_hybrid = True

    def __init__(self, settings: AzureSearchSettings, dimensions: int):
        if not settings.endpoint:
            raise ConfigurationError("Azure AI Search selected but AEGIS_AZURE_SEARCH__ENDPOINT is not set")
        try:
            from azure.core.credentials import AzureKeyCredential
            from azure.search.documents import SearchClient
            from azure.search.documents.indexes import SearchIndexClient
        except ImportError as exc:  # pragma: no cover - optional extra
            raise ConfigurationError(
                "Azure AI Search needs the 'azure' extra: pip install '.[azure]'"
            ) from exc

        credential: Any
        if settings.use_entra_id:
            from azure.identity import DefaultAzureCredential

            credential = DefaultAzureCredential()
        elif settings.api_key is not None:
            credential = AzureKeyCredential(settings.api_key.get_secret_value())
        else:
            raise ConfigurationError("Azure AI Search needs AEGIS_AZURE_SEARCH__API_KEY or USE_ENTRA_ID=true")

        self.settings = settings
        self.dimensions = dimensions
        self._index_client = SearchIndexClient(settings.endpoint, credential)
        self._client = SearchClient(settings.endpoint, settings.index_name, credential)

    def ensure_index(self) -> None:
        from azure.core.exceptions import ResourceNotFoundError
        from azure.search.documents.indexes.models import (
            HnswAlgorithmConfiguration,
            SearchableField,
            SearchField,
            SearchFieldDataType,
            SearchIndex,
            SemanticConfiguration,
            SemanticField,
            SemanticPrioritizedFields,
            SemanticSearch,
            SimpleField,
            VectorSearch,
            VectorSearchProfile,
        )

        try:
            self._index_client.get_index(self.settings.index_name)
            return
        except ResourceNotFoundError:
            pass
        fields = [
            SimpleField(name="id", type=SearchFieldDataType.String, key=True),
            SimpleField(name="chunk_id", type=SearchFieldDataType.String, filterable=True),
            SimpleField(name="tenant_id", type=SearchFieldDataType.String, filterable=True),
            SimpleField(name="document_id", type=SearchFieldDataType.String, filterable=True),
            SearchableField(name="document_name", type=SearchFieldDataType.String),
            SearchableField(name="content", type=SearchFieldDataType.String, analyzer_name="en.microsoft"),
            SimpleField(name="page_number", type=SearchFieldDataType.Int32, filterable=True),
            SimpleField(name="chunk_index", type=SearchFieldDataType.Int32, filterable=True),
            SearchField(
                name="content_vector",
                type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
                searchable=True,
                vector_search_dimensions=self.dimensions,
                vector_search_profile_name=VECTOR_PROFILE,
            ),
        ]
        vector_search = VectorSearch(
            algorithms=[HnswAlgorithmConfiguration(name=VECTOR_ALGORITHM)],
            profiles=[
                VectorSearchProfile(name=VECTOR_PROFILE, algorithm_configuration_name=VECTOR_ALGORITHM)
            ],
        )
        semantic = None
        if self.settings.semantic_configuration:
            semantic = SemanticSearch(
                configurations=[
                    SemanticConfiguration(
                        name=self.settings.semantic_configuration,
                        prioritized_fields=SemanticPrioritizedFields(
                            title_field=SemanticField(field_name="document_name"),
                            content_fields=[SemanticField(field_name="content")],
                        ),
                    )
                ]
            )
        index = SearchIndex(
            name=self.settings.index_name,
            fields=fields,
            vector_search=vector_search,
            semantic_search=semantic,
        )
        self._index_client.create_index(index)

    def upsert(self, tenant_id: str, chunks: list[ChunkRecord], vectors: list[list[float]]) -> None:
        docs = [
            {
                "id": _key(c.chunk_id),
                "chunk_id": c.chunk_id,
                "tenant_id": tenant_id,
                "document_id": c.document_id,
                "document_name": c.document_name,
                "content": c.text,
                "page_number": c.page_number,
                "chunk_index": c.chunk_index,
                "content_vector": v,
            }
            for c, v in zip(chunks, vectors, strict=True)
        ]
        for i in range(0, len(docs), 500):
            results = self._client.merge_or_upload_documents(documents=docs[i : i + 500])
            failed = [r.key for r in results if not r.succeeded]
            if failed:
                raise ProviderError(f"Azure AI Search rejected {len(failed)} chunks")

    def delete_document(self, tenant_id: str, document_id: str) -> None:
        flt = f"tenant_id eq '{_odata_str(tenant_id)}' and document_id eq '{_odata_str(document_id)}'"
        keys = [
            {"id": r["id"]} for r in self._client.search(search_text="*", filter=flt, select=["id"], top=1000)
        ]
        if keys:
            self._client.delete_documents(documents=keys)

    def query(
        self, tenant_id: str, vector: list[float], *, k: int, document_ids: list[str], text: str | None = None
    ) -> list[VectorHit]:
        if not document_ids:
            return []
        from azure.search.documents.models import VectorizedQuery

        ids = ",".join(_odata_str(d) for d in document_ids)
        flt = f"tenant_id eq '{_odata_str(tenant_id)}' and search.in(document_id, '{ids}', ',')"
        kwargs: dict[str, Any] = {
            "search_text": text or None,
            "vector_queries": [
                VectorizedQuery(vector=vector, k_nearest_neighbors=k, fields="content_vector")
            ],
            "filter": flt,
            "top": k,
            "select": ["chunk_id", "document_id", "tenant_id"],
        }
        use_semantic = bool(text and self.settings.semantic_configuration)
        if use_semantic:
            kwargs["query_type"] = "semantic"
            kwargs["semantic_configuration_name"] = self.settings.semantic_configuration
        try:
            rows = list(self._client.search(**kwargs))
        except Exception as exc:
            raise ProviderError(f"Azure AI Search query failed ({type(exc).__name__})") from exc

        rows = [r for r in rows if r.get("tenant_id") == tenant_id and r.get("document_id") in document_ids]
        if not rows:
            return []
        if use_semantic and rows[0].get("@search.reranker_score") is not None:
            scores = [min(1.0, (r.get("@search.reranker_score") or 0.0) / 4.0) for r in rows]
        else:
            best = max(float(r.get("@search.score") or 0.0) for r in rows) or 1.0
            scores = [float(r.get("@search.score") or 0.0) / best for r in rows]
        return [
            VectorHit(chunk_id=r["chunk_id"], document_id=r["document_id"], score=s, native_hybrid=bool(text))
            for r, s in zip(rows, scores, strict=True)
        ]

    def healthy(self) -> bool:
        try:
            self._index_client.get_index(self.settings.index_name)
            return True
        except Exception:
            return False
