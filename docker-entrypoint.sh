#!/bin/sh
set -eu
exec python -m yahoojpnews_scraper.adapters.container "$@"
