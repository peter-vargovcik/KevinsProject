#!/bin/bash
set -e
BASE=http://127.0.0.1:8088
sudo systemctl restart sonar-debug
for i in 1 2 3 4 5 6 7 8 9 10; do
  if curl -sf "$BASE/api/health" >/dev/null; then
    break
  fi
  sleep 1
done
curl -sf "$BASE/api/health"
echo

curl -s -X POST "$BASE/api/train/cfg" -H "Content-Type: application/json" \
  -d '{"class_name":"frwrd","duration_s":3,"fps":2}' >/dev/null
curl -s -X POST "$BASE/api/train/preview/on" >/dev/null
sleep 1
curl -s -X POST "$BASE/api/train/burst/start" >/dev/null
sleep 4

curl -s -o /tmp/frwrd.zip -w "frwrd=%{http_code}:%{size_download}\n" "$BASE/api/train/dataset/frwrd.zip"
curl -s -o /tmp/rvrs.zip -w "rvrs=%{http_code}:%{size_download}\n" "$BASE/api/train/dataset/rvrs.zip"
curl -s -o /tmp/all.zip -w "all=%{http_code}:%{size_download}\n" "$BASE/api/train/dataset.zip"

python3 - <<'PY'
import zipfile
z = zipfile.ZipFile("/tmp/frwrd.zip")
print("frwrd_members", len(z.namelist()), z.namelist()[:2])
PY

curl -s -X POST "$BASE/api/train/preview/off" >/dev/null
curl -s -X POST "$BASE/api/train/clear" -H "Content-Type: application/json" -d '{"all":true}' >/dev/null
echo DOWNLOADS_OK
