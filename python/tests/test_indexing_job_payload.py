"""The GCS manifest retains the payload format of existing indexing jobs."""

import json

from shared.indexing_job import IndexingJobPayload


def test_payload_round_trip():
    p = IndexingJobPayload(
        worker_name="chatrag-001",
        file_names=["/tmp/a.pdf", "gs://b/a.pdf"],
        conversation_id="conv-1",
        collection_name="col-1",
        job_id="job-uuid",
        storage_namespace="ns",
        metadata={"k": "v"},
    )
    raw = p.to_json()
    parsed = json.loads(raw)
    # Field names match the contract requested by the user.
    assert parsed["workerName"] == "chatrag-001"
    assert parsed["fileName"] == ["/tmp/a.pdf", "gs://b/a.pdf"]
    assert parsed["conversationId"] == "conv-1"

    revived = IndexingJobPayload.from_json(raw)
    assert revived == p


def test_from_json_tolerates_missing_optional_fields():
    raw = json.dumps(
        {
            "workerName": "",
            "fileName": ["a.pdf"],
            "conversationId": "c1",
            "collectionName": "col",
        }
    ).encode()
    payload = IndexingJobPayload.from_json(raw)
    assert payload.job_id  # auto-generated UUID
    assert payload.metadata == {}
    assert payload.storage_namespace is None
