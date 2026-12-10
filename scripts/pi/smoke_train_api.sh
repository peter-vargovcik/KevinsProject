#!/bin/bash
set -e
BASE=http://127.0.0.1:8088

curl -s -X POST "$BASE/api/train/cfg" -H "Content-Type: application/json" \
  -d '{"class_name":"frwrd","duration_s":5,"fps":2,"jpeg_quality":85}' \
  | python3 -c "import sys,json; d=json.load(sys.stdin); print('cfg', d.get('train_cfg')); print('err', d.get('error') or d.get('train_error'))"

curl -s -X POST "$BASE/api/train/preview/on" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); print('preview', d.get('train_preview'), 'err', d.get('error') or d.get('train_error'))"
sleep 1

curl -s -X POST "$BASE/api/train/burst/start" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); print('burst', d.get('train_burst'), d.get('train_burst_class'))"
sleep 6

curl -s "$BASE/api/state" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); print('after', d.get('train_burst'), d.get('train_counts'), 'saved', d.get('train_burst_saved'))"

curl -s -o /tmp/train_dataset.zip -w "zip_http=%{http_code} size=%{size_download}\n" "$BASE/api/train/dataset.zip"
python3 -c "import zipfile; z=zipfile.ZipFile('/tmp/train_dataset.zip'); print('members', len(z.namelist()), z.namelist()[:5])"

curl -s -X POST "$BASE/api/train/preview/off" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); print('preview_off', d.get('train_preview'))"

cd "$HOME/KevinsProject/models/teachable"
python3 -c "import zipfile; z=zipfile.ZipFile('/tmp/model_reupload.zip','w'); z.write('model.tflite','model.tflite'); z.write('labels.txt','labels.txt'); z.close()"
curl -s -X POST -F "file=@/tmp/model_reupload.zip" "$BASE/api/train/model/upload" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); m=d.get('train_model') or {}; print('upload', m.get('model_present'), m.get('labels'), m.get('unknown_labels'))"

echo SMOKE_OK
