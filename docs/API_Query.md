# Yahoo!ニュース 수집 쿼리 명세

2026-12-18 KST에 agent-browser로 비로그인 PC 화면을 조사했다. 아래는 화면이 사용한 읽기 요청이며 공개 API의 안정성을 보장하지 않는다. 기준 호스트는 `https://news.yahoo.co.jp`다. HTML의 초기 상태를 `S`로 표기한다. 필드 및 DOM 추출법은 [페이지 구조](Page_Structure.md)를 참조한다.

## 1. 키워드 검색

[검색 표본](https://news.yahoo.co.jp/search?p=%E3%82%A6%E3%83%9E%E5%A8%98)에서 첫 화면과 `もっと見る` 클릭 후 요청을 확인했다.

```http
GET /search?p=%E3%82%A6%E3%83%9E%E5%A8%98
GET /api/public/search-feed?start=51&query=%E3%82%A6%E3%83%9E%E5%A8%98&categories=&qrw=true&results=50&ei=utf-8&source=other
```

| 항목 | 관찰값과 사용법 |
|---|---|
| 검색어 | HTML은 `p`, 추가 JSON은 `query`. 원문 `ウマ娘`를 UTF-8로 한 번만 URL 인코딩한다. |
| 시작 위치 | 1부터 센다. 첫 HTML의 `S.search.startIndex=1`, 다음 요청 위치는 `S.search.start=51`이다. |
| 요청 크기 | `results=50`은 화면이 요청한 값이다. 상한은 미확인이다. |
| 기타 조건 | 분류 미선택 시 `categories=`, `qrw=true`, `ei=utf-8`, `source=other`였다. 필수 여부는 미확인이다. 조건을 바꾸면 해당 화면의 요청값을 따른다. |

1. HTML에서 `S.search.contents`를 읽는다. 표본은 `totalResults=694`, `itemsPerPage=50`이었다. 배열 60개 중 10개는 기사 식별자가 없는 항목이었다. **배열 길이를 다음 시작 위치에 더하지 않는다.**
2. 추가 응답은 HTTP 200 JSON이다. 루트에 `startIndex=51`, `itemsPerPage=50`, `contents` 50개, `totalResults=694`, `isLimit=false`, `nextStart=101`이 있었다. 다음 요청의 `start`만 `nextStart`로 교체한다.
3. 각 묶음에서 일반 기사와 전문가 기사의 `permalink`를 보존하고 `contentId`로 중복을 제거한다. 초기 `isError`, `isFeedLimit`과 각 응답의 `isLimit`을 확인한다.

### 전체 순회 검증 결과

초기 HTML 1회와 추가 GET 13회(모두 HTTP 200)로 694건을 읽었다. 모든 묶음에서 `totalResults=694`가 유지됐다.

| 구간 | 시작 위치 | 반환 기사 수 | 다음 위치 | `isLimit` |
|---|---|---:|---|---|
| 초기 HTML | 1 | 50 | `start=51` | false |
| 추가 1~12회 | 51, 101, 151, 201, 251, 301, 351, 401, 451, 501, 551, 601 | 각 50 | 각 `nextStart=startIndex+50` | false |
| 추가 13회 | 651 | 44 | `nextStart=695` | true |

마지막 요청도 `results=50`이었고 응답의 `itemsPerPage`와 `contents.length`는 모두 44였다. **마지막 응답에도 다음 위치가 있다.** `isLimit=true`이면 추가 요청을 멈춘다. 표본에서는 `651 + 44 - 1 = 694`로 마지막 순번이 총수와 같았고 더보기 버튼도 사라졌다. 695로 요청하지 않았다.

총수와 고유 ID 수를 대조해 완료 여부를 판정한다. 예상 범위가 남았는데 제한에 도달하거나 빈 응답, 다음 위치 누락·역행·반복이 발생하면 미완료로 기록한다. 수집 중 총수가 변하면 처음과 마지막 값을 함께 남긴다.

## 2. 기사와 반응

[지정 기사](https://news.yahoo.co.jp/articles/e2d026f7bd2d62bc19b9c81943a916527f89a343)는 검색과 독립적으로 조사한 예시다. 아래 `{id}`는 URL 끝의 `e2d026f7bd2d62bc19b9c81943a916527f89a343`으로, `S.articleDetail.contentId`와 같다. 매체용 `articleId`와 다르다.

| GET 경로 | 응답 및 처리 |
|---|---|
| `/articles/{id}` | HTML. `S.articleDetail`에서 제목, 시각, 첫 본문과 페이지 수를 읽는다. `S.articleReaction.articleReactions`에서 기사 반응을 한 번 읽는다. |
| `/articles/{id}?page=2` | [두 번째 본문](https://news.yahoo.co.jp/articles/e2d026f7bd2d62bc19b9c81943a916527f89a343?page=2). 동일 ID, `currentPage=2`, `maxPage=2` 확인. 페이지 순으로 본문만 이어 붙인다. |
| `/api/public/comment-count/properties/news_user/articles/{id}` | 검색 화면의 보조 요청. 다른 검색 기사에서 HTTP 200 JSON `{"count":0}` 확인. 이 값만으로 댓글 순회를 생략하지 않는다. |

본문은 `currentPage`가 `maxPage`에 도달할 때까지 같은 기사의 다음 링크를 따른다. 페이지 번호가 반복되거나 ID가 바뀌면 병합을 중단하고 누락 페이지를 남긴다. 기사 반응과 댓글 수는 페이지별로 합산하지 않는다.

## 3. 원댓글

기사의 `S.commentShort.commentUrl`을 기준 호스트에 결합한다. 기사 화면의 댓글 미리보기는 일부만 제공한다.

```http
GET /articles/{id}/comments
GET /articles/{id}/comments?page=2
```

- [첫 페이지](https://news.yahoo.co.jp/articles/e2d026f7bd2d62bc19b9c81943a916527f89a343/comments)와 [2페이지](https://news.yahoo.co.jp/articles/e2d026f7bd2d62bc19b9c81943a916527f89a343/comments?page=2) 모두 HTML이다. `S.commentParameter.commentPage`는 문자열 `"1"`, `"2"`였고 `S.commentFull.userCommentList`는 각각 10개였다.
- `S.commentFull.commentGetStatus`가 `success`인지 확인한다. 같은 경로의 `次へ` 링크를 따라 마지막까지 이동한다. 표본의 `S.commentParameter.paginationUrl`은 `/articles/{id}/comments?page=`이다. 최신순 링크 `?order=newer`도 있었으나 이번 검증은 기본 정렬로 진행했다. 순회 중 정렬을 유지한다.
- 원댓글 수 `S.commentFull.parentOnlyCommentTotalCount=75` 기준으로 8페이지가 예상되며 8페이지 링크도 확인했다. `S.commentArticle.parentAndReplyCommentTotalCount=90`에는 답글도 포함된다. 두 수의 차이 15는 답글 대조용이며 실제 수집 결과와 별도로 보관한다.

## 4. 답글

원댓글의 `reply.totalResults > 0`이면 해당 `返信` 버튼을 펼친다. 초기 `reply.comments=[]`는 로딩 전에도 나타난다. 원댓글의 `propertyId`, `commentArticleId`, `commentId`를 순서대로 경로에 사용한다.

```http
GET /api/comment/properties/news_user/articles/{id}/comments/{parentCommentId}/reply?start=1&results=10&sort=recommendation
```

- 요청에 `UserToken` 헤더가 있었다. 비로그인 브라우저에서 일어난 요청의 응답을 읽는다. 헤더 없는 직접 호출 가능 여부는 미확인이다. 토큰과 쿠키는 로그나 결과물에 저장하지 않는다.
- 원댓글 `722596a0-7111-42b6-9883-de436700eb98`의 HTTP 200 JSON은 `totalResults=5`, `startIndex=1`, `itemPerPage=5`, `comments` 5개였다. 검색의 `itemsPerPage`와 철자가 다르다. 2페이지의 답글 1건인 스레드에서도 HTTP 200을 확인했다.
- 각 `comments[]`에 요청 경로의 부모 ID를 연결한다. `replyTo`는 별도 보존하며 부모 키로 가정하지 않는다. 원댓글마다 고유 답글 수를 `totalResults`와 비교한다.

### 답글 10건 초과 검증 결과

검색 화면의 댓글 랭킹에서 [추가 표본 기사 댓글](https://news.yahoo.co.jp/articles/c9d61aa562ca5739c2afef6d519cad93da1c03e8/comments)을 열었다. 아래는 원댓글 `8961b383-3469-4ddf-a544-105d1b073143`의 답글 35건을 끝까지 펼친 결과다. 네 요청 모두 같은 `/reply` 경로에 `results=10&sort=recommendation`을 유지했고 HTTP 200을 반환했다.

| 요청 `start` | 응답 `startIndex` | `itemPerPage` | `comments.length` | 누적 고유 ID | 남은 건수 |
|---:|---:|---:|---:|---:|---:|
| 1 | 1 | 10 | 10 | 10 | 25 |
| 11 | 11 | 10 | 10 | 20 | 15 |
| 21 | 21 | 10 | 10 | 30 | 5 |
| 31 | 31 | 5 | 5 | 35 | 0 |

응답에는 `nextStart`가 없었다. 다음 위치는 **`startIndex + comments.length`** 로 계산한다. 중복 제거 전의 반환 길이를 쓴다. 이 값이 `totalResults`를 넘으면 종료하고 해당 부모의 고유 답글 수를 대조한다. 마지막 응답에서는 `31 + 5 = 36 > 35`였고 추가 버튼이 사라졌다. 남은 범위가 있는데 버튼이 사라지거나, 빈 배열·시작 위치 반복·신규 ID 없는 응답이 오면 해당 부모를 미완료로 기록한다.

## 5. 수집 결과 검증

기사, 원댓글, 답글의 진행 위치를 따로 기록한다. HTTP 오류, 로그인 안내, 삭제·비공개 화면, 상태 누락과 정상 0건을 구분한다. 제한 응답에서는 순회를 멈추고 재시도 가능 시각을 따른다. 본문 페이지 수, 고유 원댓글 수, 부모별 고유 답글 수와 전체 합계를 대조한다. 수집 중 게시·삭제나 정렬 변경으로 합계가 다를 수 있으므로 관측 시각과 차이를 남긴다.
