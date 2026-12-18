# Yahoo!ニュース 페이지 구조와 필드 매핑

2026-12-18 KST, agent-browser 비로그인 PC 화면 기준이다. 요청 예시와 페이지 이동 규칙은 [쿼리 명세](API_Query.md)에 있다. 아래 경로는 각 페이지를 새로 열었을 때의 값이다.

## 공통 추출 순서

검색, 기사, 댓글 목록 모두 HTML의 인라인 `script`에 `window.__PRELOADED_STATE__ = {...}`가 있었다. 이 객체를 `S`로 부른다. 초기 상태는 첫 로드 기준이므로 더보기와 답글 펼치기 결과는 해당 요청의 JSON에서 읽는다.

다음은 브라우저에서 초기 상태를 읽는 예다. 스크립트 전체를 실행하지 않고 JSON 부분만 파싱한다.

```js
const prefix = "window.__PRELOADED_STATE__ = ";
const script = [...document.scripts].find(el => el.text.trimStart().startsWith(prefix));
if (!script) throw new Error("초기 상태 없음");
const S = JSON.parse(script.text.trim().slice(prefix.length).replace(/;$/, ""));
```

페이지별 필수 키가 없으면 오류 화면과 DOM을 확인한다. 초기 상태 전체에는 사용자·세션 정보가 포함될 수 있어 아래 수집 필드만 저장한다. CSS의 `sc-…` 클래스와 agent-browser의 `@e…` 참조는 고정 선택자로 쓰지 않는다.

## 1. [검색 결과](https://news.yahoo.co.jp/search?p=%E3%82%A6%E3%83%9E%E5%A8%98)

| 위치 | 의미와 처리 |
|---|---|
| `S.searchConditions.query` | 검색어 `ウマ娘`. 화면의 뉴스 검색창은 `input[name="p"]`이며 상단 웹 검색창과 구분한다. |
| `S.search.contents[]` / 추가 JSON `contents[]` | 각 결과의 `contentId`, `permalink`, `serviceId`, `newsArticleType`을 확인한다. 표본의 일반 기사는 `viewType=0`, `serviceId="news"`, `newsArticleType="text"`였다. |
| `highlightSearchText.headline`, `highlightSearchText.body` | 강조 표시가 있는 제목과 발췌문. 표시용으로만 U+0002, U+0003 제어 문자를 제거한다. 최종 제목과 본문은 기사에서 가져온다. |
| `media.name`, `categories[].name` | 매체명과 분류. 동일 분류가 다른 `type`으로 반복될 수 있다. |
| `publishTime.date`, `publishTime.time` | 목록 표시값. 예를 들어 `12/17(木)`, `19:47`에는 연도가 없다. |

표본의 `viewType=1` 항목에는 ID와 링크가 없었다. 전체 순회에서 확인한 기사 경로는 다음과 같다. 호스트는 모두 `news.yahoo.co.jp`였다.

| `serviceId` | `permalink` 경로 | 고유 기사 수 |
|---|---|---:|
| `news` | `/articles/{contentId}` | 486 |
| `news_byl` | `/expert/articles/{contentId}` | 115 |
| `expert` | `/expert/articles/{contentId}` | 93 |

일반 기사 경로만 허용하면 208건이 빠진다. 검색 결과의 `permalink`를 그대로 사용한다. 아래 본문·댓글 상세 구조는 일반 기사에서 검증했다. 전문가 기사의 상세 구조는 별도 확인이 필요하다.

DOM에서는 `a[data-cl-params*="_cl_vmodule:srpa;"] .newsFeed_item_body`에서 상위 링크의 `href`와 내부 `time`을 읽는다. 제목에 삽입된 `em` 안의 검색어도 포함한다. `button[data-cl-params*="_cl_vmodule:load;"]`의 문구는 `もっと見る`였다. 클릭 전후 결과 카드가 50개에서 100개로 늘었다.

전체 순회에서는 결과 카드가 늘어난 뒤 다음 버튼을 다시 찾았다. 마지막에는 버튼이 사라졌고 `.newsFeed_item_body`의 상위 링크 694개와 응답의 `permalink` 694개가 순서까지 일치했다. 고유 링크와 고유 `contentId`도 각각 694개였다. 로딩 중 일시적으로 버튼이 사라질 수 있으므로 [마지막 응답과 총수](API_Query.md)도 확인한다.

## 2. [기사 본문](https://news.yahoo.co.jp/articles/e2d026f7bd2d62bc19b9c81943a916527f89a343)

아래 표에서 `D = S.articleDetail`이다. DOM 범위는 `article#uamods`로 제한한다. 문서의 첫 `h1`은 사이트 이름이다.

| 수집값 | 초기 상태 | DOM 및 주의점 |
|---|---|---|
| 기사 키 | `D.contentId` | URL 경로의 ID. `D.articleId`는 표본에서 `20261217-00021334-bengocom-soci`였다. |
| 제목 | `D.headline` | `#uamods h1` |
| 게시 날짜·시간 | `D.createDateTime` | `D.createDate.date`, `D.createDate.time`과 배포 표시 `配信` 옆의 `time`으로 대조한다. |
| 수정 날짜·시간 | `D.updateDateTime` | `D.updateDate.date`, `D.updateDate.time`과 대조한다. |
| 본문 | `D.paragraphs[]` | `#uamods h2`와 `#uamods p.yjSlinkDirectlink`를 문서 순서로 읽는다. |
| 페이지 | `D.currentPage`, `D.maxPage` | 같은 기사 경로의 `?page=2` 링크가 여러 개였다. 같은 페이지는 한 번만 처리한다. |
| 댓글 표시 | `D.commentPermission`, `D.isCommentVisible`, `S.commentShort.commentUrl` | `#uamods button[data-cl-params*="_cl_link:count;"]`에 댓글 수가 표시됐다. |

게시값 `2026-12-17T09:50:00.000Z`는 일본 시각 **2026-12-17 18:50:00**이다. 원본 ISO 시각을 보관하고 `Asia/Tokyo`로 변환한 뒤 날짜와 시간을 분리한다. 수정값은 `2026-12-17T09:58:13.000Z`로 화면의 분 단위 표시는 `18:58`이다.

### 본문 조립

1. 페이지마다 `D.paragraphs[]` 순서대로 비어 있지 않은 `head`를 소제목으로 추가한다.
2. 각 단락의 `textDetails[].paragraphItems[]`를 순회한다. `type="text"`의 `text`는 내부 줄바꿈을 보존한다. 다른 유형은 표시 문구를 DOM과 대조해 링크 텍스트 등이 사라지지 않도록 한다. `objectItems`의 사진 설명은 본문과 분리한다.
3. 구조가 다르면 `D.richBody`의 문서 트리 또는 위 DOM을 대조한다. 동일한 본문 표현을 두 번 더하지 않는다. DOM에서는 `innerText`로 줄바꿈을 살리고 날짜, 쪽수, 반응, 관련 링크는 제외한다.
4. 페이지 번호순으로 결합한다. 표본은 1쪽에 소제목 2개, [2쪽](https://news.yahoo.co.jp/articles/e2d026f7bd2d62bc19b9c81943a916527f89a343?page=2)에 1개가 있었다. `D.nextPageHead`는 다음 쪽 예고이므로 중복 삽입하지 않는다.

### 기사 반응

`S.articleReaction.articleReactions`의 각 키를 독립적으로 저장한다. `S.articleReaction.isArticleReactionError`가 참이면 수집 실패로 표시한다.

| 키 | 화면 문구 | 관찰값 |
|---|---|---:|
| `info` | 学びがある | 36 |
| `clear` | わかりやすい | 93 |
| `newpov` | 新しい視点 | 48 |

화면에서는 `#uamods button[data-cl-params*="_cl_vmodule:like;"]`의 `_cl_link` 값으로 종류를 식별한다. 버튼 문구에 숫자가 포함되지 않을 수 있다. 반응 버튼은 누르지 않는다.

## 3. [원댓글 목록](https://news.yahoo.co.jp/articles/e2d026f7bd2d62bc19b9c81943a916527f89a343/comments)과 답글

원댓글은 `S.commentFull.userCommentList[]`, 답글은 해당 원댓글의 `/reply` JSON 루트 `comments[]`이다. 기사 미리보기, `commentRanking`, `commentSummary`는 목록에 합치지 않는다. 별도 `commentFull.commentatorComment` 영역은 실제 항목의 구조와 일반 목록 중복 여부를 추가 확인해야 한다.

| 공통 필드 | 저장 규칙 |
|---|---|
| `commentArticleId`, `commentId` | 기사 키와 댓글 고유 키. 두 값의 조합으로 중복 제거한다. 원댓글의 부모는 null, 답글의 부모는 펼친 원댓글의 `commentId`다. |
| `text` | 댓글 또는 답글의 본문과 줄바꿈을 보존한다. 화면 버튼, 작성자명, 신고 문구는 제외한다. |
| `postDate` | `6時間前`, `1時間前`처럼 상대 시각이었다. 원문과 수집 시각을 저장한다. 정확한 게시 일시를 역산할 수 없다. |
| `isVisible`, `isBlocked` | 표시 상태를 확인한다. 숨김과 삭제, 실제 빈 목록을 구분한다. |
| `empathyCount` | 共感した |
| `insightCount` | なるほど |
| `negativeCount` | うーん |

### DOM에서 부모와 답글 구분

- 원댓글은 `article.viewableWrapper` 안에 `[id^="viewable_comment_middle_"]`가 있었다. 번호는 화면 위치다. `time a`의 경로 `/profile/news/comments/{commentId}`에서 고유 키를 대조한다. 관찰한 카드의 첫 `p`는 작성자 영역이고 두 번째가 본문이었다.
- `button[data-cl-params*="_cl_link:opnre;"]`의 `cmt_id`와 원댓글 ID가 일치했다. 해당 버튼의 가장 가까운 `li` 안에서 펼쳐진 답글을 찾는다. `button[data-cl-params*="_cl_vmodule:rep;"]`의 가장 가까운 `article`을 답글 카드로 묶어 같은 카드를 여러 번 세지 않는다.
- 원댓글 반응 버튼의 모듈은 `cmt_usr`, 답글은 `rep`였다. 같은 반응에 `agbtn1cl`과 `agbtn1`처럼 두 버튼이 있었다. 첫 원댓글에서 DOM에 328과 327이 공존했고 초기 상태는 327이었다. **반응 수는 JSON 필드를 우선하고 DOM에서는 보이는 값만 읽는다.** 2쪽 답글에서 세 값이 모두 0인 경우도 확인했다. 필드 누락은 null로 두고 명시된 0만 0으로 저장한다.

### 답글 더보기

[댓글 랭킹의 추가 표본](https://news.yahoo.co.jp/articles/c9d61aa562ca5739c2afef6d519cad93da1c03e8/comments)에서 답글 290건과 35건인 원댓글을 함께 펼쳤다. **더보기 버튼은 해당 원댓글의 `li` 안에서 찾는다.** 검색 결과의 더보기와 선택자가 다르다.

1. `opnre` 버튼의 `cmt_id`로 부모를 확인하고 펼친다. 최초 10건이 표시된 뒤 290건 스레드에는 `もっと見る(280件)`, 35건 스레드에는 `もっと見る(25件)`이 나타났다. 괄호 안은 남은 건수다.
2. 같은 `li` 안의 `button[data-cl-params*="_cl_vmodule:cmtload;"][data-cl-params*="_cl_link:more;"]`를 누른다. 해당 부모의 `/reply` 응답과 카드 증가를 기다리고 매번 버튼을 다시 찾는다. 35건 스레드의 잔여 표시는 25 → 15 → 5 → 버튼 없음 순이었다.
3. 마지막에는 해당 `li` 안에서 `button[data-cl-params*="_cl_vmodule:rep;"][data-cl-params*="_cl_link:agbtn1;"]`이 35개였다. 네 응답의 고유 `commentId` 35개가 모두 DOM의 `cmt_id`에 존재했다. 반응 버튼은 개수 대조에만 사용한다.

## 재검증 기준

표본의 건수와 반응 수는 조사 시점 값이다. 재검증할 때는 검색 카드와 기사 ID의 대응, 본문 페이지 연속성, 댓글과 답글의 부모 연결, 반응 세 종류의 대응을 확인한다. 검색 결과 694건의 목록과 추가 표본의 답글 35건을 끝까지 확인했다. 각 검색 기사의 상세 페이지 전체, 지정 기사의 댓글 8페이지 전체, 유료·영상·댓글 제한 기사 및 290건 스레드의 마지막 페이지는 확인하지 않았다.
