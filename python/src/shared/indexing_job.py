"""Payload stored in GCS for a Cloud Run indexing execution."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any


@dataclass
class IndexingJobPayload:
    """Manifest schema, including fields accepted by earlier executions."""

    worker_name: str
    file_names: list[str]
    conversation_id: str
    collection_name: str
    job_id: str
    storage_namespace: str | None = None
    metadata: dict[str, Any] | None = None

    def to_json(self) -> bytes:
        payload = {
            "workerName": self.worker_name,
            "fileName": self.file_names,
            "conversationId": self.conversation_id,
            "collectionName": self.collection_name,
            "jobId": self.job_id,
            "storageNamespace": self.storage_namespace,
            "metadata": self.metadata or {},
        }
        return json.dumps(payload).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes) -> IndexingJobPayload:
        obj = json.loads(data.decode("utf-8"))
        return cls(
            worker_name=obj.get("workerName", ""),
            file_names=list(obj.get("fileName") or []),
            conversation_id=obj["conversationId"],
            collection_name=obj["collectionName"],
            job_id=obj.get("jobId") or str(uuid.uuid4()),
            storage_namespace=obj.get("storageNamespace"),
            metadata=obj.get("metadata") or {},
        )
