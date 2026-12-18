import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ..models import Checkpoint


def encode(item):
    return (json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("wb") as file:
        if isinstance(data, Path):
            with data.open("rb") as stream:
                shutil.copyfileobj(stream, file)
        else:
            file.write(encode(data))
        file.flush()
        os.fsync(file.fileno())
    tmp.replace(path)


def append(path, line):
    with path.open("ab") as stream:
        stream.write(line)
        stream.flush()
        os.fsync(stream.fileno())


def lines(path):
    with path.open(encoding="utf8") as file:
        for line in file:
            if line.strip():
                yield json.loads(line)


def post_key(post):
    return post["site_id"], post["board_id"], post["document_id_raw"]


class LocalCheckpoints:
    def __init__(self, base):
        self.base = Path(base).resolve()
        self.path = self.base / "Checkpoint.json"

    def read(self):
        version = "yahoojpnews.local_checkpoint.v1"
        if not self.path.exists():
            return {"schema_version": version, "checkpoints": {}}
        data = json.loads(self.path.read_text(encoding="utf8"))
        if data["schema_version"] != version:
            raise ValueError("unsupported checkpoint")
        return data

    def save(self, cp):
        data = self.read()
        data["checkpoints"][cp.job_id] = cp.model_dump(mode="json")
        write(self.path, data)

    def load(self, job_id):
        jobs = self.read()["checkpoints"]
        value = (
            jobs.get(job_id)
            if job_id
            else max(jobs.values(), key=lambda x: x["updated_at"], default=None)
        )
        return Checkpoint.model_validate(value) if value else None

    def output(self, cp):
        return LocalOutput(
            self.base / "outputs" / cp.job_id / cp.active_run_id, cp.run_started_at or cp.updated_at
        )


class LocalOutput:
    def __init__(self, root, started):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        meta = root / "run-meta.json"
        if not meta.exists():
            write(meta, {"started_at": started})
        self.started = json.loads(meta.read_text())["started_at"]
        stamp = datetime.fromisoformat(self.started).astimezone(ZoneInfo("Asia/Seoul"))
        self.final = root / f"job_{stamp:%Y%m%d_%H%M%S}.jsonl"
        self.raw = root / "staging" / "posts.raw.jsonl"
        self.raw.parent.mkdir(exist_ok=True)
        if not self.raw.exists() and self.final.exists():
            shutil.copyfile(self.final, self.raw)
        self.raw.touch(exist_ok=True)
        self.failures = root / "failures.jsonl"
        self.failures.touch(exist_ok=True)

    def store(self, item):
        append(self.raw, encode(item))
        return [post_key(item)]

    def recover(self):
        return {post_key(item) for item in lines(self.raw)}

    def finalize(self):
        if not self.final.exists():
            write(self.final, self.raw)
        return [], {"storage_mode": "local", "path": str(self.final)}

    def report(self, report):
        write(self.root / "report.json", report)
