# 테스트와 실측 결과

현재 진척은 [CONTEXT](CONTEXT.md), 실행·중단·재개는 [RUNBOOK](RUNBOOK.md), 데이터 의미는 [ARCHITECTURE](ARCHITECTURE.md)와 [API_CONTRACTS](API_CONTRACTS.md)가 기준이다. 이 문서는 최신 결과·측정 조건·한계·재현 근거만 기록한다. 아래 수치는 실측과 조건부 환산을 구분한다.

## 현재 검증 결과

### 오너클랜 최초 적재 옵션 일괄 저장과 병렬 조회 검증

2026-11-30 KST에 Windows와 별도 로컬 PostgreSQL 16에서 오너클랜 실제 최초 목록의 고유 상품 12,000개를 확보했다. 저장 비교는 동일한 정규화 결과를 새 스키마에 1,000개씩 커밋했다. API와 정규화는 아래 DB 시간에서 제외했다. 기존 상품별 옵션 쓰기와 일괄 쓰기를 기존→일괄→일괄→기존 순서로 비교했다.

| 순서 | 옵션 쓰기 | 전체 DB 저장·커밋 | 옵션 처리 | 분당 DB 커밋 |
| --- | --- | ---: | ---: | ---: |
| 1 | 상품별 | 103.58초 | 84.71초 | 6,951 |
| 2 | 일괄 | 28.88초 | 7.80초 | 24,927 |
| 3 | 일괄 | 25.59초 | 6.70초 | 28,135 |
| 4 | 상품별 | 107.51초 | 87.23초 | 6,697 |

평균 DB 저장·커밋은 105.55→27.24초로 74.2% 줄었다. 평균 옵션 처리는 85.97→7.25초였다. 상품 12,000행, 관측 이력 12,000행, 옵션 21,151행의 내용 해시가 네 회차 모두 일치했다. 해시에서 DB가 생성한 행 ID와 생성 시각을 제외했다. 일괄 방식은 기존 부모 상품 잠금과 트랜잭션에서 최대 두 SQL로 옵션 갱신·미반환 상태를 처리한다. 완전한 빈 옵션 목록과 불완전한 옵션 목록이 같은 상품 배치에 섞이는 경우도 통합 테스트로 검증한다.

- **기존 시작 커서로 두 구간을 병렬 조회.** 무필터 12,000개 기준 조회에서 받아 보존한 중간 커서를 사용했다. 두 구간 합집합과 키 순서가 기준과 일치했고 76.72초에 확보했다. 이후 순차 회차에서는 첫 페이지의 실제 상품 키가 바뀌어 동등한 비교를 완료하지 못했다. 빈 카탈로그 최초 실행에서 중간 커서를 미리 구하는 비용과 전체 범위는 검증 대상이다.
- **상품 키 오름차순·내림차순 양방향 조회.** 도마 카테고리 `50000216`의 전체 오름차순 기준 3,552개를 79.53초에 읽었다. 양끝에서 병렬로 읽고 공통 키에서 만난 시험에서는 50.72초, 기준 대비 누락·추가 0개였다. 오름차순 3,000개와 내림차순 2,000개 중 1,448개는 중복으로 내려받았다. 무필터 전체 카탈로그에서는 역순 2페이지째에 상품 키 중복이 발생해 정상적인 순회를 확정할 수 없었다. 단독 재시험에서는 첫 3페이지의 고유 상품 3,000개를 받았고, 반환 커서가 `1000`→`2000`→`3000`으로 증가했다. 카탈로그 변화 중에는 고정 위치처럼 보이는 커서의 연속성과 양방향 연결을 별도로 검증해야 한다.

- **국내·해외 배송지 분할.** 같은 도마 카테고리에서 국내 3,551개와 해외 1개를 정상 종료까지 읽었다. 양쪽의 중복은 0개였고 합집합은 무필터 3,552개와 일치했다. 국내 조회가 무필터와 같은 4페이지였으므로 이 표본에서는 배송지 분할이 주 작업량을 줄이지 못했다.

오프라인 단위 테스트 598개와 격리 PostgreSQL 통합 테스트 262개가 통과했다.

[수집 방식 검증 계획](OWNERCLAN_API_TEST_PLAN.md) · 실측 근거는 `artifacts/experiments/ownerclan-option-batch/`, `ownerclan-cursor-ranges/`, `ownerclan-two-directions/`, `ownerclan-direction-diagnostic/`에 있다. 저장 속도와 API 단독 조회 속도는 각각의 구간 실측이다. 두 개선을 합친 장시간 적재 및 전체 카탈로그 완료 시간은 미측정이다.

### 오너클랜 12·30 RPM 교차 실측 중간 결과

2026-11-29 KST, 현재 Windows/Docker 환경에서 단일 워커·500개 페이지·단계별 최대 40페이지·총 30분 상한으로 비교했다. 두 실행은 같은 24시간 이력 구간에서 20,000이벤트와 상세 대상 14,337개를 확보했다. 최초 목록은 각 실행 시점의 실시간 조회다. 목록·이력 타임아웃은 30초, 묶음 상세 읽기는 45초였다.

| 항목 | `owner-ab-12` | `owner-ab-30` |
| --- | ---: | ---: |
| 전체 경과 | 30분 21초 | 30분 6초 |
| 최초 20,000개 조회·저장 | 354.8초 | 427.5초 |
| 최초 표본 발행 | 완료 | 완료 |
| 일일 이력과 상세 처리 시간 | 1,446.1초 | 1,361.1초 |
| 일일 상세 저장 / 남은 대상 | 7,395 / 6,942개 | 9,337 / 5,000개 |
| 일일 이력·상세 합산 처리량 | 분당 약 307개 | 분당 약 412개 |
| 상세 단계 HTTP 시도율 | 81회, 분당 약 3.9회 | 98회, 분당 약 5.0회 |
| HTTP 읽기 타임아웃 | 1회 | 보고서 기록 없음 |

두 실행은 30분 상한에 도달한 뒤 진행 중인 작업을 정리했다. 새 일일 발행 이력은 두 실행 모두 없다. 첫 순서에서 30 RPM은 일일 상세를 1,942개 더 저장했고, 최초 조회·저장은 72.7초 더 걸렸다. 상세 단계의 호출률은 두 실행 모두 설정 상한보다 낮았다. 한 쌍의 결과로 최적 설정이나 장기 평균을 확정하기 어렵다.

정리 시점에 역순의 `owner-ba-30`은 진행 중이었고, `owner-ba-12`는 시작하지 않았다. 각 실행의 상태와 수치는 `artifacts/measurements/supplier-sample/<실행 ID>/run.json`과 `ownerclan.json`에서 확인한다. [남은 실측 순서](OWNERCLAN_API_TEST_PLAN.md#다음-실측-설정-비교와-지속-처리량)

### 오너클랜 12 RPM 기준 표본과 상세 재시도

2026-11-29 KST에 단일 워커, 페이지 500개, 단계별 최대 12페이지, 합산 상한 12 RPM으로 두 번 실행했다. 목록·이력 타임아웃은 30초, 묶음 상세 읽기 타임아웃은 45초다. 일일 이력의 조회 범위는 두 실행에서 동일했다. 최초 목록은 각 실행 시점의 실시간 조회다.

| 항목 | `ownerclan-baseline` | `ownerclan-baseline-v2` |
| --- | ---: | ---: |
| 전체 경과 | 7분 41초 | 9분 11초 |
| 최초 조회·저장 6,000개 | 76.3초, 분당 약 4,720개 | 93.2초, 분당 약 3,860개 |
| 일일 이력 6,000 이벤트 | 58.8초 | 58.8초 |
| 상세 저장 4,535개와 재시도 대기 | 321.5초 | 396.1초 |
| 일일 이력·상세 합산 처리량 | 분당 약 715개 | 분당 약 598개 |

두 실행 모두 HTTP 타임아웃 기록 없이 최초 표본 발행을 완료했다. 일일 표본은 이력 페이지 상한에 도달했다. 격리 DB에서 상세 대상 4,536개 중 4,535개 저장과 두 실행에 공통으로 남은 상품 1개를 확인했다. 기준 실행은 그 상품이 두 번 미반환된 뒤 재시도 가능 상태로 끝났다. 재시험은 미반환 세 번을 기록하고 상품별 재시도 한도를 소진했다. 두 실행 모두 증분 점수·발행을 시작하지 않았고, 30분 상한에는 도달하지 않았다.

정상 상세 저장 수와 단계별 처리량은 비교 기준으로 사용한다. 12페이지 표본으로 전체 적재 시간이나 일일 발행 마감을 확정할 수 없다. 원본은 `artifacts/measurements/supplier-sample/ownerclan-baseline/`과 `ownerclan-baseline-v2/`의 `run.json`, `ownerclan.json`이다. [다음 실측 계획](OWNERCLAN_API_TEST_PLAN.md#다음-실측-설정-비교와-지속-처리량)

### 오너클랜 allItems 카페 Wi-Fi와 핫스팟 비교

2026-11-28~29 KST에 카페 Wi-Fi 시험과 같은 조건·순서로 핫스팟에서 재실행했다. 헤더 타임아웃은 카페 88/178회(49.4%), 핫스팟 62/177회(35.0%)였다. 500개·60 RPM은 분당 835→2,053상품, 1,000개·30 RPM은 분당 2,113→1,642상품이었다. 성공 응답의 전체 소요 중앙값은 15.59→17.88초였다. 두 실행 시각이 달라 연결 자체의 영향은 미확정이다. [연결별 재현 결과](OWNERCLAN_API_TEST_PLAN.md#카페-wi-fi와-핫스팟-비교)

### 오너클랜 allItems 500개 고속 조건 재현과 효율 비교

2026-11-28 KST에 읽기 전용으로 `allItems` 178회 호출했다. 30초·2워커에서 1,000개·상한 30 RPM의 두 반복은 실패 포함 분당 2,113상품, 500개·30 RPM은 1,446상품, 250개·12 RPM은 1,026상품, 과거 고속 후보 500개·60 RPM은 835상품이었다. 1,000개 조건의 후속 2·4워커 비교는 각각 12회 중 11회와 10회가 타임아웃돼 확대를 중단했다. 후보의 지속 처리량은 미확정이다. [조건별 비교 결과와 호출 기록](OWNERCLAN_API_TEST_PLAN.md#500개-고속-조건-재현과-효율-비교)

### 오너클랜 allItems 실패 큐와 동시 요청 실측

2026-11-28 KST에 운영 `allItems` 158회를 읽기 전용으로 호출했다. 250개·30초·합산 상한 12 RPM의 교차 비교에서 1워커는 분당 377상품, 2워커는 분당 811상품이었다. 2워커 연장 시험은 실제 5.86 RPM에서 28회 중 타임아웃 5회, 고유 상품 5,534개, 분당 1,067상품이었다. 적응형 구간은 분당 365상품이었다. 동일 커서 재시도 성공과 실패 큐 모의 재개를 확인했다. 하위 구간의 전체 범위는 아직 미확정이다. 단위 테스트 80개와 격리 PostgreSQL 통합 테스트 22개가 통과했다. [시험 조건, 범위 판정, 호출별 근거](OWNERCLAN_API_TEST_PLAN.md#후속-시험-실행-기록)

### 오너클랜 allItems 페이지 크기·RPM·타임아웃 실측

구간 분할, 실패 큐, 동시 요청과 적응형 속도의 후속 비교는 [최초 적재 테스트 계획](OWNERCLAN_API_TEST_PLAN.md)을 따른다.

2026-11-28 KST, 운영 GET 조회 51회. 단일 워커로 전량 반환과 커서를 검증했다. **최초 적재 시험 권장값은 전체 필드 250개·읽기 타임아웃 30초·단일 워커 목표 상한 12 RPM이다.** 이 조합은 4회 중 3회 전량을 반환해 실패 대기를 포함하고도 분당 504상품을 확보했다. 전체 필드 100개·읽기 30초·목표 20 RPM은 총 11/14 전량 반환, 분당 266상품이었다. 목표 30 RPM은 3/5 전량, 실제 2.4 RPM이었다. 페이지 250개는 목표 20 RPM에서 2/4, 12 RPM에서 3/4 전량이었다. DB 연결과 설정 변경 없이 실행했다.

호출별 근거는 artifacts/experiments/ownerclan-allitems-tuning/measurement-20261128-205339.json, artifacts/experiments/ownerclan-allitems-tuning/confirmation-20261128-210230.json, artifacts/experiments/ownerclan-allitems-tuning/intermediate-size-20261128-210822.json, artifacts/experiments/ownerclan-allitems-tuning/intermediate-low-rpm-20261128-211007.json에 있다.

### 오너클랜 페이지 크기 읽기 전용 실측

2026-11-28 KST, 현행 15초 타임아웃으로 `allItems` 100·500·1,000개와 `itemHistories` 100·500개를 각 5회 교차 호출했다. 단일 워커와 최소 3초 요청 간격을 적용했다. HTTP 200 응답 6회는 GraphQL 오류 없이 전량 반환됐다. DB 연결과 수집 설정 변경은 없었다.

- `allItems`는 세 설정 모두 5/5 타임아웃이었다. 45초로 각 1회 추가 진단했으나 모두 헤더 수신 전에 타임아웃돼 조회 단위 결정은 보류했다.
- `itemHistories` 100개는 400건을 확보해 분당 611건, 타임아웃 1/5였다. 500개는 1,000건을 확보해 분당 1,170건, 타임아웃 3/5였다. 분당 수치는 실제 확보 건수를 호출별 소요 시간(최소 3초)의 합으로 나눈 단기 환산이다. 처리량 우선 후보는 500개, 타임아웃 완화 후보는 100개다.
- 호출별 결과는 `artifacts/experiments/ownerclan-page-size/measurement-20261128-201949.json`와 `artifacts/experiments/ownerclan-page-size/diagnostic-45s-20261128-202519.json`에 있다.

### 야간 100페이지 표본 실측 — bedtime-rpm

2026-11-28 06:33:17~06:41:00 KST에 운영 API를 호출하고 별도 로컬 `collector_nightly_sample` DB에 저장했다. 공급처별·작업별 상한은 100페이지, 설정은 도매매 검색·ES 상세 합산 100 RPM과 오너클랜 계정 합산 80 RPM이었다. 전체 경과는 **7분 43초**이며 오너클랜이 미완료로 끝났다. 6시간 상한이나 수동 중지에 도달하지 않았다.

| 공급처·작업 | 실제 수집 및 저장 | 점수 계산 | 순위 정렬·저장 |
| --- | --- | ---: | ---: |
| 도매매 최초 | 100페이지·10,000상품, 검색·상세 200회, **136.875초** | 10,000상품, **3.921초** | 4,956개, **0.079초** |
| 도매매 변경분 | 100페이지·10,000상품, 검색·상세 200회, **138.625초** | 10,000상품, **4.093초** | 4,956개, **0.094초** |
| 오너클랜 최초 | 4페이지·2,000상품, 작업 **87.751초** + 재시도 대기 **119.996초** | 미측정 | 미측정 |
| 오너클랜 변경분 | 44페이지·22,000이력, **254.328초** | 미측정 | 미측정 |

- **도매매 완료.** 최초 수집과 점수 계산은 합계 **2분 20.796초**, 변경분 수집부터 순위 발행까지는 **2분 22.812초**였다. 공급처 경과는 **4분 44초**, API 오류·재시도 대기는 0이었다. 두 수집 단계의 `paused / page_limit`는 지정한 표본 상한 도달이며 두 측정의 최종 결과는 `completed`다. 표본 DB에서 최종 10,000상품과 발행 두 건의 각 4,956개를 확인했다.
- **도매매 전체 수집 환산.** 최초 검색 전체 5,088,769건에 표본 처리량을 적용하면 **약 19시간 21분**, 변경분 검색 전체 455,166건에 적용하면 **약 1시간 45분**이다. 변경분 요청 기준은 11월 27일 06:35:39~11월 28일 06:35:39 KST였다. 환산값은 수집·저장에 해당하며, 전체 규모의 점수 계산·순위 발행 시간과 장시간 운영 한도는 미측정이다.
- **오너클랜 최초 미완료.** 목록 수집 중 `ReadTimeout` 세 번이 기록됐고 첫 두 실패 뒤 각각 60초 대기했다. 마지막 실패는 `OwnerclanApiError`로 기록됐다. 이 오류 표기는 마지막 타임아웃을 감싼 유형이다.
- **오너클랜 변경분 미완료.** 11월 27일 06:36:46~11월 28일 06:36:46 KST 요청 범위에서 이력 44페이지를 저장한 뒤 45번째 호출에서 `ReadTimeout`이 났다. 상세 조회에 진입하지 않았다. 보고서의 `transientStreak=3`과 코드 경로를 대조하면 최초 단계의 재시도 누적값이 변경분 단계에도 이어져, 변경분의 첫 타임아웃 뒤 재시도 대기가 없었던 것으로 해석된다. 두 단계의 재시도 카운터 분리는 별도 수정 대상이다.

원본은 `artifacts/measurements/supplier-sample/bedtime-rpm/`의 `run.json`, `domeggook.json`, `ownerclan.json`과 해당 오너클랜 이력 체크포인트에 있다.

- 야간 측정 실행기 회귀에서 오프라인 단위 **587개**, 격리 PostgreSQL 16 통합 **259개**가 통과했다. 모의 공급처로 도매매 최초·일일 수집→점수→홈 발행, 완료 ID 재실행의 호출 생략, 오너클랜 상세 타임아웃 후 다음 묶음 저장과 대기 묶음 재개를 확인했다. 실제 야간 실행과 Spring HTTP 조회는 대상 환경에서 검증한다. [야간 실행 명령](RUNBOOK.md#야간-수집점수홈-반영-측정)

- 2026-11-27 공동 예산 브랜치에서 오프라인 단위 회귀 **579 passed**, 격리 Docker PostgreSQL 16의 통합 운영 검증 **30 passed**. 시간 한도, 쿠팡 리포트 몫과 본문 403의 공동 차단, HUB 동시 예약, 기존 기록·함수 권한 보존, 독립 경로의 HTTP 전 예약을 확인했다. [회귀 실행 방법](#회귀-실행-방법)

2026-11-26 PostgreSQL 저장 모듈 분리 후 오프라인 단위 회귀 **579 passed**(12.51초), 격리 WSL의 Python 3.12·PostgreSQL 16.15 통합 회귀 **252 passed**(71.36초)다. 기존 상품 저장·이력, 재개·발행 및 쿠팡 완료 발행본 내보내기를 검증했다. 통합 실행과 migration의 오프라인 계획도 확인했다. 최신 JUnit은 `artifacts/validation/unit.xml`, `integration.xml`이다. [회귀 실행 방법](#회귀-실행-방법)

### 도매매 Private 전체·일일 수집

- 오프라인 단위 **585개**, 격리 PostgreSQL 16 통합 **257개** 통과. Private 검색·상세의 공동 호출 예산, Open 체크포인트에서의 전환, DB 커밋 뒤 재개, 미반환 상세에서의 진행 차단을 검증했다.
- 초기 실호출에서 `getItemViewES`는 기존 상품번호 1개를 0.20초에 반환했고, 과거 표본 번호 12개 묶음은 0.35초에 10개를 반환했다. 이 표본의 판매자 만족도·후기 수는 관측되지 않았다. 이전 IP 승인 오류와 이후 승인 IP 단기 성공은 [재호출](#도매매-private-동기화-재호출) 및 [속도 실측](#공급처-api-속도와-오류-후-회복-실측)에 기록했다.
- 격리 PostgreSQL 16에서 가짜 API 응답 1,000개를 최초 적재하는 데 3.38초, 1,000개 가격 변경을 저장하고 이력을 누적하는 데 8.00초, 1,000개 재계산·추천 발행에 0.48초가 걸렸다. 최종 상품 1,000행·관측 이력 2,000행·변경 신호 1,000행을 확인했다. 단순 가격 변경 표본이므로 운영 규모의 공급사 영향·90일 만료·발행 비용의 기준으로 보장할 수 없다.
- 100개당 검색 1회와 상세 1회, 두 API 합산 분당 60회 가정. 500만 개는 호출만 27.8시간이며 소규모 저장 비용을 반영한 계획치는 **약 28~33시간**이다. 이전 성공 응답의 하루 검색 대상 431,239개는 약 8,626회·2.4시간에 해당한다. 소규모 이력 저장과 가벼운 가격 변경부터 혼합 변경까지의 점수 계산을 환산한 계획치는 **약 3.5~6시간**이다. 운영 규모의 재시도·장기 누적·공급사 영향과 전체 발행은 별도 검증이 필요하다. [이전 24시간 검색 집계](../artifacts/validation/domeggook-private-sync-20261127-020544.json) · [혼합 변경 점수 실험](references/Chozy_DataCollector_설계서_실측반영_20261119.md#195-최종-실측회귀-결과)

| 작업 | Private 검색·ES 상세 | 저장·이력 누적 | 점수 계산 | 전체 계획치 |
| --- | ---: | ---: | ---: | ---: |
| 최초 500만 개 | 약 27.8시간 | 약 4.7시간 환산, 호출 대기와 일부 겹칠 수 있음 | 별도 단계. 과거 도매매 합성 5,000개 초기 계산 61.1초, 500만 개 미측정 | 수집·저장 약 28~33시간 |
| 일일 약 43만 개 | 약 2.4시간 | 약 1시간 | 단순 가격 변경 약 3분, 혼합 변경 약 2시간 15분 환산 | 약 3.5~6시간 |

일일 점수 시간은 43만 개를 모두 재계산한다고 놓고 격리 실험 두 가지를 단순 환산했다. 실제 재계산 건수는 점수 입력 변경, 공급사 영향, 90일 지표 만료에 따라 달라진다. 운영 규모의 추천 발행 시간은 별도 실측이 필요하다.

### 오너클랜 API별 20·40·60·80 RPM 비교

2026-11-28 KST에 로컬 공동 예산을 통해 실제 조회만 시험했다. 구간마다 최대 약 22초간 새 호출을 시작하고 이미 전송한 요청은 응답을 기다렸다. 동시 요청은 최대 2개였다. 이력·최초 목록은 500개 페이지, 상세는 `itemsByKeys` 100개를 요청했다. 표의 실제 RPM은 첫·마지막 호출 시작 간격으로 환산했다. 각 구간의 데이터는 지속 운전 한도나 단일 워커 처리량을 보장하지 않는다.

| API | 20 설정 | 40 설정 | 60 설정 | 80 설정 |
| --- | --- | --- | --- | --- |
| `itemHistories` | 7/7, 17.9 RPM | 11/11, 29.0 RPM | 15/16, 41.1 RPM | 10/10, 25.5 RPM |
| `itemsByKeys` | 0/2, 19.6 RPM | 1/2, 39.2 RPM | 0/2, 55.7 RPM | 1/3, 33.1 RPM |
| `allItems` | 0/2, 19.7 RPM | 1/3, 8.7 RPM | 2/2, 60.9 RPM | 1/3, 20.7 RPM |

이력 60 RPM 구간은 15초 읽기 타임아웃이 1회 발생했고 60초 대기 뒤 같은 요청이 2.5초에 성공했다. 표의 성공률은 구간 안의 처음 요청만 센다.

상세의 성공은 요청한 상품번호 100개를 모두 반환한 경우다. 20·60·80 설정에서 HTTP 200 본문 호출 제한이 관측됐다. 20 설정의 60초 뒤 확인에서는 80개가 반환됐고, 40과 80에서는 재차 타임아웃됐다. 60에서는 60초 뒤 같은 요청이 3.328초에 100개를 반환했다. 오류가 나기까지 계정에서 여러 작업을 연속 시험했으므로 엔드포인트별 공급사 쿼터는 판정할 수 없다.

최초 목록 20 설정은 첫 실행의 시간 상한에 도달해 재확인 없이 끝났다. 40·60·80 설정은 후속 실행에서 최대 16초간 새 요청을 보내고 응답을 확인했다. 40 설정의 60초 뒤 재확인은 5.546초에 성공했고 80에서는 다시 타임아웃됐다. 60 설정의 60.9 RPM은 두 요청의 시작 간격에서 환산했으며 지속 처리량은 확인되지 않았다.

이후 야간 표본의 실측 설정을 오너클랜 목록·이력·상세 고정 80 RPM, 로컬 공동 계정 합산 80 RPM으로 맞췄다. 오너클랜 일시적 오류와 상세 누락의 재확인 간격은 60초다. [결과 정리 절차](RUNBOOK.md#제한된-표본으로-수집점수순위-측정)

개발 검증으로 단위 593개와 표본·야간 범위 및 오너클랜 재시도 관련 격리 통합 포함 집중 검증 11개를 통과했다. 원시 기록은 `artifacts/experiments/supplier-rpm-recovery/ownerclan-rpm-matrix.jsonl` 및 `ownerclan-rpm-initial.jsonl`에 있다.

### 공급처 API 속도와 오류 후 회복 실측

2026-11-28 KST, 로컬 단일 워커로 실제 읽기 API만 호출했다. 두 공급처의 일일 구간은 11월 27일 KST 하루로 고정했다. 상품 DB·운영 체크포인트·점수·발행은 건드리지 않았다. 계정의 외부 호스트 공동 사용과 시간·일 쿼터는 관측 범위 밖이다.

**도매매.** 승인 IP에서 최초 목록과 일일 변경 목록을 번갈아 읽고, 각 100개 페이지의 ES 상세를 호출했다. 설정 RPM은 검색과 상세를 합산한다. 관측 RPM은 첫·마지막 호출의 시작 시각 차이로 산출했다. 상세 대조 건수는 요청별 일치 합계이며 최초·일일 경로 간 고유 상품 수를 의미하지 않는다.

| 설정 RPM | 관측 RPM | 경과 | 성공/시도 | 상세 일치 | 응답 p95 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 20 | 20.0 | 63.5초 | 22/22 | 1,100 | 0.781초 |
| 60 | 59.9 | 64.4초 | 65/65 | 3,200 | 0.766초 |
| 90 | 87.9 | 65.1초 | 96/96 | 4,800 | 0.750초 |
| 120 | 108.3 | 65.4초 | 118/118 | 5,900 | 0.750초 |

네 구간에서 상세 응답 누락과 429는 관측되지 않았다. 120 RPM 설정 구간의 마지막 목록 페이지는 시간 창이 끝나 상세 호출 대상에서 제외됐다. 단일 워커의 실제 호출률은 108.3 RPM이었으며, 계정 한도와 제한 해제 시간은 미확인이다. 첫 짧은 시도의 상세 응답은 100개가 파싱됐지만 진단의 상품번호 추출 경로가 잘못돼 중단됐다. 위 표는 운영 파서의 상품번호로 대조한 재실행 결과다.

합산 90 RPM 설정으로 각 경로를 별도로 약 5분간 확인했다.

| 경로 | 관측 RPM | 성공/시도 | 상세 일치 | 응답 p95 |
| --- | ---: | ---: | ---: | ---: |
| 최초 목록·상세 | 83.4 | 417/417 | 20,800/20,800 | 0.969초 |
| 일일 변경 목록·상세 | 89.9 | 450/450 | 22,500/22,500 | 0.375초 |

최초 구간 종료 직전 목록 1페이지는 상세를 호출하지 않았다. 두 구간 모두 429와 상세 누락이 관측되지 않았다. 야간 시험의 시작 후보는 워커 1개·합산 90 RPM이다. 운영 호스트 승인, 공유 예산과 시간·일 누적 한도, DB 저장을 포함한 지속 처리량을 확인해야 한다.

**오너클랜.** 최초 목록 `allItems(first:500)` 첫 요청은 15.047초에 타임아웃됐다. 90초 대기 후 같은 요청 1회에서 5.672초에 500개를 반환했다. 일일 `itemHistories(first:500)`는 1.546초에 500개를 반환했으나 뒤이은 `itemsByKeys` 100개 묶음은 45.015초에 타임아웃됐다. 일일 진단의 첫 시도에서 날짜를 초 단위로 잘못 전달해 발생한 GraphQL 거부 응답은 제외했다. 수정된 요청은 운영과 같은 밀리초와 1ms 겹침을 사용했다.

같은 상세 100개로 90초 뒤 한 번 확인하자 45.094초에 다시 타임아웃됐다. 두 번째 타임아웃 후 900초를 기다린 뒤 한 번 요청해 12.000초에 요청한 100개 전부를 받았다. 이 사례로 대기 구간별 확인 절차를 검증했다. 정확한 회복 시각, 공급사가 정한 제한 해제 시각, 15분 대기의 재현성은 미확인이다. 20 RPM 첫 구간에서 유효한 지속 처리량을 얻지 못해 60·90·120 RPM에는 진입하지 않았다. 호출 제한 응답과 `Retry-After`는 관측되지 않았다.

이후 같은 날짜 범위의 첫 이력 페이지에서 상세를 50개로 줄여 한 번 확인했다. 이력 500개는 3.125초에 응답했고 상세는 45.015초에 타임아웃됐다. 첫 실패에서 추가 요청을 종료했다. 이 표본에서는 묶음 축소로 타임아웃이 해소되지 않았다.

원시 집계는 `artifacts/experiments/supplier-rpm-recovery/`에 있다. 오프라인 단위 테스트 585개가 통과했다.

### 도매매 상품 수와 일일 상태 변경 건수

2026-11-28 02:54 KST에 상품정보 동기화 `_search` 없이 조회했다. 상품 상세 조회와 DB 적재 없이 전체 스크립트 실행에 **2.927초**가 걸렸다.

| 조회 | 응답 건수 | 경과 |
| --- | ---: | ---: |
| `getCat` v2.0, `market=domeme` | 최상위 카테고리 13개의 `itemCnt` 합계 **4,412,405개** | 0.409초 |
| `getAllSupplyChk` v1.1, `date=20261127`, 상태 9종, 첫 페이지 1건 | 응답 헤더 `numberOfItems` **179,463건** | 1.797초 |

카테고리 합계는 API가 반환한 카테고리별 집계이며 상품번호 전체를 대조하지 않았다. 상태 목록은 판매재개·재입고·판매종료·품절·삭제·단가·옵션 단가·옵션 품절·옵션 재입고를 요청했다. 헤더 건수만 확인했으므로 상품번호 중복과 상태별 분포는 미검증이다. 이 범위로 모든 필드의 일일 수정량을 산출할 수 없다. 검색 조건을 생략한 `getItemList` v4.1은 HTTP 200과 `NO_SEARCH_OPT`를 반환했다.

[카테고리 정보 명세](https://docs.channel.io/domeggook_api/ko/articles/d15e4081) · [전체품절확인목록 명세](https://openapi.domeggook.com/ko/articles/전체품절확인목록-47d59af2)

## 오너클랜 5000개 표본 E2E

**약 5,000개 라이브 수집의 완료 시간과 지속 처리량은 미확인이다.** 최초 진단은 개별 상품이 보완 후에도 빠지면 이후 전송을 막는 시험용 조건으로 중단됐다. 이 조건을 제거했고 실제 worker의 요청 `[100,1,100]`에서 정상 199개 저장, 미반환 1개 pending 보존, 다음 묶음 진행을 격리 PostgreSQL로 확인했다. 점수와 발행은 상세 미완료 상태에서 차단된다.

- 11월 22일 라이브 진단은 직전 KST 하루의 이력 앞 12페이지에서 12,000개 신호와 고유 상품 4,712개를 골랐다. 세 묶음에서 299개를 저장했으며 누락 1개는 보완에서도 HTTP 200과 빈 배열로 돌아왔다. 미요청 4,412개를 실제 미반환으로 세지 않는다. 당시 최종 실행은 HTTP 17회, 준비 진단을 포함하면 46회였다.
- 수정 후 라이브 시험은 요청으로 중단됐다. 상세 요청 20회와 정상 응답 합계 1,194개가 기록됐다. 마지막 요청의 완료 여부, 고유 상품 수, 저장 완료량은 미확인이다.

재현은 `scripts.probes.ownerclan_live_e2e`의 무접속 plan부터 확인한다. 과거 진단과 보완 조건은 `artifacts/experiments/ownerclan-live-e2e/`, 수정 이후 부분 실행은 `artifacts/experiments/ownerclan-workflow-e2e/measurement.json`, worker 회귀는 `tests/integration/test_ownerclan_probe_continuation.py`에 있다.

### 5000개 저장 스냅샷 재생

기존 상품 5,000개와 연결 행을 별도 schema에 재생했다. PostgreSQL 16, CPU 2코어·RAM 2GiB에서 원본 행 복원은 **6.034초**, initial 점수·발행은 **7.619초**, 유효 1,366개를 발행했다. 전체 상품 ID·순위·payload 차이는 0이었다. 90일 coverage·공급사 identity 근거 없이 신뢰도 NULL을 보존했다. 실제 API 시간과 대규모 발행·동시 부하는 측정 범위 밖이다.

재현은 `scripts.benchmarks.ownerclan_replay --dump <저장소밖검증백업>`, 집계는 `artifacts/experiments/ownerclan-live-e2e/snapshot-replay.json`을 참고한다.

### 하루 10만 변경의 조건부 해석

관측된 고유 변경 104,251개는 계획 가정의 근거다. **기존 약 3시간 환산은 철회했다.** 정상 응답 일부와 소규모 저장 스냅샷이 분모였고, 라이브 전체 표본의 지속 처리, 재시도, 공급사 영향·만료, 전체 유효 상품 발행이 빠져 있다. 운영 완료 시간은 [1,500만 규모 검증 계획](#1500만-규모와-운영-승인-전-남은-조건)에서 재측정한다.

## 쿠팡 베스트 실데이터 검증

2026-11-26 격리 PostgreSQL 16.16에서 같은 상품의 가장 높은 원본 순위만 남기도록 수정한 뒤, 쿠팡 HTTP 3회로 완료 발행본을 만들었다. 응답/발행 행은 주방용품 1013에서 94/89, 생활용품 1014에서 96/73, 스포츠/레저 1017에서 81/68이었다. 세 카테고리의 발행본 조회를 확인했다. 운영 DB는 사용하지 않았다. 중복을 확인한 초기 호출 3회를 포함한 전체 근거는 `artifacts/validation/coupang-best-live.json`에 있다.

## 회귀 실행 방법

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q --junitxml=artifacts/validation/unit.xml
python -m pytest tests/integration -q --junitxml=artifacts/validation/integration.xml
git diff --check
```

기본 pytest는 외부 API·DB 없는 단위 테스트만 수집한다. 통합 테스트는 명시적 `COLLECTOR_TEST_POSTGRES_DSN`이 필요하며 host=`127.0.0.1`, dbname=`collector_stage1_test`만 허용한다. fixture는 UUID schema만 생성·삭제하고 `.env`를 읽지 않는다. API probe는 pytest에 포함하지 않으며 `--dry-run`을 오프라인 검증으로 간주하지 않는다. 캐시는 `artifacts/validation/pytest-cache/`다.

### 격리 PostgreSQL 검증

```powershell
docker run --name chozy-collector-test --publish 127.0.0.1:55439:5432 --env POSTGRES_DB=collector_stage1_test --env POSTGRES_PASSWORD=collector_test_only --detach postgres:16
docker exec chozy-collector-test pg_isready -U postgres -d collector_stage1_test
$env:COLLECTOR_TEST_POSTGRES_DSN='host=127.0.0.1 port=55439 dbname=collector_stage1_test user=postgres password=collector_test_only'
python -m pytest tests/integration -q
```

위 값은 폐기용 자격값이다. 기존 이름·포트 충돌 시 기존 자원을 재사용하지 않는다. 준비 완료 후 실행하고 종료 시 이번 전용 컨테이너와 연결된 volume만 식별해 제거한다. 운영 DB를 검증 대상으로 사용하지 않는다.

### 오너클랜 실패·재개 및 발행 안전성 격리 검증

실제 HTTP 전송을 금지한 fixture와 별도 PostgreSQL에서 다음을 검증했다.

| 상황 | 보존/차단 계약 |
| --- | --- |
| null·필드 누락·잘못된 root·빈 배열·미반환 | 완료 버전 유지, 실패/next_retry_at 기록, lease 해제. 삭제·무변경으로 간주하지 않음 |
| 일부 반환·일부 DB 실패·보완 timeout | commit된 정상 상품 보존, 나머지만 재개 |
| client retry 소진 | 새 묶음 중단, 요청 버전과 backoff 보존 |
| commit 응답 유실·청크 중단·새 요청·stale lease | 중복/역전 방지, 새 소유자·새 버전을 이전 응답으로 완료하지 않음 |
| 미완료 상세·미인증 revision | 새 점수/발행 거부, 이전 정상 발행과 다른 소싱처 유지 |
| 통합 Runner initial→새 job incremental | 상세 반영→완료 증표→점수→원자 발행→SQL 조회, 실패/재개·중복 실행 검증 |

발견·수정한 결함은 운영 migration 없는 직접 `scoring_cli` 경로가 pending 상세를 무시하던 문제다. `scoring_boundary`와 `publish()`의 미완료 검사로 보강했다. 이는 운영 입력 보호 migration을 대체하지 않는다. 근거: `tests/integration/test_ownerclan_failure_safety.py`, `test_operations_ownerclan_e2e.py`, 기존 scoring/detail 회귀와 `artifacts/validation/ownerclan-safety.json`.

## 오너클랜 API 지연 실측

### 묶음 크기 비교 실측

같은 상품 100개를 대상으로 worker 1개, 전체 상품 필드, 요청 시작 간격 3초, connect/read 5/45초, 자동 재시도·누락 보완 없이 비교했다. 2026-11-22 기준 **50·100개 묶음은 약 6초에 전부 반환했고, 10개와 단건에서도 빈 응답이 발생했다.** 단건은 별도 Session·JWT에서 24번째 요청의 GraphQL 호출 제한으로 중단됐다. HTTP 200이었으며 Retry-After와 reset 헤더는 없었다.

| 묶음 크기 | 조회 시도 | 경과 시간 | 반환/대상 |
| --- | ---: | ---: | ---: |
| 100개 | 1 | 5.709초 | 100/100 |
| 50개 | 2 | 5.784초 | 100/100 |
| 20개 | 5 | 25.764초 | 100/100 |
| 10개 | 10 | 31.487초 | 90/100 |
| 단건 재측정 | 24 | 79.521초 | 22/100 |

10개·단건의 시간은 전체 100개 확보 시간이 아니다. 묶음 축소의 개선 효과와 단건 완주, 시간대·캐시·순서 효과는 미확인이다. 전체 비교를 재현할 경우 같은 key 집합과 전송 조건으로 순서를 교대한다. 한 순회 최소 118회에 인증·재시도 예산을 더하고, 계정 사용량과 제공처 오류 중단 조건을 먼저 확인한다.

재현은 `scripts.probes.ownerclan_batch_comparison`의 무접속 plan을 사용한다. `--execute`는 실제 호출, `--single`은 별도 단건 측정이다. 고정 key·필드 해시와 최초 단건 집계 오류 및 재측정 기록은 `artifacts/experiments/ownerclan-batch-comparison/{measurement,single-measurement,analysis}.json`에 있다.

### 오너클랜 소량 지연 재확인

2026-11-22 단건 대조 3회에서 전송부터 헤더까지 **0.297~1.250초**를 기록했고 모두 정상 반환됐다. 같은 상품의 전날 대조에서는 item·새 Session bulk가 정상, 재사용 Session의 bulk가 HTTP 200과 빈 배열이었다. 순서·캐시·시간·연결 조건이 섞여 Session이 원인인지 미확인이다. 별도 지연 구간은 HTTP 19회에서 1,097개 확보·3개 미확보, 701.536초였다. timeout과 network backoff가 58.2%였지만 정상 응답도 평균 19.746초였다. 지연은 JSON 처리와 DB 저장 전 read 대기에서 관측됐다.

반복 장애 조사 시 실제 시각, 상품 key, query hash, 정상/빈 응답을 함께 대조한다. 근거는 `artifacts/experiments/`의 `ownerclan-latency-recheck/measurement.json`, `ownerclan-query-comparison/{session-measurement,session-analysis}.json`, `ownerclan-detail-latency/analysis.json`과 묶음·병렬 비교 기록이다.

### 오너클랜 호출 정책과 하루 1만 상품 조사

과거 상세 1만 개 표본은 최초 100회에 9,772개, 보완 포함 **9,997개**를 확보했다. 기록된 처리 시간 합계는 453.005초이며 연속 실행의 완료 시간이 아니다. `allItems(first:1)`의 과거 180 RPM 1시간 실측은 10,571시도·10,520성공·51오류였고, 200 RPM 시험에서는 885번째에 제한이 관측됐다. 다른 시점과 쿼리의 결과라 현재 묶음 worker의 계정 한도·리셋이나 처리 시간에 적용할 수 없다.

호출 수 산정은 [Collector 배치당 호출량](API_USAGE.md#collector-배치당-호출량), 운영 속도와 오류별 재개는 [RUNBOOK](RUNBOOK.md#오너클랜-호출-속도와-오류-후-재개), 원시 집계는 [근거 색인](#근거-색인과-복구-위치)을 참고한다.

## 도매매 Private 동기화 재호출

**2026-11-25 02:17 KST 기준, 로컬 IP에서 Private 변경 검색 승인이 필요하다.** `_search`를 최근 24시간·`size=1`·`channel.supply=true`·`no` 내림차순으로 한 번 호출했다. HTTP 200 안에 `result=false`, `401/UNAUTHORIZED`, `승인되지 않은 IP 입니다`가 반환됐다. 같은 환경과 Private 키로 `getItemViewES` v4.0(`market=supply`, 상품번호 `12473769`) 상세 조회는 성공했다. 따라서 상세 조회 성공으로 변경 검색 권한을 판정할 수 없다.

승인 후 성공 응답·시간대·페이지 종료·완전성·호출 한도를 확인한다. 근거는 `artifacts/validation/domeggook-private-sync.json`과 [동기화 원시 기록](#근거-색인과-복구-위치)이다.

## 운영 DB 복원과 통합 실행 준비

2026-11-21 논리 백업을 격리 `collector_operations_copy`에 복원해 점수·운영 migration 네 개의 적용과 재실행 no-op을 확인했다. 상품 5,240·옵션 13,307·관측 5,358·이벤트 294,806·상세 요청 205,268·검색 순위 18,194행의 해시와 sequence가 일치했다. 500-keyset 백필은 전체 5,240개를 대조했고 기존 행 업데이트, orphan, 잘못된 이벤트 연결은 0건이었다. 필수 컬럼·인덱스 검사 통과로 stage1 재적용은 불필요했다.

실제 Runner의 initial→새 job incremental, 실패·재개, 이전 홈 발행본 유지와 중복 실행을 가짜 공급처로 검증했다. 복원 시 pending 184,385개인 사본은 새 점수와 완료 증표가 차단됐다. 작은 검증 DB의 결과이며 운영 잠금, 대규모 인덱스 생성시간, 운영 Spring·외부 API는 별도 검증 대상이다.

### 최신 운영 migration 사전 점검

2026-11-22 읽기 전용 감사 시 DB 용량은 약 391MB였다. 당시 ledger에는 `stage2_storage_contract`와 `drop_payload_based_change_history_20260904`만 있었고, 앱 계정 `collector`는 superuser였다. 이후 로컬 Docker 적용과 Spring 실예약 확인은 [현재 상태](CONTEXT.md#구현과-운영-상태)에 기록한다.

복구점은 `C:/dev/Chozy/backups/migration-preflight-20261122/`의 custom dump·data/config/.env ZIP·비밀번호 제외 역할 정의·SHA manifest다. 격리 DB 복원 후 기존 사본과 스키마·인덱스·전체 행 해시가 일치했다. `--no-owner --no-acl`을 사용했으므로 역할/ACL·로그인 비밀번호·PITR을 별도 검증한다. 감사 시점의 상태는 적용 직전에 다시 확인한다.

근거는 `artifacts/validation/{migration-preflight,migration-backup-restore}.json`, 검토 SQL은 `migration-preflight-plan.sql`, 실행 순서는 [운영 전환](DEPLOYMENT.md#운영-전환-준비와-적용-순서)에 있다.

### DB 권한 분리 검증

2026-11-22 외부 `migration-preflight-20261122/collector.dump`를 새 PostgreSQL16·CPU2/RAM2GiB·localhost55450/collector_operations_copy에 `--no-owner --no-acl`로 복원했다. 운영에는 접속/변경하지 않고 사본에 기존 네 migration과 새 `runtime_budget_guard`, 최소 권한 계획을 적용했다. 구조/정책은 [DATABASE](DATABASE.md#실행-계정과-권한-분리), 배포/복구는 [운영 전환](DEPLOYMENT.md#권한-분리-사본-검증과-배포)가 기준이다.

관리자와 다른 실제 비소유자 LOGIN 두 개에 각각 Collector/Spring NOLOGIN 역할만 부여해 검증했다. 복원 사본과 별도 작은 fixture에서 각24건(총48건)의 금지 작업을 확인했다: DDL/테이블 삭제/TRUNCATE/트리거 해제/role 생성/sequence setval/ledger 변경/예산 직접 수정, Spring의 원본 상품·발행 행 직접 접근, Collector의 완료 추천 행 수정·인증 근거 변경은 권한 오류로 거부됐다. 실제 Runner로 수집→상세→initial 발행→미반환 시 이전 완료본 유지→재개→새 job incremental을 통과했고 Spring 함수 조회가 같은 완료 배치와 일치했다. source HTTP는 fixture이며 외부API0회다.

두 역할의 동시 예약8건에서 한도5건만 reserved·나머지3건 exhausted:day였고 실제 usage5를 보존했다. 차단 함수는 blocked=true만 설정하고 직접 차단 해제/사용량 삭제는 거부했다. 임시 동명 테이블로 예산/조회 함수를 가리는 시도도 통과하지 못했다. 복원 사본의 미완료 상세184,385개는 전후 동일하고 runtime 점수 실행은 `Detail refresh incomplete`로 차단됐다.

근거는 `artifacts/validation/database-access.json`, 새 역할용 SQL은 `database-access-plan.sql`, 재현은 `python -m scripts.rehearse_access`의 무접속 plan이다. 이 시험의 범위는 사본의 DB 권한과 fixture 프로세스다. 실제 연동·권한 전환 상태는 [CONTEXT](CONTEXT.md#구현과-운영-상태)에 있으며, tenant별 권한과 PITR은 별도 검증 대상이다.

## 보존된 성능 검증

별도 PostgreSQL 16·CPU 2/RAM 2GiB·동일 seed/분포/청크100의 합성 측정이며 외부 API 비용은 없다.

| 상품 10,000개 | 최적화 전 | 최적화 후 |
| --- | ---: | ---: |
| 최초 점수 계산 | 181.599초 | 114.562초 |
| 1% 혼합 변경 | 54.836초 | 34.026초 |
| 1% 순수 가격 변경 | 36.528초 | 5.336초 |
| 순수 가격 재계산 상품 수 | 1,850 | 100 |
| 90일 만료 | 90.376초 | 64.380초 |

순위/집합/업무 payload 동일(증분 미변경 상품 asOf/observedAt 보존 차이 제외), DB 증가 +5.0%, Python RSS 표본 +5.8%. 단회 결과이며 모든 자원 지표가 개선된 것은 아니다. 근거는 `collection-pipeline-benchmark/`, `scoring-optimization-benchmark/`이고 before에는 보존된 `baseline_scoring.py`가 필요하다. provenance의 과거 경로는 `artifacts/validation/purpose-names.json`과 대조한다.

### 발행 쓰기 비용의 반복 비교

**채택한 변경은 발행 INSERT에서 충돌 무시를 제거하고, 실행 행 잠금으로 동시 호출을 직렬화한 것이다.** 50만 유효 상품의 합성 데이터에서 INSERT+commit 중앙값이 **9.266초 → 6.764초(-27.0%)**였다. 적용 후 실제 `publish()`+commit은 3회에 **6.600/6.729/6.856초**였고 전체 상품 ID·순위·payload 차이는 0이었다. 재호출 no-op, 동시 호출, 미완료 배치 차단, 이전 발행본 보존, commit 응답 유실 재개는 집중 회귀 63개로 확인했다. [발행 계약](ARCHITECTURE.md#증분과-발행)

비교는 전용 PostgreSQL 16·CPU 2코어·RAM 2GiB·work_mem 8MB에서 동일 합성 payload, 발행 FK와 고유 인덱스 2개, 실행 직전 CHECKPOINT를 유지해 대안별 3회 교대했다. 50만 FK 발행 조건의 기록은 WAL 431.5~443.8MB, heap/TOAST 292.7MB·인덱스 44.1MB였다. 실제 분포·원본 trigger·Spring 동시 조회는 제외했다. 쓰기 비용 비교에서 인덱스·FK별 독립 기여율은 확정하지 못했고, planner/work_mem 변경과 순위 CTE 대안은 채택하지 않았다.

이전 50만 단회 기록은 work_mem 8MB에서 **23.867초**, 64MB에서 **16.741초**다. 측정 조건이 달라 위 개선율의 기준으로 사용하지 않는다. EXPLAIN 밀리초와 벽시계 초는 별도로 읽는다.

재현 도구는 `scripts.benchmarks.publication_costs`와 `publication_conflicts`이며 기본값은 무접속 plan이다. 대안 비교는 비용 fixture를 만든 뒤 `--execute`, 적용 경로 검증은 `--verify-publish`를 추가한다. 근거는 `artifacts/experiments/publication-costs/{results,conflicts}.json`, 과거 탐색은 `publication-profile/profile.json`과 `operations-readiness/publication-{capacity,comparison,comparison-sql}.json`에 있다.

### 1500만 규모와 운영 승인 전 남은 조건

목표 서버 CPU/RAM/디스크·일일 허용시간·Spring 조회 p95·발행 보관 기간은 미확정이다. 현재 fixture의 4GiB/25분 guard를 풀어 1,500만을 실행하지 않는다.

1. 실제 payload 폭p50/p95/p99·제공처/공급사 편중·옵션/90일 이력 fan-out·인증 표본/유효율을 집계한다. NULL·동점·미래 as_of·부적격도 포함한다.
2. 같은 서버/스토리지 조건에서 100만→300만→500만→1,500만으로 확대하며 매 단계 실측으로 다음 시간/공간 중단 gate를 정한다. cold/warm 구분·조건별 최소3회·대안 ABBA. 테스트/백업/다른 benchmark를 동시에 돌리지 않는다.
3. initial, 무변경 전체 발행, 가격만 변경, 공급사 편중/인증/소속/품절 변화, 90일 만료, 대량 합집합과 중단/재개를 측정한다. DB 처리와 별도 API 시간을 합쳐 일일 창을 확인한다.
4. INSERT/완료UPDATE/commit, 실제 INSERT BUFFERS/WAL·checkpoint·temp I/O·락/청크 지연·peakRAM·복제 지연·autovacuum·동시 Spring p95를 기록한다. 전체 집합/동점 순위/payload 해시·미완료 차단·이전 완료본·commit 유실 재개를 확인한다.
5. 용량 예산은 `상시 상품/옵션/90일 이벤트·이력/점수 + 보관 배치 수×실측 배치 + 동시 신규 배치 + peak WAL/복제 지연 + temp + 백업/복원 공간 + 합의된 안전 여유`. 각 heap/TOAST/인덱스를 직접 측정하며 보관 정책 없이는 용량 승인도 보류한다. 선형 환산만으로 운영 가능 판정을 내리지 않는다.

성능 재현 도구는 `scripts.benchmarks.pipeline/scoring/verify_scoring/operations/publication/publication_profile/publication_costs/publication_conflicts`다. 기본 plan과 guard를 먼저 확인한다. pipeline 계열은 localhost55449·label `chozy.collector-benchmark=true`·C: 여유30GiB·RAM4GiB·DockerFS10GiB·volume4GiB·1500초를 검사한다. 기존 50,000 확대는 예상1200초 gate에서 거부됐다. 전용 서버 예시는 아래이며 재실행은 새 서버/DB, 과거 집계를 외부 보존한 후 수행한다.

```powershell
docker run --name chozy-publication-profile --label chozy.collector-benchmark=true --cpus 2 --memory 2g --publish 127.0.0.1:55449:5432 --env POSTGRES_DB=collector_stage1_test --env POSTGRES_PASSWORD=collector_benchmark_only --detach postgres:16 -c shared_buffers=256MB -c work_mem=8MB -c max_wal_size=512MB -c shared_preload_libraries=pg_stat_statements -c track_io_timing=on
python -m scripts.benchmarks.publication_profile
```

실행은 승인된 범위에서 `--execute`를 추가한다. publication_profile은 새 schema만 사용하며, operations/publication은 각각의 전용 container명과 1,000개 fixture를 전제로 한다. 원래 재현 조건은 집계/provenance와 대조한다.

## 근거 색인과 복구 위치

구형 쿠팡 키워드 검색의 8월 산출물 5개는 작업공간의 `backups/retired-coupang-keyword-search-20261126/`에 보관했다.

아래 경로는 별도 표기가 없으면 `artifacts/experiments/` 상대경로다. 대량 원본은 저장소 밖, 일반 예시는 공급처별 최대 5개, 임시 파일은 실험별 scratch에만 둔다. JWT/비밀번호를 결과 로그에 출력하지 않는다.

| 조사 | 보존 근거 |
| --- | --- |
| 일일 변경량 | `daily-change-2026-11-20/owner-history-followup/analysis.json`: 2026-11-19고유 변경 상품 104,251개·중복 제거 사건 153,614개. 전체 분모 미확인으로 변경률 산출 불가 |
| 과거 상세 1만 | `owner-items-batch-20261120-130311/analysis.json`, 원본은 외부 retained-originals |
| API/query/누락/Session | `ownerclan-query-comparison/`의 plan, small/batch/missing/session 측정·analysis·code-history-audit |
| 공식 호출 정책 | `ownerclan-api-policy/sources.json`, rate/detail-measurement, analysis. PDF 원본 [Seller API 매뉴얼](references/OwnerclanAPI_Seller_Manual.pdf) |
| 지연/병렬 비교 | `ownerclan-detail-latency/analysis.json`, `ownerclan-batch-size-comparison/measurement.json`, 과거 E2E `ownerclan-e2e/` |
| migration/정합성 | `artifacts/validation/migration-rehearsal.json`, replay, operations-copy-integrity, operations-backup, migration-preflight, migration-backup-restore |
| 동기화/과거 제한 | `domeggook-private-rate/analysis.json`, `domeggook-private-sync/20261119-223214.json`. 오래된 일일 환산의 단위 불일치는 근거에서 제외 |

외부 복구점은 `C:/dev/Chozy/backups/` 아래의 `collector-cleanup-20261120-133841/retained-originals/`(대량 원본), `collector-layout-cleanup-20261120-222336/`(artifacts/sources-before.zip·status/patch), `collector-purpose-names-20261120-224447/`(이름 변경 전), `docs-consolidation-20261122/documents-before.zip`(이번 문서 정리 전)이다. CRC/hash와 layout-cleanup.json·purpose-names.json을 대조하고 별도 디렉터리에 복원해 필요한 파일만 비교한다. 현재 source/data/log/lock을 일괄 덮어쓰지 않는다.
