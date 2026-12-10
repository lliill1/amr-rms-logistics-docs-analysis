#!/usr/bin/env bash
set -euo pipefail
base=${1:?Usage: smoke-check.sh https://internal-host}
[[ $base == https://* ]] || { echo 'HTTPS required'; exit 1; }
base=${base%/}
check() {
    local expected=$1 url=$2 actual
    actual=$(curl --silent --show-error --max-time 10 --output /dev/null --write-out '%{http_code}' "$url")
    [[ $actual == "$expected" ]] || { echo "FAIL $url: $actual expected $expected"; return 1; }
    echo "OK $actual $url"
}
check 200 "$base/api/health"
check 401 "$base/api/documents"
check 404 "$base/api/docs"
check 404 "$base/api/openapi.json"
check 200 "$base/"
