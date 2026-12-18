"""Optional container storage. Credentials never enter the checkpoint."""

import json
import os
from pathlib import Path

from ..models import Checkpoint
from .local import LocalOutput, append, encode, lines, post_key


class ContainerStore:
    def __init__(self, base):
        import boto3
        import psycopg

        self.base = Path(base).resolve()
        required = (
            "DATABASE_URL",
            "S3_ENDPOINT_URL",
            "S3_BUCKET",
            "S3_ACCESS_KEY_ID",
            "S3_SECRET_ACCESS_KEY",
        )
        if missing := [k for k in required if not os.getenv(k)]:
            raise ValueError("missing settings: " + ", ".join(missing))
        self.client = boto3.client(
            "s3",
            endpoint_url=os.environ["S3_ENDPOINT_URL"],
            aws_access_key_id=os.environ["S3_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["S3_SECRET_ACCESS_KEY"],
            region_name=os.getenv("S3_REGION") or "us-east-1",
        )
        self.bucket = os.environ["S3_BUCKET"]
        self.prefix = (os.getenv("S3_PREFIX") or "yahoojpnews").strip("/")
        self.connect = lambda: psycopg.connect(os.environ["DATABASE_URL"])
        with self.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS yahoojpnews_job_checkpoints (
                job_id TEXT PRIMARY KEY, updated_at TIMESTAMPTZ NOT NULL,payload JSONB NOT NULL)""")

    def save(self, cp):
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO yahoojpnews_job_checkpoints(job_id,updated_at,payload)
                VALUES (%s,%s,%s::jsonb) ON CONFLICT (job_id) DO UPDATE SET
                updated_at=excluded.updated_at,payload=excluded.payload""",
                (cp.job_id, cp.updated_at, cp.model_dump_json()),
            )

    def load(self, job_id):
        with self.connect() as conn:
            row = conn.execute(
                """SELECT payload FROM yahoojpnews_job_checkpoints
                WHERE (%s::text IS NULL OR job_id=%s) ORDER BY updated_at DESC LIMIT 1""",
                (job_id, job_id),
            ).fetchone()
        return Checkpoint.model_validate(row[0]) if row else None

    def output(self, cp):
        path = self.base / "staging" / cp.job_id / cp.active_run_id
        return S3Output(
            path,
            cp.run_started_at or cp.updated_at,
            self,
            f"{self.prefix}/{cp.job_id}/{cp.active_run_id}",
        )


class S3Output(LocalOutput):
    def __init__(self, root, started, store, prefix):
        super().__init__(root, started)
        self.client = store.client
        self.bucket = store.bucket
        self.prefix = prefix
        self.pending = bytearray()
        self.keys = []
        self.segments = []

    def put(self, name, data):
        key = f"{self.prefix}/{name}"
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=data, IfNoneMatch="*")
        except self.client.exceptions.ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
            if hasattr(data, "seek"):
                data.seek(0)
                data = data.read()
            if self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read() != data:
                raise FileExistsError(key) from exc
        return key

    def store(self, item):
        line = encode(item)
        append(self.raw, line)
        self.pending.extend(line)
        self.keys.append(post_key(item))
        if len(self.pending) >= 8388608 or len(self.keys) >= 100:
            return self.flush()
        return []

    def flush(self):
        if not self.keys:
            return []
        name = f"segments/posts/part-{len(self.segments) + 1:06}.jsonl"
        self.segments.append(self.put(name, bytes(self.pending)))
        self.pending.clear()
        keys, self.keys = self.keys, []
        return keys

    def recover(self):
        committed = set()
        # A new container can lose the local staging directory after publishing failures.
        if not self.failures.stat().st_size:
            try:
                saved = self.client.get_object(Bucket=self.bucket, Key=self.prefix + "/failures.jsonl")
                self.failures.write_bytes(saved["Body"].read())
            except self.client.exceptions.NoSuchKey:
                pass
        pages = self.client.get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=self.prefix + "/segments/posts/"
        )
        for page in pages:
            for obj in page.get("Contents", []):
                self.segments.append(obj["Key"])
                body = self.client.get_object(Bucket=self.bucket, Key=obj["Key"])["Body"]
                for line in body.iter_lines():
                    committed.add(post_key(json.loads(line)))
        local = set()
        for item in lines(self.raw):
            k = post_key(item)
            local.add(k)
            if k not in committed:
                self.pending.extend(encode(item))
                self.keys.append(k)
                if len(self.keys) >= 100 or len(self.pending) >= 8388608:
                    committed.update(self.flush())
        if committed - local:
            for name in self.segments:
                for line in self.client.get_object(Bucket=self.bucket, Key=name)["Body"].iter_lines():
                    if post_key(json.loads(line)) not in local:
                        append(self.raw, line + b"\n")
        committed.update(self.flush())
        return committed

    def finalize(self):
        keys = self.flush()
        with self.raw.open("rb") as f:
            final = self.put(self.final.name, f)
        failures = self.put("failures.jsonl", self.failures.read_bytes())
        self.put(
            "manifest.json",
            encode(
                {
                    "schema_version": "yahoojpnews.manifest.v1",
                    "final_object_key": final,
                    "failure_object_key": failures,
                    "record_count": sum(1 for _ in lines(self.raw)),
                    "byte_count": self.raw.stat().st_size,
                    "segments": self.segments,
                }
            ),
        )
        return keys, {"storage_mode": "s3_compatible", "bucket": self.bucket, "object_key": final}

    def report(self, report):
        self.put("report.json", encode(report))
