from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.rag import chunker, service as rag_service
from app.welfare import service as welfare_service

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "rag" / "expected_queries.json"


def test_chunker_limits_overlap_offsets_and_ko_ngrams():
    text = ("걸음이 줄어든 어르신에게 식사 지원과 방문 돌봄을 연결합니다. " * 80).strip()
    chunks = chunker.chunk_text(text, max_chars=800, overlap=100)
    assert len(chunks) > 1
    for chunk in chunks:
        assert 0 < len(chunk["content"]) <= 800
        assert text[chunk["start_offset"]:chunk["end_offset"]] == chunk["content"]
    for left, right in zip(chunks, chunks[1:]):
        assert left["end_offset"] - right["start_offset"] >= 100
    tokens = chunker.tokenize("급식 지원")
    assert "급식" in tokens and "지원" in tokens
    assert "급식" in tokens and any(len(t) in (2, 3) and all("가" <= ch <= "힣" for ch in t) for t in tokens)
    assert chunker.CHUNKER_VERSION and chunker.TOKENIZER_VERSION


def test_sync_is_idempotent_versions_snapshot_and_scope(conn):
    welfare_service.load_samples(conn)
    conn.commit()
    agent_run_id = conn.execute(
        """
        INSERT INTO agent_runs(case_id, requested_by, classification, facts, llm, input_hash)
        SELECT c.id, u.id, '{}'::jsonb, '{}'::jsonb, 'ok', 'rag-test'
        FROM cases c JOIN users u ON u.role = 'worker' ORDER BY c.id, u.id LIMIT 1
        RETURNING id
        """
    ).fetchone()
    if agent_run_id is None:
        worker = conn.execute("SELECT id FROM users WHERE role='worker' ORDER BY id LIMIT 1").fetchone()["id"]
        elder = conn.execute("SELECT id FROM elders ORDER BY id LIMIT 1").fetchone()["id"]
        case_id = conn.execute(
            "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at) "
            "VALUES (%s, 'manual', 'candidate', %s, now()) RETURNING id",
            (elder, worker),
        ).fetchone()["id"]
        agent_run_id = conn.execute(
            "INSERT INTO agent_runs(case_id, requested_by, classification, facts, llm, input_hash) "
            "VALUES (%s, %s, '{}'::jsonb, '{}'::jsonb, 'ok', 'rag-test') RETURNING id",
            (case_id, worker),
        ).fetchone()["id"]
    agent_run_id = agent_run_id["id"] if isinstance(agent_run_id, dict) else agent_run_id

    docs1 = conn.execute("SELECT count(*) AS n FROM rag_documents").fetchone()["n"]
    chunks1 = conn.execute("SELECT count(*) AS n FROM rag_chunks").fetchone()["n"]
    assert docs1 > 0 and chunks1 > 0
    rag_service.sync_all(conn)
    conn.commit()
    assert conn.execute("SELECT count(*) AS n FROM rag_documents").fetchone()["n"] == docs1
    assert conn.execute("SELECT count(*) AS n FROM rag_chunks").fetchone()["n"] == chunks1

    query = "노인맞춤돌봄서비스 돌봄"
    hits = rag_service.retrieve(conn, query, service_ids=["WLF00003191"], top_k=8)
    assert hits
    assert all(hit["service_id"] == "WLF00003191" for hit in hits)
    assert all(hit["tokenizer_version"] == chunker.TOKENIZER_VERSION for hit in hits)
    scope_other = rag_service.retrieve(conn, query, service_ids=["WLF00002518"], top_k=8)
    assert all(hit["service_id"] == "WLF00002518" for hit in scope_other)
    corpus1 = rag_service.corpus_hash(conn, service_ids=["WLF00003191"])
    retrieval_id = rag_service.store_retrieval(conn, agent_run_id, query, hits, corpus1)
    conn.commit()
    snapshot = conn.execute("SELECT hits FROM rag_retrievals WHERE id = %s", (retrieval_id,)).fetchone()["hits"]
    assert snapshot[0]["content"] == hits[0]["content"]

    old_doc_id = hits[0]["document_id"]
    old_hash = conn.execute("SELECT content_hash FROM rag_documents WHERE id = %s", (old_doc_id,)).fetchone()["content_hash"]
    old_summary = conn.execute(
        "SELECT summary FROM welfare_services WHERE source='central' AND service_id='WLF00003191'"
    ).fetchone()["summary"]
    conn.execute(
        "UPDATE welfare_services SET summary = %s WHERE source='central' AND service_id='WLF00003191'",
        ("변경된 원문 기반 돌봄 안내 " + "추가 문장 " * 120,),
    )
    rag_service.sync_all(conn)
    conn.commit()
    active = conn.execute(
        "SELECT id, content_hash FROM rag_documents WHERE source='central' AND service_id='WLF00003191' "
        "AND section='summary' AND active"
    ).fetchall()
    assert len(active) == 1
    docs_changed = conn.execute("SELECT count(*) AS n FROM rag_documents").fetchone()["n"]
    assert docs_changed == docs1 + 1
    old_doc = conn.execute(
        "SELECT active FROM rag_documents WHERE source='central' AND service_id='WLF00003191' "
        "AND section='summary' AND content_hash = %s",
        (old_hash,),
    ).fetchone()
    assert old_doc["active"] is False
    corpus2 = rag_service.corpus_hash(conn, service_ids=["WLF00003191"])
    assert corpus2 != corpus1
    preserved = conn.execute("SELECT hits FROM rag_retrievals WHERE id = %s", (retrieval_id,)).fetchone()["hits"]
    assert preserved == snapshot

    conn.execute(
        "UPDATE welfare_services SET summary = %s WHERE source='central' AND service_id='WLF00003191'",
        (old_summary,),
    )
    rag_service.sync_all(conn)
    conn.commit()
    reverted_docs = conn.execute("SELECT count(*) AS n FROM rag_documents").fetchone()["n"]
    assert reverted_docs == docs_changed
    reactivated = conn.execute(
        "SELECT active FROM rag_documents WHERE source='central' AND service_id='WLF00003191' "
        "AND section='summary' AND content_hash = %s",
        (old_hash,),
    ).fetchone()
    assert reactivated["active"] is True
    assert rag_service.corpus_hash(conn, service_ids=["WLF00003191"]) == corpus1


def test_fixed_korean_queries_recall_at_5(conn):
    welfare_service.load_samples(conn)
    conn.commit()
    spec = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert len(spec["queries"]) == 4
    recalls = []
    for item in spec["queries"]:
        hits = rag_service.retrieve(conn, item["query"], top_k=8)
        top5 = hits[:5]
        expected = item["expected"]
        matched = any(
            any(
                (exp.get("service_id") is None or hit["service_id"] == exp.get("service_id"))
                and (exp.get("title") is None or hit.get("title") == exp.get("title"))
                and hit["section"] == exp.get("section")
                for exp in expected
            )
            for hit in top5
        )
        recalls.append(1.0 if matched else 0.0)
        assert matched, (item["name"], [(h["service_id"], h.get("title"), h["section"], h["score"]) for h in top5])
    assert sum(recalls) / len(recalls) >= 0.75
