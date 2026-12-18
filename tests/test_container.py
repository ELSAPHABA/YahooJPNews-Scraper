"""Opt in with an isolated PostgreSQL test database. S3 stays in memory."""

import os
from uuid import uuid4

import pytest

from yahoojpnews_scraper.models import Checkpoint, JobConfig
from yahoojpnews_scraper.outputs.container import ContainerStore
from yahoojpnews_scraper.outputs.local import post_key
from yahoojpnews_scraper.processor import export


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="needs a test PostgreSQL database")
def test_checkpoint_segments_and_recovery(tmp_path, monkeypatch):
    moto = pytest.importorskip("moto")
    with moto.mock_aws():
        for k, v in {
            "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
            "S3_ENDPOINT_URL": "https://s3.amazonaws.com",
            "S3_REGION": "us-east-1",
            "S3_BUCKET": "scraper-test",
            "S3_ACCESS_KEY_ID": "testing",
            "S3_SECRET_ACCESS_KEY": "testing",
            "S3_PREFIX": "test",
        }.items():
            monkeypatch.setenv(k, v)
        store = ContainerStore(tmp_path)
        store.client.create_bucket(Bucket=store.bucket)
        job_id = uuid4().hex
        cfg = JobConfig(job_id=job_id, keyword="test", storage="s3_compatible")
        cp = Checkpoint(job_id=job_id, job_config=cfg, active_run_id="run1")
        cp.run_started_at = cp.updated_at
        store.save(cp)
        output = store.output(cp)
        item = {
            "job_id": job_id,
            "site_id": "yahoojpnews",
            "board_id": "news",
            "document_id_raw": "xyz",
            "created_at": "2026-01-01T00:00:00Z",
            "comments": [],
            "comment_status": "open",
        }
        assert not output.store(item)
        with monkeypatch.context() as m:

            def fail(*args, **kwargs):
                raise OSError()

            m.setattr(store.client, "put_object", fail)
            with pytest.raises(OSError):
                output.flush()
        assert not store.load(job_id).completed_keys
        output.flush()
        # New ephemeral worker has no local staging or committed keys in PostgreSQL.
        store.base = tmp_path / "fresh"
        recovered = store.output(store.load(job_id))
        cp.completed_keys.update(recovered.recover())
        recovered.finalize()
        store.save(cp)
        assert store.load(job_id).completed_keys == {post_key(item)}
        assert export(tmp_path, job_id, store=store)["posts"]["rows"] == 1
        with store.connect() as c:
            assert (
                c.execute(
                    "SELECT count(*) FROM yahoojpnews_job_checkpoints WHERE job_id=%s", (job_id,)
                ).fetchone()[0]
                == 1
            )
