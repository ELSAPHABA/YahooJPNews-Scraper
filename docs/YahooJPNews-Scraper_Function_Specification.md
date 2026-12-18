# YahooJPNews Scraper Function Specification

Yahoo!ニュース 키워드 검색 및 기사·댓글·답글 수집 기능명세서  
작성일 2026-12-18 · 대상 사이트 [Yahoo!ニュース](https://news.yahoo.co.jp/)

이 문서는 구현할 기능과 완료 기준을 정의한다. 실제 요청 및 페이지 이동 예시는 [쿼리 명세](API_Query.md), 초기 상태 필드와 DOM 선택자는 [페이지 구조](Page_Structure.md)를 따른다. 조사 당시의 건수는 회귀 테스트용 표본이다.

## 1. 프로젝트 개요

### 1.1. 목표와 수집 단위

키워드로 검색된 공개 기사마다 제목, 전체 본문, 게시 날짜·시간, 수정 시각, 기사 반응을 수집한다. 각 기사에 연결된 원댓글과 답글(덧글)의 본문, 표시 시각, 반응을 부모 관계와 함께 저장한다.

| 단위 | 식별 기준 | 완료 기준 |
|---|---|---|
| 작업 | `job_id` | 검색 범위와 각 기사 처리 결과를 대조할 수 있다. |
| 기사 | 작업 내 `contentId` | 페이지를 순서대로 조립하고 기사 반응 3종을 한 번만 기록한다. |
| 원댓글 | 기사 내 `commentId` | 전체 목록에서 읽고 원댓글별 답글 수를 대조한다. |
| 답글 | 기사 내 `commentId` | 펼친 원댓글 ID를 보존한다. 원댓글과 같은 반응 3종을 기록한다. |

### 1.2. 사용 형태와 범위

- CLI와 Python에서 같은 수집 함수를 사용한다. 키워드 전체 검색과 기사 URL 직접 수집을 지원한다.
- 기본 수집 엔진은 **Scrapling Spider**다. FMKorea-Scraper-Scrapling과 같은 방식으로 기사 한 건과 그 댓글 전체를 JSONL 한 줄에 저장한다. Polars는 확정된 JSONL을 읽는다.

| 실행 환경 | 결과 저장 (`output_mode`) | 작업 상태 (`job_checkpoint_mode`) |
|---|---|---|
| 로컬 기본값 | `local` · 로컬 JSONL | `local` · 출력 루트의 `Checkpoint.json` |
| 컨테이너 | `s3_compatible` · S3 호환 객체 저장소 | `postgres` · PostgreSQL 작업 체크포인트 |

로컬 수집과 분석은 DB 없이 실행한다. 컨테이너의 PostgreSQL에는 작업 재개에 필요한 상태만 저장한다. 기사·댓글·반응의 원본은 두 환경 모두 같은 JSONL 형식이다.

- 공개된 비로그인 화면만 읽는다. 로그인, 글 작성, 반응 투표, 유료·차단 콘텐츠 복원, 이미지·영상 파일 다운로드는 제외한다.
- 여기서 전체 수집은 검색 서비스가 노출한 범위를 뜻한다. 검색 결과를 모두 발견했어도 본문·댓글에 누락이 있으면 별도로 보고한다.

## 2. 주요 기능

### 2.1. 입력과 처리 순서

| 입력 | 검증 | 처리 |
|---|---|---|
| `--keyword` | 앞뒤 공백을 제거한 문자열이 비어 있지 않아야 한다. | 원문을 저장하고 요청별로 UTF-8 URL 인코딩을 한 번 적용한다. |
| `--url` | 일반 또는 전문가 기사 상세 URL 한 건 | 검색을 생략하고 첫 페이지부터 수집한다. |
| `--source` | `integrated-search` 또는 `direct-post` | 각각 `--keyword` 또는 `--url`과 함께 지정한다. |
| `--output-path` | 쓰기 가능한 로컬 기준 경로 | 기본값은 `.`이다. 이 경로 아래에 `outputs/`와 `Checkpoint.json`을 둔다. |

`run`은 검색어와 URL 중 정확히 하나를 받는다. 사용자 입력, 응답 링크, 리디렉션은 HTTPS와 호스트 `news.yahoo.co.jp`를 검증한다. 기사 링크는 `/articles/{id}` 또는 `/expert/articles/{id}`로 한정한다. 후속 페이지의 기사 ID와 답글 요청의 부모 ID가 원본과 다르면 연결을 중단한다.

1. 작업 ID와 실행 ID를 생성한다. 검색 결과의 기사 ID와 링크를 확인하고 같은 작업에서 이미 저장한 기사와 처리 중인 기사를 제외한다.
2. 기사별로 발견 순서를 보존하며 본문과 반응을 읽고, 원댓글 페이지별로 답글까지 펼친다.
3. 페이지 수, 원댓글 수, 부모별 답글 수, 전체 댓글 수를 검증하고 기사 단위로 저장한다.
4. 작업 보고서를 출력한다. 기사 페이지를 다시 요청하지 않고 확정된 결과 파일을 재가공할 수 있다.

### 2.2. Scrapling 요청 정책

| 단계 | 기본 처리 | 검증 |
|---|---|---|
| 검색·기사·댓글 HTML | Spider의 기본 HTTP 세션인 `FetcherSession`을 재사용한다. | HTTP 상태, 응답 형식, 페이지별 필수 키를 확인한다. |
| 추가 검색 | 같은 세션으로 `/api/public/search-feed`를 GET 요청한다. | JSON의 시작 위치와 요청 위치를 대조한다. |
| 답글 펼치기 | 답글이 있는 댓글 페이지에서만 지연 등록한 `AsyncStealthySession`을 열어 해당 버튼을 누르고 `/reply` 응답을 읽는다. | 클릭 전에 응답 대기를 등록한다. 같은 페이지의 여러 부모를 처리할 때 기사·부모·시작 위치로 응답을 구분한다. |

HTML에서 `window.__PRELOADED_STATE__` 할당문의 JSON만 파싱한다. 이하 이 객체를 `S`로 표기한다. 스크립트를 실행해 값을 추출하지 않는다. JSON 필드가 없으면 해당 페이지의 DOM과 대조하고 확인할 수 없는 값은 결측 처리한다. 브라우저에 다시 열린 댓글 목록은 위치가 바뀔 수 있어 원댓글 ID로 버튼을 다시 찾는다.

답글 요청에서 `UserToken` 헤더가 관찰됐다. 헤더 없는 직접 호출을 전제하지 않는다. 세션 토큰, 쿠키, 전체 초기 상태, 프로필·작성자 식별값은 저장하거나 로그에 출력하지 않는다.

### 2.3. 키워드 검색과 전체 순회

1. `GET /search?p={keyword}`에서 `S.search.contents[]`를 읽는다. 식별자와 링크가 없는 삽입 항목을 제외한다. 기사로 보이지만 ID와 링크가 맞지 않는 행은 오류로 남긴다.
2. `serviceId=news`와 `news_byl`, `expert`를 모두 보존한다. 응답의 `permalink`를 사용하고 같은 ID의 첫 발견 순서를 유지한다. 검색 제목의 강조 문자와 발췌문은 상세 본문에 넣지 않는다.
3. 첫 추가 요청은 `S.search.start`를 사용한다. 이후에는 `nextStart`를 사용한다. 검색어 파라미터는 추가 요청에서 `query`로 바뀐다. 검색 조건과 정렬을 순회 중 유지한다.
4. `isLimit=true` 또는 마지막 결과 범위 도달 시 멈춘다. 다음 위치가 있어도 제한을 우선한다. 초기 `isFeedLimit`도 확인한다. 정상 0건은 검색 성공, 총수 0, 유효 결과 0이 모두 확인된 경우다.
5. 총수 변화, 고유 기사 수 불일치, 남은 범위에서 빈 결과·위치 누락·반복·역행이 있으면 검색 상태를 `partial`로 기록한다. 이미 확보한 기사는 처리한다. 제한 응답 시에는 §2.7을 따른다.

표본 `ウマ娘`의 최초 배열 길이는 60이고 실제 기사는 50건이었다. 후속 요청은 51부터 651까지 13회였다. 마지막 44건까지 694개 ID를 확보했고 `nextStart=695`로 요청하지 않았다. 일반 기사 486건, 전문가 경로 208건이다.

### 2.4. 기사 본문·시각·반응

| 저장 필드 | 원천 | 처리 |
|---|---|---|
| `article_id`, `title` | `S.articleDetail.contentId`, `headline` | URL ID를 대조한다. 매체용 `articleId`와 구분한다. |
| `body` | `paragraphs[].head`, `textDetails[].paragraphItems[]` | 소제목과 표시 텍스트를 문서 순서로 조립한다. 문단과 줄바꿈을 보존한다. |
| `published_at`, `updated_at` | `createDateTime`, `updateDateTime` | 시간대가 있는 ISO 8601 값을 UTC로 저장한다. 검색 목록의 연도 없는 날짜로 보충하지 않는다. |
| `info_count`, `clear_count`, `newpov_count` | `S.articleReaction.articleReactions`의 `info`, `clear`, `newpov` | 각각 学びがある, わかりやすい, 新しい視点이다. |

- `currentPage`부터 `maxPage`까지 같은 기사 다음 링크를 순회한다. 1부터 마지막까지 누락 없이 이어져야 한다. `nextPageHead` 예고, 사진 설명, 관련 기사, 광고는 본문에서 제외한다. DOM 대조 범위는 `article#uamods`다.
- 본문 페이지마다 반복되는 반응은 합산하지 않는다. `isArticleReactionError`가 참이거나 필요한 수치가 없으면 해당 반응은 `null`로 남기고 사유를 기록한다. 명시적인 0만 0으로 저장한다. 댓글 반응에도 같은 원칙을 적용한다.
- 전문가 경로는 검색에서 확인했다. 상세 구조가 다른 경우 원래 링크와 ID를 보존하고 해석하지 못한 항목을 `partial`로 남긴다. 일반 기사 구조로 강제 변환하지 않는다.

### 2.5. 원댓글과 답글

**원댓글**은 `S.commentShort.commentUrl`에서 시작한다. 미리보기와 검색 화면의 댓글 수는 확인용이다. `commentGetStatus=success`를 확인한 뒤 `S.commentFull.userCommentList[]`를 읽고 같은 정렬의 `次へ` 링크를 따라간다. `commentParameter.commentPage`를 정수로 비교해 반복과 건너뛰기를 감지한다. 랭킹·요약은 제외한다. 별도 `commentatorComment`에 일반 목록과 대조할 수 없는 항목이 있으면 미확인으로 보고한다.

**답글**은 원댓글마다 `reply.totalResults`를 확인한다. 양수이면 해당 원댓글의 `li` 안에서 `返信`을 누른다. 초기 `reply.comments=[]`만으로 건너뛰지 않는다.

1. `/api/comment/properties/{propertyId}/articles/{article_id}/comments/{parent_id}/reply`의 JSON `comments[]`를 읽는다. 처음에는 `start=1&results=10&sort=recommendation`이 관찰됐다.
2. 다음 위치는 `startIndex + len(comments)`다. 중복 제거 전 길이를 사용한다. 남은 범위가 있으면 같은 부모의 `もっと見る`를 누르고 응답 위치를 검증한다.
3. 다음 위치가 `totalResults`를 넘으면 부모별 고유 답글 수를 대조한다. 남은 범위에서 버튼 소멸, 빈 배열, 같은 위치 반복, 신규 ID 없음이 발생하면 해당 부모를 미완료로 표시한다.

| 저장 필드 | 원댓글 | 답글 |
|---|---|---|
| `comment_id`, `body` | `commentId`, `text` | 동일 |
| `parent_comment_id` | `null` | 요청 경로의 원댓글 ID. `replyTo`는 별도 값으로 보존한다. |
| `expected_replies` | `reply.totalResults` | `null` |
| `post_date_raw`, `created_at` | `postDate` 원문과 확인 가능한 절대 시각 | 동일 |
| `empathy_count`, `insight_count`, `negative_count` | `empathyCount`(共感した), `insightCount`(なるほど), `negativeCount`(うーん) | 동일 |

`6時間前` 같은 상대 시각은 원문과 관측 시각만 남긴다. 정확한 작성 시각은 `null`이다. `isVisible`, `isBlocked`로 비공개를 확인한 내용은 복원하지 않는다. DOM에서 숨겨진 반응 버튼과 표시 버튼을 합산하지 않는다.

### 2.6. 건수 대조와 완료 판정

| 대조 대상 | 사이트 표시값 | 실제 저장값 |
|---|---|---|
| 본문 | `maxPage` | 연속으로 확보한 고유 페이지 수 |
| 원댓글 | `parentOnlyCommentTotalCount` | 부모 키가 `null`인 고유 댓글 수 |
| 부모별 답글 | 원댓글 `reply.totalResults`와 답글 응답 `totalResults` | 같은 부모 키를 가진 고유 답글 수 |
| 댓글 전체 | `parentAndReplyCommentTotalCount` | 해당 기사의 원댓글 수 + 답글 수 |

표시 전체 90건에서 원댓글 75건을 뺀 15건은 예상 답글 수다. 수집 실적은 저장된 기사별 `comments` 배열에서 고유 ID로 계산한다. 합계가 맞아도 부모별 누락이 있으면 미완료다.

- `pending`은 발견 후 처리 전, `complete`는 필수 본문·게시 시각·반응과 모든 범위 대조가 끝난 상태다. 정상적인 댓글 0건도 포함한다.
- `partial`은 일부 누락, 관측 중 총수 변동, 구조 불일치 또는 조회 실패다. `unavailable`은 기사 삭제·비공개가 명확한 경우다.
- 댓글 영역은 `open`, `disabled`, `unknown`으로 구분한다. 명시적으로 댓글 기능이 비활성화된 경우 수집 범위에서 제외하고 예상 건수는 `null`로 둔다. 단순히 링크가 없거나 접근이 제한된 경우는 `unknown`으로 남기고 완전 수집으로 표시하지 않는다.

### 2.7. 기사 단위 JSONL 저장

`job_id`는 검색 조건을 포함하는 작업을, `run_id`는 해당 작업의 한 번의 실행을 식별한다. 재개하면 같은 `job_id`에 새 `run_id`를 만든다. 이전 실행 결과를 덮어쓰거나 기존 최종 파일에 이어 쓰지 않는다.

#### 로컬 기본 경로

```text
<base_output_path>/
  Checkpoint.json
  outputs/<job_id>/<run_id>/
    run-meta.json
    staging/posts.raw.jsonl
    job_YYYYMMDD_HHMMSS.jsonl
    failures.jsonl
    report.json
```

- `run-meta.json`에 실행 시작 시각을 기록한다. 최종 파일명은 시작 시각을 `Asia/Seoul`로 변환해 한 번 정한다. 기사 게시일의 분석 기준은 `Asia/Tokyo`다.
- 검증된 기사 한 건을 UTF-8 JSON 한 줄로 직렬화한다. 줄바꿈은 문자열 안에서 이스케이프한다. 실행별 쓰기 잠금 안에서 `staging/posts.raw.jsonl`에 추가하고 `flush`와 `fsync`가 성공한 뒤에만 완료 키를 갱신한다.
- 실행 종료 시 임시 파일에 결과를 쓰고 원자적으로 교체해 최종 JSONL 하나를 확정한다. 정상 0건이면 빈 파일을 만든다. 제어 가능한 중단에서도 저장된 기사까지 확정한다. 강제 종료 시에는 §2.8에 따라 복구한다.
- `failures.jsonl`은 실패 한 건당 한 줄, `report.json`은 실행 요약 한 건이다. 두 파일과 staging은 분석 입력에서 제외한다.

#### 원본 레코드 계약

FMKorea의 중복 키 `(site_id, board_id, document_id_raw)`를 사용한다. Yahoo에는 게시판이 없어 `board_id`를 `news`로 고정하고 실제 서비스 구분은 `service_id`에 둔다. 검색어, URL 경로, 실행 ID가 달라도 같은 작업의 같은 `contentId`는 한 번만 확정한다. 다른 작업에서 재수집한 관측값은 별도로 보존한다.

| JSON 경로 | 값과 제약 |
|---|---|
| `schema_version`, `site_id`, `board_id` | `yahoojpnews.post.v1`, `yahoojpnews`, `news` |
| `job_id`, `run_id`, `keyword`, `source_order` | 작업과 실행 ID, 검색어(직접 입력이면 null), 최초 발견 순서 |
| `document_id_raw`, `canonical_url`, `service_id` | §2.4의 `article_id`를 문자열로 저장한다. 일반·전문가 원본 링크와 서비스 구분을 보존한다. |
| `title`, `content.text` | 제목과 페이지 순서로 합친 본문 |
| `created_at`, `updated_at`, `scraped_at` | 각각 §2.4의 게시 시각, 수정 시각, 관측 시각이다. 절대 시각은 UTC ISO 8601 문자열이다. |
| `reactions` | `info_count`, `clear_count`, `newpov_count`를 가진 객체 |
| `comment_status`, `comment_count`, `comments` | 댓글 상태, 표시 전체 건수, 원댓글과 답글을 합친 배열. 비활성은 `disabled`, `null`, `[]`로, 정상 0건은 `open`, `0`, `[]`로 구분한다. |
| `comments[].comment_id_raw`, `parent_comment_id_raw`, `depth` | 댓글 ID, 부모 원댓글 ID, 깊이. 원댓글은 부모 null과 깊이 0, 답글은 부모 ID와 깊이 1이다. |
| `comments[].content`, `source_order`, `expected_replies`, `reply_to` | 댓글 본문, 같은 수준의 표시 순서, 원댓글의 표시 답글 수, 원본 `replyTo` 값 |
| `comments[].created_at_raw`, `created_at`, `scraped_at` | `postDate` 원문, 확인된 절대 시각 또는 null, 관측 시각 |
| `comments[].reactions` | `empathy_count`, `insight_count`, `negative_count`를 가진 객체 |

기사와 댓글의 반응 종류는 Yahoo 원래 의미로 유지한다. 숫자형 게시물 ID나 찬반 점수를 합성하지 않는다. ID는 문자열, 건수는 0 이상의 정수 또는 null이다. 누락 필드도 명시적으로 null을 쓴다. 같은 기사 안에서 `comment_id_raw`는 유일해야 하며 답글은 실제로 존재하는 깊이 0의 부모만 참조한다. 같은 ID가 다른 부모에 연결되면 충돌로 기록한다.

#### 컨테이너 저장

- 필수 환경변수는 `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `DATABASE_URL`이다. `S3_PREFIX` 기본값은 `yahoojpnews`, `S3_REGION`은 선택값이다. 필수 설정이 빠지면 수집 전에 종료한다.
- 객체 경로는 `<S3_PREFIX>/<job_id>/<run_id>/`다. 로컬 staging에 쓴 뒤 기본 100건, 8 MiB, 30초 중 먼저 도달한 조건에서 `segments/posts/part-000001.jsonl`부터 순차적으로 업로드한다. 업로드가 확인된 세그먼트의 키만 저장 완료로 처리한다.
- 종료 시 잔여 세그먼트를 모두 올리고 최종 `job_YYYYMMDD_HHMMSS.jsonl`, `failures.jsonl`, `manifest.json`, `report.json`을 기록한다. manifest에는 최종 객체 키, 실패 객체 키, 레코드 수, 바이트 수와 세그먼트 목록을 남긴다. 같은 키에 다른 내용이 있으면 덮어쓰지 않고 중단한다.

### 2.8. 작업 체크포인트와 재개

로컬과 PostgreSQL은 동일한 작업 상태를 직렬화한다. 기본 로컬 파일은 `<base_output_path>/Checkpoint.json`이다. 최상위 `schema_version`은 `yahoojpnews.local_checkpoint.v1`이고 `checkpoints[job_id]`에 개별 작업 상태를 둔다. 다른 작업의 항목을 보존하며 임시 파일 동기화 후 원자적으로 교체한다.

컨테이너에서는 `DATABASE_URL`로 접속해 다음 한 테이블에 저장한다. FMKorea와 같은 열 구성에 프로젝트별 테이블명을 사용한다.

```sql
CREATE TABLE IF NOT EXISTS yahoojpnews_job_checkpoints (
    job_id TEXT PRIMARY KEY,
    updated_at TIMESTAMPTZ NOT NULL,
    payload JSONB NOT NULL
);
```

`job_id` 충돌 시 `updated_at`, `payload`를 함께 갱신한다. 값은 psycopg 매개변수로 바인딩한다. 파일의 개별 작업 객체와 DB의 `payload`는 다음 계약을 공유한다.

| 필드 | 내용 |
|---|---|
| `schema_version`, `job_id`, `updated_at` | `yahoojpnews.checkpoint.v1`, 작업 ID, 마지막 갱신 시각 |
| `status`, `reason` | `running`, `stopped`, `completed`. 중단일 때만 `blocked`, `manual_stop`, `error`, `timeout`, `lease_expired` 중 하나를 기록한다. |
| `job_config` | 재실행에 필요한 입력과 저장 모드. DB 접속 문자열, 인증 키, 토큰, 쿠키는 제외하고 실행 환경에서 다시 읽는다. |
| `completed_keys` | 저장이 확정된 기사 키의 중복 없는 배열. 예시 키는 `["yahoojpnews","news","e2d026f7bd2d62bc19b9c81943a916527f89a343"]`이다. |
| `active_run_id`, `staging_ref` | 복구할 실행과 임시 저장 위치. 결과·보고서 확정 후 null로 초기화한다. |
| `crawl_state_ref` | 사용 가능한 Scrapling `crawldir` 경로. Spider의 요청 대기열과 애플리케이션의 저장 완료 목록을 구분한다. |

1. 실행 시작, 저장 확정에 따른 진행 상태 갱신, 중단, 종료 시 체크포인트를 저장한다. Spider 상태의 기본 체크포인트 간격은 300초다.
2. `resume --job-id`로 작업을 선택한다. ID가 없으면 `updated_at` 기준 최신 항목을 읽는다. 항목이 없거나 이미 `completed`이면 오류를 반환한다.
3. 이전 실행이 남아 있으면 로컬 staging의 유효한 행 또는 S3의 업로드 완료 세그먼트에서 키를 복구한다. 남은 staging은 업로드 성공 후 반영한다. 손상된 행을 성공으로 간주하지 않는다. 이전 실행의 결과를 먼저 확정한 뒤 새 실행을 연다.
4. 동일한 Spider 상태가 있으면 대기 요청을 복구한다. 컨테이너에서 상태와 미업로드 파일을 유지하려면 `YAHOOJPNEWS_CRAWDIR`에 영속 볼륨 경로를 지정한다. 상태가 없으면 원래 검색 첫 페이지 또는 직접 URL부터 재탐색하며 `completed_keys`를 건너뛴다. 미확정 기사는 본문 1쪽부터 재검증한다.
5. 저장 또는 체크포인트 기록 실패 시 성공을 보고하지 않는다. 강제 종료로 보고서가 없는 경우에도 복구 대상 실행과 이미 확정된 파일을 보존한다.

### 2.9. 실패 기록과 보고서

- 일시적 연결 오류와 5xx는 요청 간격을 늘리며 제한된 횟수만 재시도한다. 429는 중단하고 `Retry-After`가 있으면 보고한다. 인증 요구, 접근 거부, CAPTCHA는 중단 사유다.
- `failures.jsonl`에는 `job_id`, `stage`, `reason`, `retryable`, `url`, `post_key`, `safe_message`, `details`, `created_at`을 기록한다. 기사 파싱 실패는 `stage=post`로 통일하고 세부 단계(`article`, `comments`, `replies`), 페이지·시작 위치, 부모 ID와 기대·실측 건수는 `details`에 둔다. 응답 본문과 인증 정보는 제외한다.
- `partial` 기사는 실패로 기록하고 완료 키에 넣지 않는다. 명확한 삭제·비공개는 `unavailable_count`로 구분한다. `retry-parser-failures`는 재시도 가능한 `post` 실패의 기사 URL을 중복 제거해 별도 작업으로 재수집한다. `--existing-success-path`가 주어지면 기존 성공 키를 제외한다.
- `report.json`은 `job_id`, 실행 시작·종료 시각, `status`, `collected_count`, `stored_count`, `failure_count`, `unavailable_count`, `output_refs`를 담는다. `stored_count`는 이번 실행에서 새로 확정한 기사 수다. 최초·최종 검색 총수, 고유 기사 수, 원댓글·답글 실측 수와 누락 사유를 함께 보고한다.
- `completed`는 실행이 끝났음을 뜻한다. 검색 범위와 §2.6의 건수 대조까지 성공해야 전체 수집이 완료된 것이다. 중단된 작업은 `resume`, 종료 후 남은 파싱 실패는 `retry-parser-failures`로 처리한다.

### 2.10. Polars 정규화

한 작업의 모든 실행에서 확정된 `outputs/<job_id>/*/job_*.jsonl`만 읽는다. S3에서는 각 `manifest.json`의 `final_object_key`만 사용한다. staging, 세그먼트, 실패 기록, 다른 작업의 재시도 결과를 함께 읽지 않는다. 원본 JSONL은 변경하지 않는다.

| 분석 결과 | 단위와 처리 |
|---|---|
| `posts` | 기사 한 행. `document_id_raw`를 `post_id`로 매핑하고 `content.text`, 기사 반응 3종, 게시·수정 시각, 검색어, 원본 URL과 작업 정보를 유지한다. |
| `comments` | `comments[]`를 펼쳐 원댓글과 답글을 각각 한 행으로 만든다. `comment_id_raw`, `parent_comment_id_raw`를 `comment_id`, `parent_comment_id`로 매핑하고 깊이, 본문, 반응 3종, 원문 시각을 보존한다. |
| `summary` | 댓글을 기사별로 먼저 집계한 뒤 기사에 한 번만 왼쪽 조인한다. 원댓글과 답글 수를 분리하고 기사 반응을 반복 합산하지 않는다. |

ID와 텍스트는 String, 건수와 깊이는 Int64, 절대 시각은 UTC Datetime으로 지정한다. 게시 시각은 `Asia/Tokyo`로 변환한 뒤 현지 날짜와 시간을 나눈다. 명시적 스키마를 적용해 전체가 null인 컬럼과 빈 배열도 같은 타입을 유지한다. 여러 실행에서 같은 기사 키가 중복되면 집계 전 원인을 보고한다.

다음은 Polars 1.44.2에서 검증한 핵심 필드 예제다. `paths`는 한 작업의 확정 파일을 가리키는 로컬 `Path` 목록이다. S3 입력은 manifest가 가리키는 최종 객체를 내려받아 같은 절차로 처리한다. 나머지 필드도 위 매핑을 적용한다.

```python
import polars as pl

keys = ["job_id", "site_id", "board_id", "post_id"]
schema = {
    "job_id": pl.String, "site_id": pl.String, "board_id": pl.String,
    "document_id_raw": pl.String, "created_at": pl.String, "comment_status": pl.String,
    "reactions": pl.Struct({k: pl.Int64 for k in ("info_count", "clear_count", "newpov_count")}),
    "comments": pl.List(pl.Struct({
        "comment_id_raw": pl.String, "parent_comment_id_raw": pl.String,
        "depth": pl.Int64, "content": pl.String,
        "reactions": pl.Struct({k: pl.Int64 for k in
                                ("empathy_count", "insight_count", "negative_count")}),
    })),
}
frames = [pl.read_ndjson(path, schema=schema) for path in paths if path.stat().st_size]
raw = pl.concat(frames) if frames else pl.DataFrame(schema=schema)
raw = raw.rename({"document_id_raw": "post_id"})
if raw.select(keys).is_duplicated().any():
    raise ValueError("중복 기사 키")

jst = pl.col("created_at").str.to_datetime(format="%+", time_zone="UTC").dt.convert_time_zone("Asia/Tokyo")
posts = raw.drop("comments").unnest("reactions").with_columns(
    jst.dt.date().alias("published_date_jst"),
    jst.dt.time().alias("published_time_jst"),
)
comments = (
    raw.select(*keys, "comments").explode("comments", empty_as_null=False)
    .filter(pl.col("comments").is_not_null()).unnest("comments").unnest("reactions")
    .rename({"comment_id_raw": "comment_id", "parent_comment_id_raw": "parent_comment_id"})
)
counts = comments.group_by(keys).agg(
    (pl.col("depth") == 0).sum().cast(pl.Int64).alias("parent_count"),
    (pl.col("depth") == 1).sum().cast(pl.Int64).alias("reply_count"),
)
summary = posts.join(counts, on=keys, how="left", validate="1:1").with_columns(
    pl.when(pl.col("comment_status") == "open")
    .then(pl.col("parent_count", "reply_count").fill_null(0))
    .otherwise(None).name.keep()
)
```

기본 분석 출력은 `outputs/<job_id>/processed/`의 `posts.jsonl`, `comments.jsonl`, `summary.jsonl`이다. 대용량 분석에는 같은 컬럼을 Parquet로 저장할 수 있다. 원본 실행 파일과 분석용 출력 경로를 분리한다.

## 3. 기술 스택

| 구성 | 역할 |
|---|---|
| Python 3.11 이상, Pydantic v2, python-dotenv | 실행 설정, 데이터 검증, 환경변수 로드 |
| `scrapling[fetchers]` | Spider, HTTP 세션, 필요한 페이지의 브라우저 처리 |
| `json`, `pathlib`, `os` | 로컬 JSONL과 체크포인트 파일 관리 |
| `boto3`, `psycopg[binary]` | 컨테이너의 S3 호환 저장과 PostgreSQL 체크포인트용 선택 의존성 |
| `polars` | 원본 JSONL 정규화, 집계 및 내보내기 |

## 4. 디렉터리 구조

구현 시 FMKorea와 같은 책임별 구성을 따른다. 산출물 경로는 §2.7을 참조한다.

```text
YahooJPNews-Scraper/
  docs/
    API_Query.md
    Page_Structure.md
    YahooJPNews-Scraper_Function_Specification.md
  src/yahoojpnews_scraper/
    adapters/       # CLI, 컨테이너 입력
    application/    # 작업 실행, 재개, 보고
    models/         # 기사, 댓글, 실패, 체크포인트
    spider.py       # Scrapling 세션과 순회
    parser.py       # HTML·JSON 필드 추출
    outputs/        # 로컬, S3 호환 저장, PostgreSQL 체크포인트
    processor.py    # Polars 정규화와 집계
  tests/            # 최소 응답 표본과 회귀 테스트
```

## 5. 실행 형태

아래 명령은 구현 후의 사용 예다. `--output-path`는 실행과 재개에서 같은 기준 경로를 사용한다.

```powershell
yahoojpnews-scraper run --source integrated-search --keyword "ウマ娘" --job-id uma --output-path .
yahoojpnews-scraper run --source direct-post --url "https://news.yahoo.co.jp/articles/e2d026f7bd2d62bc19b9c81943a916527f89a343"
yahoojpnews-scraper resume --job-id uma --output-path .
yahoojpnews-scraper retry-parser-failures --failure-path "./outputs/uma/<run_id>/failures.jsonl" --output-path .
yahoojpnews-scraper export --job-id uma --output-path . --format jsonl
```

수집·재개·재처리는 각각 Python의 `run_job`, `resume_job`, `retry_parser_failures`와 같은 로직을 호출한다. `export`는 YahooJPNews 분석용 명령으로 `jsonl`과 `parquet`을 지원한다. CLI는 보고서 또는 출력 파일 목록을 JSON으로 출력한다. 종료 코드는 실행 완료 0, 중단·실행 오류 1, 잘못된 입력 2다.

## 6. 테스트 및 인수 기준

최소 HTML·JSON 표본과 임시 로컬 출력 경로로 검증한다. 컨테이너 저장은 S3 호환 저장소와 PostgreSQL을 사용한 통합 테스트로 분리한다. 운영 중 바뀌는 기사 수나 반응 수를 실시간 테스트의 고정 기대값으로 사용하지 않는다.

| 구분 | 통과 기준 |
|---|---|
| 검색 | 초기 삽입 행 10개를 제외하고 50 + 12 × 50 + 44 = 694건을 얻는다. 전문가 경로 208건을 포함한다. |
| 본문 | 2쪽 기사에서 1쪽과 2쪽의 소제목을 순서대로 한 번씩 기록한다. 게시 `09:50Z`는 JST `18:50`이며 수정 시각과 구분된다. 기사 반응 36·93·48은 2배가 되지 않는다. |
| 원댓글 | 원댓글 75건, 전체 90건인 가상 목록에서 원댓글 8쪽을 요청한다. 답글이 14건만 저장되면 미완료로 판정한다. |
| 답글 | 35건 표본의 시작 위치는 1, 11, 21, 31이다. 10·10·10·5건이 같은 부모에 연결되고 다른 부모의 더보기는 누르지 않는다. |
| 결측·오류 | 상대 시각, 명시된 반응 0, 누락 반응, 댓글 비활성, 정상 0건, HTTP 429, 반복 페이지를 구분한다. |
| 로컬 저장·재개 | DB 설정 없이 실행한다. 기사 한 건이 한 줄로 저장된다. staging 동기화 직후 중단해도 이전 결과를 복구하고 새 실행에 같은 기사를 중복 저장하지 않는다. |
| S3·PostgreSQL | 세그먼트 업로드 실패 시 해당 키가 완료 목록에 들어가지 않는다. 업로드 직후 체크포인트 저장에 실패해도 재개 시 세그먼트에서 키를 복구한다. 같은 작업의 체크포인트는 한 행이다. |
| 실패 재처리 | 다른 기사 부모 참조를 거부한다. 재시도 가능한 기사 파싱 실패만 선택하며 기존 성공 키와 삭제 기사는 제외한다. |
| 가공 | 기사 1건에 원댓글 2건과 답글 3건이 있으면 출력 행 수는 각각 기사 1, 댓글 5, 집계 1이다. 빈 작업과 댓글 없는 기사도 같은 컬럼 타입을 유지한다. |

## 7. 추가 검증 범위

전문가 기사 상세 구조, 별도 해설자 댓글과 일반 댓글의 중복 여부, 유료·영상 기사 표시 방식은 추가 표본이 필요하다. 미확인 형식의 URL과 사유를 보고서에 남긴다. 분산 큐, 기사·댓글 전용 관계형 DB, 예약 실행, 외부 알림은 이번 구현 범위에서 제외한다.
