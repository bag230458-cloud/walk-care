from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from typing import Any

from psycopg.types.json import Jsonb

from app.core.time import iso, now_kst
from app.rag.chunker import (
    CHUNKER_VERSION,
    MAX_CHARS,
    OVERLAP,
    TOKENIZER_VERSION,
    chunk_text,
    tokenize,
)

RETRIEVER_VERSION = "bm25-k1.5-b0.75-v1"
BM25_K1 = 1.5
BM25_B = 0.75
TOP_K = 8


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _target_where(service_id: int | str | None, place_id: int | None, source: str | None = None) -> tuple[str, list[Any]]:
    if place_id is not None:
        return "place_id = %s", [place_id]
    return "source = %s AND service_id = %s", [source, service_id]


def _deactivate_others(conn: Any, *, source: str, service_id: str | None, place_id: int | None, section: str, keep_id: int | None = None) -> None:
    where, params = _target_where(service_id, place_id, source)
    query = f"UPDATE rag_documents SET active = false WHERE {where} AND section = %s AND active"
    params = [*params, section]
    if keep_id is not None:
        query += " AND id <> %s"
        params.append(keep_id)
    conn.execute(query, tuple(params))


def sync_document(
    conn: Any,
    *,
    source: str,
    service_id: str | None = None,
    place_id: int | None = None,
    section: str,
    title: str,
    content: str,
    cache: str,
    fetched_at: Any,
    source_url: str | None = None,
) -> int | None:
    content = (content or "").strip()
    if not content:
        _deactivate_others(conn, source=source, service_id=service_id, place_id=place_id, section=section)
        return None
    content_hash = _sha256(content)
    document_version = f"{content_hash[:16]}:{CHUNKER_VERSION}:{TOKENIZER_VERSION}"

    if place_id is not None:
        existing = conn.execute(
            "SELECT id FROM rag_documents WHERE place_id = %s AND section = %s AND content_hash = %s ORDER BY id LIMIT 1",
            (place_id, section, content_hash),
        ).fetchone()
    else:
        existing = conn.execute(
            "SELECT id FROM rag_documents WHERE source = %s AND service_id = %s AND section = %s AND content_hash = %s ORDER BY id LIMIT 1",
            (source, service_id, section, content_hash),
        ).fetchone()

    if existing is not None:
        document_id = existing["id"]
        _deactivate_others(conn, source=source, service_id=service_id, place_id=place_id, section=section, keep_id=document_id)
        conn.execute(
            "UPDATE rag_documents SET active = true, title = %s, cache = %s, fetched_at = %s, source_url = %s WHERE id = %s",
            (title, cache, fetched_at, source_url, document_id),
        )
        return document_id

    _deactivate_others(conn, source=source, service_id=service_id, place_id=place_id, section=section)
    document_id = conn.execute(
        """
        INSERT INTO rag_documents(
            source, service_id, place_id, section, title, content, content_hash,
            document_version, source_url, cache, fetched_at, active
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, true)
        RETURNING id
        """,
        (
            source, service_id, place_id, section, title, content, content_hash,
            document_version, source_url, cache, fetched_at,
        ),
    ).fetchone()["id"]

    ordinal = 0
    for piece in chunk_text(content, max_chars=MAX_CHARS, overlap=OVERLAP):
        # Title terms are search normalization only (weighted by repetition); quoted content stays original.
        tokens = tokenize(f"{title} {title} {title}\n{piece['content']}")
        if not tokens:
            continue
        conn.execute(
            """
            INSERT INTO rag_chunks(
                document_id, ordinal, content, start_offset, end_offset, tokens,
                token_count, tokenizer_version, chunker_version
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                document_id, ordinal, piece["content"], piece["start_offset"], piece["end_offset"],
                Jsonb(tokens), len(tokens), TOKENIZER_VERSION, CHUNKER_VERSION,
            ),
        )
        ordinal += 1
    return document_id


def _apply_text(apply: Any) -> str:
    if isinstance(apply, str):
        return apply
    if not isinstance(apply, list):
        return ""
    parts: list[str] = []
    for item in apply:
        if isinstance(item, dict):
            name = (item.get("name") or "").strip()
            link = (item.get("link") or "").strip()
            text = " ".join(part for part in (name, link) if part)
            if text:
                parts.append(text)
        elif isinstance(item, str) and item.strip():
            parts.append(item.strip())
    return "\n".join(parts)


def _facility_content(row: dict[str, Any]) -> str:
    extra = row.get("extra") or {}
    parts: list[str] = [row.get("name") or ""]
    if extra.get("kind_name"):
        parts.append(str(extra["kind_name"]))
    if extra.get("subtype"):
        parts.append(str(extra["subtype"]))
    if row.get("address"):
        parts.append(str(row["address"]))
    if row.get("phone"):
        parts.append(str(row["phone"]))
    services = extra.get("services")
    if isinstance(services, list):
        for item in services:
            if isinstance(item, dict):
                parts.append(" ".join(str(item.get(k)) for k in ("type", "name") if item.get(k)))
    for key in ("place", "target", "days", "time"):
        if extra.get(key):
            parts.append(str(extra[key]))
    return "\n".join(part.strip() for part in parts if part and str(part).strip())


def sync_all(conn: Any) -> dict[str, int]:
    docs = 0
    for row in conn.execute("SELECT * FROM welfare_services ORDER BY source, service_id").fetchall():
        detail = row.get("detail") or {}
        sections = {
            "summary": row.get("summary") or "",
            "target": detail.get("target") or "",
            "criteria": detail.get("criteria") or "",
            "benefit": detail.get("benefit") or "",
            "apply": _apply_text(detail.get("apply")),
        }
        for section, content in sections.items():
            if sync_document(
                conn,
                source=row["source"], service_id=row["service_id"], section=section,
                title=row["name"], content=content, cache=row["cache"],
                fetched_at=row["fetched_at"], source_url=detail.get("link"),
            ) is not None:
                docs += 1
    for row in conn.execute("SELECT * FROM places ORDER BY id").fetchall():
        content = _facility_content(row)
        if sync_document(
            conn,
            source=row["kind"], place_id=row["id"], section="facility",
            title=row["name"], content=content, cache=row["cache"],
            fetched_at=row["fetched_at"], source_url=None,
        ) is not None:
            docs += 1
    return {"documents": docs}


def _scope_filter(service_ids: list[str] | None, place_ids: list[int] | None) -> tuple[str, list[Any]]:
    conditions: list[str] = []
    params: list[Any] = []
    if service_ids is not None:
        if service_ids:
            conditions.append("d.service_id = ANY(%s)")
            params.append(list(service_ids))
        else:
            conditions.append("FALSE")
    if place_ids is not None:
        if place_ids:
            conditions.append("d.place_id = ANY(%s)")
            params.append(list(place_ids))
        else:
            conditions.append("FALSE")
    if not conditions:
        return "", params
    return " AND (" + " OR ".join(conditions) + ")", params


def corpus_hash(conn: Any, service_ids: list[str] | None = None, place_ids: list[int] | None = None) -> str:
    scope_sql, params = _scope_filter(service_ids, place_ids)
    rows = conn.execute(
        f"SELECT d.id, d.content_hash, d.document_version FROM rag_documents d "
        f"WHERE d.active{scope_sql} ORDER BY d.id",
        tuple(params),
    ).fetchall()
    payload = [[row["id"], row["content_hash"], row["document_version"]] for row in rows]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode("utf-8")).hexdigest()


def retrieve(
    conn: Any,
    query: str,
    *,
    service_ids: list[str] | None = None,
    place_ids: list[int] | None = None,
    top_k: int = TOP_K,
) -> list[dict[str, Any]]:
    query_tokens = tokenize(query)
    if not query_tokens:
        return []
    scope_sql, params = _scope_filter(service_ids, place_ids)
    rows = conn.execute(
        f"""
        SELECT c.id AS chunk_id, c.document_id, c.ordinal, c.content, c.tokens, c.token_count,
               c.start_offset, c.end_offset, c.tokenizer_version, c.chunker_version,
               d.source, d.service_id, d.place_id, d.section, d.title, d.content_hash,
               d.document_version, d.cache, d.fetched_at
        FROM rag_chunks c
        JOIN rag_documents d ON d.id = c.document_id
        WHERE d.active{scope_sql}
        ORDER BY c.document_id, c.ordinal
        """,
        tuple(params),
    ).fetchall()
    if not rows:
        return []
    n_docs = len(rows)
    total_len = sum(int(row["token_count"] or 0) for row in rows)
    avgdl = total_len / n_docs if n_docs else 0.0
    if avgdl == 0:
        return []
    counters = [Counter(row["tokens"] if isinstance(row["tokens"], list) else []) for row in rows]
    df: Counter[str] = Counter()
    for counter in counters:
        for term in counter:
            df[term] += 1
    query_counter = Counter(query_tokens)
    scored: list[tuple[float, int, int, dict[str, Any]]] = []
    for row, counter in zip(rows, counters):
        dl = int(row["token_count"] or 0)
        score = 0.0
        for term, qf in query_counter.items():
            tf = counter.get(term, 0)
            if tf <= 0:
                continue
            df_t = df.get(term, 0)
            idf = math.log(1.0 + (n_docs - df_t + 0.5) / (df_t + 0.5))
            denom = tf + BM25_K1 * (1.0 - BM25_B + BM25_B * dl / avgdl)
            if denom <= 0:
                continue
            score += idf * (tf * (BM25_K1 + 1.0) / denom) * qf
        if score <= 0:
            continue
        scored.append((score, row["document_id"], row["ordinal"], row))
    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    hits: list[dict[str, Any]] = []
    for score, _doc_id, _ordinal, row in scored[: max(0, int(top_k))]:
        hits.append(
            {
                "chunk_id": row["chunk_id"],
                "document_id": row["document_id"],
                "ordinal": row["ordinal"],
                "score": round(float(score), 6),
                "source": row["source"],
                "service_id": row["service_id"],
                "place_id": row["place_id"],
                "section": row["section"],
                "title": row["title"],
                "content": row["content"],
                "content_hash": row["content_hash"],
                "document_version": row["document_version"],
                "tokenizer_version": row["tokenizer_version"],
                "chunker_version": row["chunker_version"],
                "cache": row["cache"],
                "fetched_at": iso(row["fetched_at"]),
            }
        )
    return hits


def store_retrieval(conn: Any, agent_run_id: int, query: str, hits: list[dict[str, Any]], corpus_hash_value: str) -> int:
    return conn.execute(
        """
        INSERT INTO rag_retrievals(agent_run_id, query, retriever_version, corpus_hash, hits, retrieved_at)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (agent_run_id, query, RETRIEVER_VERSION, corpus_hash_value, Jsonb(hits), now_kst()),
    ).fetchone()["id"]
