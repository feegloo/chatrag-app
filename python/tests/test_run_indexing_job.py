"""A job consumes one manifest and keeps failed manifests available for retries."""
from unittest.mock import MagicMock

from google.cloud import storage

import run_indexing_job
from shared import telemetry


def test_missing_manifest_exits_without_starting_a_worker(monkeypatch):
    monkeypatch.delenv('INDEX_JOB_MANIFEST', raising=False)
    assert run_indexing_job.main() == 2


def test_manifest_is_deleted_only_after_success(monkeypatch):
    manifest = MagicMock()
    manifest.download_as_bytes.return_value = b'{}'
    client = MagicMock()
    client.bucket.return_value.blob.return_value = manifest
    monkeypatch.setattr(storage, 'Client', lambda: client)
    monkeypatch.setattr(telemetry, 'flush_processing_errors', lambda **_kwargs: None)
    monkeypatch.setenv('GCS_BUCKET', 'offline-bucket')
    monkeypatch.setattr(run_indexing_job, '_process_message', lambda message, **_kwargs: message.nack())
    assert run_indexing_job.run_manifest('manifest.json') == 1
    manifest.delete.assert_not_called()
    monkeypatch.setattr(run_indexing_job, '_process_message', lambda message, **_kwargs: message.ack())
    assert run_indexing_job.run_manifest('manifest.json') == 0
    manifest.delete.assert_called_once()
