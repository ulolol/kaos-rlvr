"""Partitioned JSONL + SHA-256 manifest exporter for S3 / MinIO / R2."""

from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse


def parse_s3_uri(uri: str) -> tuple[str, str]:
    """Parse `s3://bucket/optional/prefix` into `(bucket, prefix)`."""
    parsed = urlparse(uri)
    if parsed.scheme != "s3" or not parsed.netloc:
        raise ValueError(f"Invalid S3 URI (expected s3://bucket/prefix): {uri!r}")
    return parsed.netloc, parsed.path.strip("/")


class S3SyntheticExporter:
    """Uploads partitioned synthetic JSONL shards and a checksum manifest to S3."""

    def __init__(
        self,
        *,
        s3_client: Any = None,
        endpoint_url: str | None = None,
    ) -> None:
        self._client = s3_client
        self.endpoint_url = endpoint_url or os.environ.get(
            "KAOS_RLVR_S3_ENDPOINT_URL"
        )

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                import boto3
            except ImportError as exc:
                raise RuntimeError(
                    "boto3 is required for S3SyntheticExporter; "
                    "install with `uv sync --extra distributed`."
                ) from exc
            self._client = boto3.client("s3", endpoint_url=self.endpoint_url)
        return self._client

    def export_records(
        self, records: list[dict[str, Any]], s3_uri: str
    ) -> dict[str, Any]:
        bucket, prefix = parse_s3_uri(s3_uri)
        client = self._get_client()
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

        grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for rec in records:
            task_id = str(rec.get("task_id", "unknown"))
            bend_ver = str(rec.get("bend_version", "unknown")).replace(" ", "_")
            grouped[(task_id, bend_ver)].append(rec)

        shards: list[dict[str, Any]] = []
        for (task_id, bend_ver), items in sorted(grouped.items()):
            payload = "".join(
                json.dumps(item, ensure_ascii=False) + "\n" for item in items
            ).encode("utf-8")
            sha = hashlib.sha256(payload).hexdigest()
            rel = f"task_id={task_id}/bend={bend_ver}/part-{ts}-{sha[:8]}.jsonl"
            key = f"{prefix}/{rel}" if prefix else rel
            client.put_object(
                Bucket=bucket,
                Key=key,
                Body=payload,
                ContentType="application/x-ndjson",
            )
            shards.append(
                {
                    "key": key,
                    "s3_uri": f"s3://{bucket}/{key}",
                    "task_id": task_id,
                    "bend_version": bend_ver,
                    "record_count": len(items),
                    "sha256": sha,
                    "bytes": len(payload),
                }
            )

        manifest = {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "total_records": len(records),
            "shard_count": len(shards),
            "shards": shards,
        }
        manifest_key = (
            f"{prefix}/manifest-{ts}.json" if prefix else f"manifest-{ts}.json"
        )
        client.put_object(
            Bucket=bucket,
            Key=manifest_key,
            Body=json.dumps(manifest, indent=2).encode("utf-8"),
            ContentType="application/json",
        )
        manifest["manifest_uri"] = f"s3://{bucket}/{manifest_key}"
        return manifest
