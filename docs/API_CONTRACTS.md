# 공급처 API와 정규화 계약

공급처 응답의 의미와 정규화 계약을 설명한다. 기능별 호출량과 한도는 [API_USAGE](API_USAGE.md), 실측은 [VALIDATION](VALIDATION.md), 설정과 복구는 [RUNBOOK](RUNBOOK.md)을 참고한다.

## 외부 API 호출 한도

[공급사별 한도와 근거](API_USAGE.md#외부-api-호출-한도)를 따른다.

## 오너클랜

Seller GraphQL API를 사용한다. 쿼리는 [api/queries.py](../ownerclan_API/api/queries.py), 정규화는 [services/normalization.py](../ownerclan_API/services/normalization.py), 일일 이력·상세 worker는 [workflows/history_sync.py](../ownerclan_API/workflows/history_sync.py)에 있다.

| 원본 | 저장 의미 |
| --- | --- |
| `key`, `productId` | 공통 external_product_id |
| 상품명·images·URL | 상품 표시 정보. URL 부재 시 selfcode 기반 주소 |
| `price`, `fixedPrice`, 옵션 가격 | 기본 가격과 옵션 최종가격을 구분하여 정규화 |
| 옵션 `status`, `quantity` | 판매 상태와 수량을 함께 판정 |
| `shippingFee`와 조건식 | 단일 숫자로 해석 가능할 때만 금액, 원문 조건은 보존 |
| `metadata.vendorKey` | 공급사 후보 식별자. 값의 의미와 카탈로그 인증은 별도 |
| `guaranteedShippingPeriod` | 발송 점수 입력. 1일 미만·누락은 결측 |
| `openmarketSellable`, 반품·인증·고시·attributes | source_specific 보조 정보 |

`itemHistories`는 고정 날짜 구간과 cursor로 끝까지 읽는다. `hasNextPage=false`만 종료 근거로 삼는다. 빈 non-terminal·반복 cursor·잘못된 node/종류/시각은 실패다. 구간은 7일 이하로 분할하고 인접 경계를 겹친다. daily는 pendingHistory와 마지막 성공 watermark를 보존한다. 보존 기간 거부는 gap으로 남기며 무변경으로 바꾸지 않는다.

원본 종류·전후값·밀리초 시각·원문을 보존한다. 안정 event ID가 없어 같은 내용의 별개 사건이 fingerprint로 합쳐질 수 있다. cursor는 사건 ID가 아니다. 이벤트에 optionKey가 없을 수 있어 옵션 title/reference를 unresolved로 남기며 현재 옵션과 자동 연결하지 않는다. 수량 변경 신호는 현재 상세 재조회를 요청한다.

**현재 묶음 상세 구현:** `itemsByKeys`는 실측한 최대 100개를 POST JSON으로 요청한다. connect timeout은 `min(5, request.timeout_seconds)`, read timeout은 `max(45, request.timeout_seconds)`초다. 요청/반환 key를 대조하고 미반환만 1초 뒤 한 번 보완한다. 이후 누락은 기존 DB backoff로 남긴다. 중복·예상 밖 key와 잘못된 응답은 완료로 처리하지 않는다. 부분 성공은 상품별로 commit하고 각 lease·버전·실패를 따로 관리한다. 전체 필드가 제공처에서 거부되면 최소 필드로 한 번 전환하며, HTTP 403/429·GraphQL 호출 제한은 새 요청을 중단한다. 상세는 현재 응답 관측값이며 과거 사건 시점으로 소급하지 않는다.

### 공식 호출 제한 안내의 범위

[오너클랜 공식 안내와 실측 차이](API_USAGE.md#공식-안내실측기획의-차이)와 [재개 절차](RUNBOOK.md#오너클랜-호출-속도와-오류-후-재개)를 참고한다.

## 도매꾹과 도매매

Open API 목록·일반 상세, 도매매 채널 상세, Private 변경 검색을 구분한다. 파서는 [services/parsing.py](../domeggook_API/services/parsing.py), Private client는 [api/private_sync.py](../domeggook_API/api/private_sync.py), 별도 수집 경로는 [workflows/product_sync.py](../domeggook_API/workflows/product_sync.py)다.

| 원본 | 저장 의미 |
| --- | --- |
| `basis.no`, `basis.title`, `basis.status` | 상품 ID·이름·상태 |
| `price.dome`, `price.supply` | 도매꾹·도매매 공급가를 별도 보존 |
| `price.labeledPrice.low/recommend` | 최소·권장 소매가 |
| `price.resale.minimum/minumum`, `Recommand` | 원본 alias를 보존한 재판매 가격 |
| `selectOpt.data`의 `domPrice`, `supPrice` | 옵션 추가금. 해당 시장 기본가와 가격 계약을 확인해 최종가 계산 |
| 옵션 `hid`, `sup`, `qty` | 노출·판매 여부와 수량을 함께 판정. 수량만으로 판매 가능 판정 금지 |
| `qty.inventory` | 재고 수량과 9999 sentinel 구분 |
| `seller.score.avg/cnt`, `good`, `type` | 만족도·후기·우수·판매자 유형 |
| `seller.vacation`, 발송 관련 필드 | 휴가·평균 발송·빠른배송을 구분 |
| `deli.dome`, `deli.supply` | 시장별 배송비·유형·조건표를 각각 보존 |

도매매의 옵션 공급가는 검증된 고정단가와 supPrice 계약을 사용한다. 불확실한 조합·옵션 선택이 필요한 대표가는 NULL로 남긴다. 도매꾹 옵션 가격을 도매매 최종 공급가로 대신 쓰지 않는다. 옵션 재정렬·삭제·재생성 전후의 identity는 별도 검증 대상이다.

일반 상세의 판매자 만족도가 ES 상세에는 없을 수 있어 ES 하나로 모든 점수 입력을 대체할 수 없다. 배송 조건표·수량별 비례·착불·무료를 숫자 하나로 축약하지 않는다. 도매매 배송이 없으면 도매꾹 배송으로 임의 채우지 않는다.

### Private 상품 검색과 상세

`POST https://product.domeggook.com/api/v1/product/_search`에 Private 키를 Bearer로 보낸다. `dateModify.gte/lte`는 최종 수정시각을 기준으로 상품을 찾는 양끝 포함 범위다. 요청값은 `YYYY-MM-DD HH:mm:ss`이며 날짜 형식과 범위를 호출 전에 검증한다. 페이지당 최대 100개를 요청할 수 있고, 다음 페이지에는 응답의 `searchAfter` 배열을 `search_after`로 그대로 보낸다. HTTP 상태와 본문의 `result`를 함께 확인한다. 제공처 시간대 계약과 색인 지연은 확인이 필요하다. [공식 상품정보 동기화 문서](https://openapi.domeggook.com/ko/articles/상품정보-동기화-6b5f900f)

최초 적재·신규 발견·복구는 `channel.supply=true`를 사용해 상품번호 내림차순으로 전체 페이지를 읽는다. 일일 수집은 `dateModify` 범위를 추가한다. 각 페이지의 상품번호는 최대 100개까지 Private `getItemViewES`로 상세 조회한다. ES 상세는 휴가 정보를 제공한다. 만족도와 후기 수가 응답에 없으면 점수의 기존 결측 정책을 적용한다. [공식 ES 상세 문서](https://openapi.domeggook.com/ko/articles/상품상세정보조회ES-기반-a4572234)

dateModify는 raw에 남기되 사건 발생시각으로 만들지 않는다. 결과는 내부 `modification_signal`, occurred_at=NULL, ambiguous identity로 저장한다. 원본 전후값·실제 사건 종류를 추정하지 않는다. `channel.supply=true`는 현재 채널에서 이탈한 상품을 놓칠 수 있어 승인 후 복구 정책을 검토한다.

[검증 및 시간 추정](validation/SUPPLIER_COLLECTION.md#도매매-private-전체일일-수집) · [실행 절차](RUNBOOK.md#도매매-일일-동기화)

## 쿠팡

쿠팡 수집 CLI는 `bestcategories`로 설정된 카테고리의 베스트 상품을 수집한다. `products/search`는 Spring 정밀분석에서 시장가 표본을 조회한다. 베스트 파서는 [services/best.py](../coupang_API/services/best.py), 일일 수집은 [workflows/best.py](../coupang_API/workflows/best.py)다.

| 원본·요청 | 저장 의미 |
| --- | --- |
| 요청 categoryId, 기준일 | 응답 상품의 카테고리·일별 맥락 |
| `productId`, `productName`, `productUrl`, `productImage` | 상품 표시 정보 |
| `productPrice` | 베스트 응답의 노출 가격 |
| `rank`, `isRocket` | 응답 순위와 로켓배송 |
| 로컬 전일 스냅샷 | previousRank·rankChange·rankStatus 계산 |

HTTP 200이어도 `rCode/rMessage` 제한을 검사한다. limit=100 요청의 81개 반환을 관측했으므로 요청 limit만으로 응답 완전성을 확정하지 않는다. 동일 상품 ID가 서로 다른 순위로 반복되면 가장 높은 원본 순위의 행을 남기고 순위는 재부여하지 않는다. 순위 값 자체가 중복된 응답은 실패 처리한다. 홈 카테고리 이름은 요청 ID에 매핑한 설정값을 사용한다. 같은 날짜의 카테고리 범위는 고정하며 모든 대상의 저장·검증이 끝나야 발행한다. 전일 완료본이 없으면 순위 변화를 0으로 만들지 않는다.

## 네이버

검색광고 RelKwdStat과 API HUB 트렌드는 별도 인증을 사용한다. [client.py](../naver_API/client.py), [services.py](../naver_API/services.py), [collector.py](../naver_API/collector.py)가 담당한다.

- 월마다 검토한 서로 다른 event 코드 3개와 테마명을 설정한다. 요청 월·기준일·실제 observed_at은 서로 다른 값이다.
- 검색수는 정수 또는 `"< 10"` 문자열이다. 공백을 정규화하고 소량값을 0이나 임의 정수로 바꾸지 않는다. PC/mobile 유효값으로 상위 10개를 선정한다.
- 트렌드는 기준일 D−56~D−1의 일간 지수에서 직전 28일 대비 최근 28일 평균 상승률을 계산한다.
- ratio는 요청 그룹·기간의 상대지수다. 절대 검색량으로 취급하거나 다른 요청의 스케일을 섞지 않는다. 누락·중복·이전 평균 0은 상태와 NULL을 남긴다.
- 쿠팡 비교는 동일 기준일의 완료된 수집 카테고리만 대상으로 한다. 비교본 부재는 `coupang_unavailable`이며 미일치 0건과 구분한다.

인증 변수와 재개 명령은 [RUNBOOK](RUNBOOK.md), PostgreSQL 조회 함수는 [DATABASE](DATABASE.md)를 따른다.
