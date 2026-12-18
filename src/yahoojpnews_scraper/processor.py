"""Normalize finalized JSONL only. Keep raw records intact."""

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl

STR = pl.String
NUM = pl.Int64
KEYS = ["job_id", "site_id", "board_id", "post_id"]
COMMENT = pl.Struct(
    {
        "comment_id_raw": STR,
        "parent_comment_id_raw": STR,
        "depth": NUM,
        "source_order": NUM,
        "content": STR,
        "created_at_raw": STR,
        "created_at": STR,
        "scraped_at": STR,
        "expected_replies": NUM,
        "reactions": pl.Struct({"empathy_count": NUM, "insight_count": NUM, "negative_count": NUM}),
    }
)
SCHEMA = {
    "job_id": STR,
    "run_id": STR,
    "site_id": STR,
    "board_id": STR,
    "document_id_raw": STR,
    "canonical_url": STR,
    "service_id": STR,
    "keyword": STR,
    "source_order": NUM,
    "title": STR,
    "content": pl.Struct({"text": STR}),
    "created_at": STR,
    "updated_at": STR,
    "scraped_at": STR,
    "comment_status": STR,
    "comment_count": NUM,
    "reactions": pl.Struct({"info_count": NUM, "clear_count": NUM, "newpov_count": NUM}),
    "comments": pl.List(COMMENT),
}


def normalize(paths):
    paths = [p for p in paths if p.stat().st_size]
    raw = pl.scan_ndjson(paths, schema=SCHEMA).collect() if paths else pl.DataFrame(schema=SCHEMA)
    raw = raw.rename({"document_id_raw": "post_id"})
    if raw.select(KEYS).is_duplicated().any():
        raise ValueError("duplicate article key")
    times = pl.col("^.*_at$").str.to_datetime(format="%+", time_zone="UTC")
    jst = pl.col("created_at").dt.convert_time_zone("Asia/Tokyo")
    posts = (
        raw.drop("comments")
        .unnest("reactions", "content")
        .rename({"text": "body", "canonical_url": "url"})
        .with_columns(times)
        .with_columns(
            jst.dt.date().alias("published_date_jst"), jst.dt.time().alias("published_time_jst")
        )
    )
    comments = (
        raw.select(*KEYS, "run_id", "comments")
        .explode("comments", empty_as_null=False)
        .filter(pl.col("comments").is_not_null())
        .unnest("comments")
        .unnest("reactions")
        .rename(
            {
                "comment_id_raw": "comment_id",
                "parent_comment_id_raw": "parent_comment_id",
                "content": "body",
            }
        )
        .with_columns(times)
    )
    counts = comments.group_by(KEYS).agg(
        (pl.col("depth") == 0).sum().cast(NUM).alias("parent_count"),
        (pl.col("depth") == 1).sum().cast(NUM).alias("reply_count"),
    )
    summary = (
        posts.select(*KEYS, "scraped_at", "comment_status", "info_count", "clear_count", "newpov_count")
        .join(counts, on=KEYS, how="left", validate="1:1")
        .with_columns(
            pl.when(pl.col("comment_status") == "open")
            .then(pl.col("parent_count", "reply_count").fill_null(0))
            .otherwise(None)
            .name.keep()
        )
    )
    return {"posts": posts, "comments": comments, "summary": summary}


def download(store, job_id, folder):
    prefix = f"{store.prefix}/{job_id}/"
    paths = []
    for page in store.client.get_paginator("list_objects_v2").paginate(
        Bucket=store.bucket, Prefix=prefix
    ):
        for obj in page.get("Contents", []):
            if not obj["Key"].endswith("/manifest.json"):
                continue
            manifest = json.loads(
                store.client.get_object(Bucket=store.bucket, Key=obj["Key"])["Body"].read()
            )
            key = manifest["final_object_key"]
            if key.rsplit("/", 1)[0] != obj["Key"].rsplit("/", 1)[0] or not re.fullmatch(
                r"job_\d{8}_\d{6}\.jsonl", key.split("/")[-1]
            ):
                raise ValueError("invalid manifest")
            path = folder / f"{len(paths)}.jsonl"
            store.client.download_file(store.bucket, key, str(path))
            if path.stat().st_size != manifest["byte_count"]:
                raise ValueError("incomplete download")
            paths.append(path)
    return paths


def export(base, job_id, fmt="jsonl", store=None):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", job_id) or fmt not in ("jsonl", "parquet"):
        raise ValueError("invalid export request")
    root = Path(base) / "outputs" / job_id
    with TemporaryDirectory() as temp:
        paths = download(store, job_id, Path(temp)) if store else sorted(root.glob("*/job_*.jsonl"))
        if not paths:
            raise ValueError("no finalized output for this job")
        frames = normalize(paths)
    folder = root / "processed"
    folder.mkdir(parents=True, exist_ok=True)
    result = {}
    for name, frame in frames.items():
        dest = folder / f"{name}.{fmt}"
        tmp = dest.with_suffix(".tmp")
        if fmt == "parquet":
            frame.write_parquet(tmp)
        else:
            frame.write_ndjson(tmp)
        tmp.replace(dest)
        result[name] = {"path": str(dest), "rows": frame.height}
    return result
