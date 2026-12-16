"""Local indexing and job execution preserve CPU reservation accounting."""

import threading

import pytest

from shared import cpu_budget, indexing


@pytest.fixture(autouse=True)
def reset_budget(monkeypatch):
    monkeypatch.setattr(cpu_budget, "MAIN_MAX_CPU", 2)
    monkeypatch.setattr(cpu_budget, "_budget", threading.BoundedSemaphore(2))
    monkeypatch.setattr(cpu_budget, "_in_use", 0)


def test_runs_inline_when_budget_available(monkeypatch):
    called = {}

    def _fake_inline(*, conversation_id, collection_name, file_paths, on_progress, user_language=None):
        called["ran"] = True
        return {"ok": True}

    monkeypatch.setattr(indexing, "_index_documents_inline", _fake_inline)
    monkeypatch.setattr(cpu_budget, "estimate_slots_for_file", lambda _p: 1)

    result = indexing.index_documents(
        conversation_id="c1",
        collection_name="col1",
        file_paths=["/tmp/small.pdf"],
    )
    assert called.get("ran") is True
    assert result == {"ok": True}


def test_exhausted_budget_keeps_other_jobs_reservations(monkeypatch):
    monkeypatch.setattr(cpu_budget, "estimate_slots_for_file", lambda _path: 2)
    assert cpu_budget.try_reserve(2)
    monkeypatch.setattr(indexing, "_index_documents_inline", lambda **_kwargs: {"ok": True})
    result = indexing.index_documents(
        conversation_id="conversation", collection_name="collection", file_paths=["/tmp/file.pdf"],
    )
    assert result == {"ok": True}
    assert cpu_budget.available_slots() == 0
    cpu_budget.release(2)
    assert cpu_budget.available_slots() == 2


def test_releases_slots_after_inline_run(monkeypatch):
    monkeypatch.setattr(cpu_budget, "estimate_slots_for_file", lambda _p: 1)
    monkeypatch.setattr(indexing, "_index_documents_inline", lambda **_: {})
    assert cpu_budget.available_slots() == cpu_budget.MAIN_MAX_CPU  # baseline

    indexing.index_documents(
        conversation_id="c1",
        collection_name="col1",
        file_paths=["/tmp/a.pdf"],
    )
    assert cpu_budget.available_slots() == cpu_budget.MAIN_MAX_CPU


def test_releases_slots_even_on_inline_exception(monkeypatch):
    monkeypatch.setattr(cpu_budget, "estimate_slots_for_file", lambda _p: 1)

    def _bad(**_):
        raise RuntimeError("boom")

    monkeypatch.setattr(indexing, "_index_documents_inline", _bad)
    with pytest.raises(RuntimeError, match="boom"):
        indexing.index_documents(
            conversation_id="c1",
            collection_name="col1",
            file_paths=["/tmp/a.pdf"],
        )
    assert cpu_budget.available_slots() == cpu_budget.MAIN_MAX_CPU
