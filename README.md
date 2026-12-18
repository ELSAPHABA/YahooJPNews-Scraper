# YahooJPNews-Scraper

Scrapling으로 Yahoo!ニュース의 공개 기사, 원댓글, 답글과 각각의 반응을 수집한다. 검색 결과 전체 순회와 직접 URL 입력을 지원한다. 기사마다 댓글과 답글을 포함한 JSON 객체를 한 줄로 저장한다.

## 로컬 설치

Python 3.11 이상을 사용한다. Windows PowerShell에서 다음과 같이 실행한다. 이미 가상환경을 만들었다면 첫 줄은 생략한다.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[test]"
python -m patchright install chromium
```

Linux에서는 브라우저 시스템 패키지 설치가 필요할 수 있다. 이 경우 `python -m patchright install --with-deps chromium`을 사용한다. 로컬 실행에는 DB나 인증 정보가 필요 없다. 가상환경을 활성화하지 않으면 아래 명령의 `yahoojpnews-scraper`를 `.\.venv\Scripts\python.exe -m yahoojpnews_scraper`로 바꿀 수 있다.

## 실행

```powershell
yahoojpnews-scraper run --source direct-post --url "https://news.yahoo.co.jp/articles/e2d026f7bd2d62bc19b9c81943a916527f89a343" --job-id sample
yahoojpnews-scraper run --source integrated-search --keyword "ウマ娘" --job-id uma
yahoojpnews-scraper export --job-id uma --format parquet
```

- 키워드 검색은 모든 결과의 상세 페이지를 방문하므로 오래 걸릴 수 있다. 한 번에 한 기사씩 처리한다. 기본 요청 대기 시간은 1초이며 `--download-delay`로 지정한다. 답글이 있는 댓글 페이지에서만 브라우저를 시작한다.
- 작업 ID를 생략하면 자동으로 생성한다. 새 관측은 새 ID로 실행한다. 직접 수집할 때 `--url`을 반복할 수 있다. 같은 출력 루트에서 여러 수집 프로세스를 동시에 실행하지 않는다.
- `--output-path` 기본값은 현재 폴더다. 모든 명령에서 같은 경로를 지정한다. 원본은 `outputs/<job_id>/<run_id>/job_YYYYMMDD_HHMMSS.jsonl`에 남는다. 파일명은 실행 시작 시각(KST) 기준이다. 같은 폴더의 `report.json`과 `failures.jsonl`로 결과를 확인한다.
- `export`는 작업의 모든 실행에서 확정된 JSONL만 읽고 `outputs/<job_id>/processed/`에 `posts`, `comments`, `summary`를 저장한다. 기본 형식은 `jsonl`이다. 원댓글은 깊이 0, 답글은 깊이 1이다. 기사 시각은 UTC와 일본 현지 날짜·시간으로 제공한다. 댓글 상대 시각은 원문을 유지한다.

### 중단과 재처리

Ctrl+C를 한 번 누르면 진행 중인 요청을 마무리한 뒤 중단한다. 접근 제한이나 인증 요구가 발생하면 수집을 멈춘다. `Retry-After`가 있으면 재개 전까지 기다린다.

```powershell
yahoojpnews-scraper resume --job-id uma
$run = Get-ChildItem ./outputs/uma -Directory -Filter 'run-*' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
yahoojpnews-scraper retry-parser-failures --failure-path "$($run.FullName)/failures.jsonl" --job-id uma-retry
```

중단된 작업은 `Checkpoint.json`과 `.crawl/`을 사용해 새 실행으로 이어간다. 신뢰할 수 있는 로컬 작업 상태만 사용한다. `completed`는 실행 종료를 뜻한다. 누락 여부는 `failure_count`, `unavailable_count`, `stored_count`, `search`를 함께 확인한다. 본문·반응·댓글 검증이 실패한 기사는 실패 기록에 남는다. 재처리는 별도 작업이며 `--existing-success-path`로 이미 성공한 JSONL 한 파일을 제외할 수 있다. 종료 코드는 완료 0, 중단·실행 오류 1, 입력 오류 2다.

## Docker

기본 진입점은 S3 호환 저장소와 PostgreSQL을 사용한다. `.env.example`을 참고해 로컬 `.env`의 접속 정보를 채운다. 컨테이너에서 접근할 수 있는 주소를 사용한다. 접속 정보는 커밋하지 않는다.

```powershell
docker build -t yahoojpnews-scraper:local .
docker run --rm --env-file .env -e YAHOOJPNEWS_CRAWDIR=/state -v yjp-state:/state yahoojpnews-scraper:local run --source integrated-search --keyword "ウマ娘" --job-id uma
docker run --rm --env-file .env -e YAHOOJPNEWS_CRAWDIR=/state -v yjp-state:/state yahoojpnews-scraper:local resume --job-id uma
docker run --rm --env-file .env -v "${PWD}:/data" yahoojpnews-scraper:local export --job-id uma --output-path /data --format parquet
```

수집 결과와 manifest는 `s3://<S3_BUCKET>/<S3_PREFIX>/<job_id>/<run_id>/`에 저장한다. 버킷은 미리 만들고 조회·조건부 쓰기 권한을 부여한다. PostgreSQL에는 `yahoojpnews_job_checkpoints` 테이블만 생성한다. 영속 볼륨 미지정 시 워커 종료 후 미업로드 파일과 요청 대기열은 사라지며 재개 시 업로드된 세그먼트와 작업 설정으로 재탐색한다. 컨테이너의 `export` 결과는 지정한 출력 경로에 쓰므로 호스트 경로를 마운트한다.

DB 없이 Docker 로컬 모드를 사용하려면 진입점을 바꾼다.

```powershell
docker run --rm -v "${PWD}:/data" --entrypoint yahoojpnews-scraper yahoojpnews-scraper:local run --source direct-post --url "https://news.yahoo.co.jp/articles/e2d026f7bd2d62bc19b9c81943a916527f89a343" --output-path /data
```

## Python API와 테스트

```python
from yahoojpnews_scraper import JobConfig, run_job

report = run_job(JobConfig(keyword="ウマ娘"), output_path=".")
print(report["job_id"], report["stored_count"], report["failure_count"])
```

`python -m pytest -q`로 외부 사이트 요청 없이 테스트한다. 컨테이너 저장 테스트는 `python -m pip install -e ".[test,s3,postgres]" "moto[s3]"`를 실행하고 별도 테스트 PostgreSQL의 `TEST_DATABASE_URL`을 설정하면 실행된다. 이 테스트는 해당 DB에 테이블과 테스트 작업을 생성한다.

[기능 명세](docs/YahooJPNews-Scraper_Function_Specification.md) · [쿼리](docs/API_Query.md) · [페이지 구조](docs/Page_Structure.md)
