import os
from tempfile import TemporaryDirectory

from ..outputs.container import ContainerStore
from .cli import execute, main


def run(args):
    root = os.getenv("YAHOOJPNEWS_CRAWDIR")
    if root:
        return execute(args, ContainerStore(root))
    with TemporaryDirectory() as base:
        return execute(args, ContainerStore(base))


if __name__ == "__main__":
    raise SystemExit(main(container=True))
