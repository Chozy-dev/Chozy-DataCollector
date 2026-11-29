# 수집 실행과 복구

통합 운영 진입점은 `python -m product_data_collector.operations`다. 기본은 오프라인 계획이며 `--execute`와 명시적인 DSN 없이는 DB·API를 실행하지 않는다. 운영 준비 상태는 [CONTEXT](CONTEXT.md)를 확인한다.

## 설정

프로젝트 루트 `.env.example`을 `.env`로 복사해 로컬 값을 설정한다. 실제 값과 검토한 운영 YAML은 Git에 넣지 않는다. 로컬 설정 이름은 `*.local.yaml` 또는 `operations.reviewed.yaml`을 사용한다.

| 영역 | 환경변수 |
| --- | --- |
| PostgreSQL 기존 수집기 | `POSTGRES_ENABLED/HOST/PORT/DB/USER/PASSWORD` |
| 오너클랜 | `OWNERCLAN_USERNAME/PASSWORD/ENV` |
| 도매매 | `DOMEGGOOK_PRIVATE_API_KEY` (통합·독립 Private 수집), `DOMEGGOOK_OpenAPI_KEY` (기존 Open 수집) |
| 쿠팡 | `COUPANG_ACCESS_KEY/SECRET_KEY` |
| 네이버 검색광고 | `NAVER_AD_API_KEY/SECRET_KEY/CUSTOMER_ID` |
| 네이버 API HUB | `NAVER_HUB_KEY_ID/KEY` |
| 통합 운영·migration | `--dsn-env`로 이름을 지정한 DSN 환경변수 |

네이버·통합 실행기·migration·scoring CLI에는 환경변수를 실행 프로세스에 명시적으로 공급한다. 통합 실행기의 기존 공급처 로더는 `.env`를 읽을 수 있다. 독립 도매매 `sync_cli`는 기존 `DOMEGGOOK_PrivateAPI_KEY`도 받는다. 설정 예제는 `product_data_collector/operations/example.yaml`, `coupang_API/config/best.example.yaml`, `naver_API/season.example.yaml`이다. 빈 카테고리·예산·REVIEW_REQUIRED 값은 검토해 채운다.

```powershell
python -m product_data_collector.operations plan --config product_data_collector/operations/example.yaml
```

예제의 schedules는 비어 있고 automatic_enabled=false다. 실제 KST 시각·주기·계정·호출 예산은 별도로 정한다.

## 로컬 DB와 schema 준비

아래는 `.env`의 로컬 DB를 실제로 시작·초기화하는 명령이다. `check_postgres.py`는 단순 ping과 함께 빈 DB의 공통 schema를 초기화한다.

```powershell
docker compose up -d postgres
python scripts/check_postgres.py
python -m product_data_collector.persistence.migrations --plan
```

기존 DB는 [DATABASE의 순서](DATABASE.md#migration과-백필)로 필요한 migration을 검토·적용한다. 일반 수집 startup은 자동 migration하지 않는다. 예를 들어 검토한 DSN이 REVIEWED_COLLECTOR_DSN에 공급되어 있을 때:

```powershell
python -m product_data_collector.persistence.migrations --apply stage2_storage_contract --dsn-env REVIEWED_COLLECTOR_DSN
python -m product_data_collector.persistence.backfill --dsn-env REVIEWED_COLLECTOR_DSN --name current-v2 --batch-size 500 --max-batches 1
python -m product_data_collector.persistence.backfill --dsn-env REVIEWED_COLLECTOR_DSN --verify --after-id 0 --batch-size 500
```

백필은 같은 name으로 반복하고 대조는 출력 next_id로 이어간다. 실패 시 신규 테이블을 삭제해 되돌리지 않는다. 구형 저장 경로 복귀가 필요하면 새 이벤트 worker를 중단하고 검토된 `COLLECTOR_STORAGE_VERSION=1` 경로를 사용한다. 이 설정만으로 새 기능의 전체 rollback이 되는 것은 아니다.

[운영 전환·DB 사본 검증·권한 배포](DEPLOYMENT.md)는 배포 절차를 따른다.

## 통합 실행

검토한 설정·선행 schema·자격증명이 준비된 환경에서 사용한다. 아래 날짜는 CLI 형식 예시이므로 실제 슬롯으로 바꾼다.

```powershell
python -m product_data_collector.operations policy --config operations.reviewed.yaml --dsn-env REVIEWED_COLLECTOR_DSN --execute
python -m product_data_collector.operations run --task ownerclan-bootstrap --at 2026-11-20T00:00:00+09:00 --config operations.reviewed.yaml --dsn-env REVIEWED_COLLECTOR_DSN --execute
python -m product_data_collector.operations run --task ownerclan --at 2026-11-20T09:00:00+09:00 --config operations.reviewed.yaml --dsn-env REVIEWED_COLLECTOR_DSN --execute
```

일일 task는 `domeggook`, `ownerclan`, `coupang`, `naver`, `comparison`이다. 상품 source에는 `*-bootstrap`, `*-discovery`, `*-recovery`도 있다. source별 수집·상세 완료 뒤 점수와 발행을 진행한다. 초기 점수는 scoring_mode=initial, 완료 후 새 작업부터 incremental을 사용한다. 같은 미완료 job의 설정을 바꾸어 재개하지 않는다.

도매매 bootstrap 완료는 목록 순회 완료다. startedAt부터 적재 종료 이후까지 별도 sync catch-up을 수행해야 한다. Private 미승인 기간은 미확인 구간으로 남긴다. 장기 적재 중에도 피드 보존 기간을 넘기지 않아야 한다.

자동 실행은 검토한 schedules와 automatic_enabled=true를 설정한 뒤 시작한다.

```powershell
python -m product_data_collector.operations schedule --config operations.reviewed.yaml --dsn-env REVIEWED_COLLECTOR_DSN --execute
```

### 공동 호출 예산

`(account, api)`별 second/minute/hour/day/month 상한과 `min_interval`을 설정한다. [외부 API 호출 한도](API_USAGE.md#외부-api-호출-한도)와 [운영 적용](DEPLOYMENT.md#운영-공동-호출-예산-적용)을 따른다. HTTP 시도 전 별도 트랜잭션에서 `reserve_api_call`을 commit한다. 실패·timeout·commit 응답 불명은 사용량에 남고 재시도에는 다시 예약한다. HTTP 403/429 및 확인된 공급사 본문 호출 제한은 공통 상위 정책이 있으면 그 정책을 차단하고 중단한다.

같은 공급사 한도를 공유하는 Spring과 Collector 경로에는 같은 DB와 `(account, api)`를 설정한다. `require_platform_budget=true`는 미연동 상태를 거부한다. 모든 공유 호출 경로가 예약을 사용하는지 확인한 뒤 `platform_integrated=true`를 설정한다. 개발 검증과 운영 적용 상태는 [CONTEXT](CONTEXT.md#구현과-운영-상태)에 있다.

개별 CLI·조사 도구를 운영 계정으로 실행할 때는 `COLLECTOR_REQUIRE_SHARED_BUDGET=true`, `COLLECTOR_SHARED_BUDGET_DSN` 및 `COLLECTOR_{COUPANG,NAVER,OWNERCLAN,DOMEGGOOK}_BUDGET_ACCOUNT` 중 사용하는 공급사 별칭을 주입한다. 환경값은 통합 YAML 및 Spring과 일치해야 한다. 운영 이미지와 Compose 수집 서비스는 공동 예산을 요구한다. 독립 실행에서 필수 DSN·별칭이 없으면 해당 공급사 HTTP 전에 중단한다. 개발용 자체 예산은 공동 예산 강제가 없는 개발 환경에 한한다.

## 중단과 복구

오너클랜의 null·빈 배열·미반환·재시도 소진은 정상 완료나 삭제 신호가 아니다. 상세 요청의 requested/completed 버전·retry·next_retry_at을 보존하고, 실패 직후 같은 key를 강제로 반복하거나 완료 버전을 수동으로 올리지 않는다. 정상 상품은 이미 commit됐을 수 있으므로 전체 결과를 롤백하거나 초기화하지 않는다. 통합 실행은 상세 미완료이면 점수·발행 단계로 넘어가지 않는다. 직접 점수 CLI도 운영 migration 유무와 관계없이 미완료 상세가 있으면 새 실행/발행을 거부하도록 보강했다. 이전 정상 발행본은 유지한다. [격리 검증과 확인된 결함](VALIDATION.md#오너클랜-실패재개-및-발행-안전성-격리-검증)을 따른다. 이 검사는 운영 migration·입력 보호 배포를 대신하지 않는다.

| 상태·상황 | 조치 |
| --- | --- |
| paused | 예산·시간·범위 제한과 남은 상세 요청을 확인하고 같은 scope로 재개 |
| failed | error·cursor·요청 버전을 확인하고 원인 해결 후 재개 |
| running인데 프로세스 없음 | 완료로 수정하지 않고 재실행하여 DB session lock과 checkpoint로 소유권 재확인 |
| 입력 revision·설정 scope 변경 | 기존 결과를 섞지 않고 새 job/run으로 교체 |
| 인증·403/429·영구 상세 오류 | 원인을 해결한 뒤 차단 또는 해당 요청 next_retry_at을 운영자가 재설정 |

```powershell
python -m product_data_collector.operations status --config operations.reviewed.yaml --dsn-env REVIEWED_COLLECTOR_DSN --execute
python -m product_data_collector.operations retry --job-id '<기존-id>' --config operations.reviewed.yaml --dsn-env REVIEWED_COLLECTOR_DSN --execute
python -m product_data_collector.operations supersede --job-id '<기존-id>' --replacement-id '<새-id>' --config operations.reviewed.yaml --dsn-env REVIEWED_COLLECTOR_DSN --execute
```

retry는 같은 scope·기준시각을 유지한다. supersede는 기존 실패 기록을 남기고 새 작업을 만든다. 새 작업은 수집부터 다시 검증한다. SIGINT/SIGTERM 후 진행 중 요청·청크가 정리될 시간을 주고 강제 종료된 경우 마지막 commit/checkpoint부터 재개한다.

오너클랜 daily는 `incremental-state.json`의 pendingHistory, bootstrap/backfill은 별도 상태 파일을 사용한다. 도매매 새 경로는 지정한 state-dir의 고정 범위·searchAfter·예산을 보존한다. 기존 Open 경로는 discovery/detail/recent 상태 파일을 사용한다. 쿠팡 best·네이버·scoring은 DB manifest/ledger에서 재개한다. 상태와 원본 이력을 삭제해 실패를 숨기지 않는다.

오너클랜 daily/refresh와 통합 실행기는 최대 100개 묶음 상세 worker를 사용한다. --limit는 HTTP 호출 수가 아니라 처리할 상품 수다. 누락 key만 한 번 보완하며, 계속 누락되면 pending과 원인을 보존한다. 처리 중 중단되면 완료 상품은 유지하고 미완료 상품은 기존 lease 만료·next_retry_at 이후 같은 모드로 재개한다. 이번 전환에 새 migration은 없다.

기본 status는 최근 작업·경고·발행·예산·DB 통계를 반환한다. status_full=true는 상세 대기·queue·결측·coverage 집계를 추가하므로 큰 테이블의 상시 poll에는 사용하지 않는다. ops_alerts는 outbox이며 실제 알림 전달과 scheduler 외부 감시는 별도 연동 대상이다.

## 제한된 표본으로 수집·점수·순위 측정

Collector 루트에서 아래 명령으로 두 공급처의 표본을 한 번씩 측정한다.

```powershell
python -m product_data_collector.operations.sample --run-id bedtime-rpm --minutes 360 --execute
python -m product_data_collector.operations.sample --run-id bedtime-rpm --status
```

오너클랜만 새로 측정할 때는 새 ID와 `--source ownerclan`을 지정한다. 최초와 변경분 단계의 자동 재시도 횟수는 각각 계산한다. 최초 표본이 타임아웃으로 미완료여도 계정 차단이나 실행 중지 신호가 없으면 변경분 표본을 별도로 시도한다.

```powershell
python -m product_data_collector.operations.sample --source ownerclan --run-id ownerclan-retest --pages 100 --minutes 360 --execute
python -m product_data_collector.operations.sample --run-id ownerclan-retest --status
```

응답이 불안정한 계정을 처음 재확인할 때는 실제 수집 호스트에서 오너클랜만 낮은 상한으로 실행한다. 먼저 계정의 다른 사용량과 공동 예산이 준비됐는지 확인한다. 아래 기준 시험은 최초·일일 각각 최대 12페이지를 조회하고, 두 단계의 총 실행 시간은 30분으로 제한한다. 오너클랜 설정의 페이지 크기가 500이면 일일 조회 상한은 이력 6,000건이며, 고유 상세 대상 수는 결과에서 확인한다.

```powershell
python -m product_data_collector.operations.sample --source ownerclan --run-id ownerclan-baseline --pages 12 --minutes 30 --ownerclan-rpm 12 --ownerclan-timeout 30
# 계획과 현지 환경을 확인한 후 같은 명령에 --execute를 추가한다.
python -m product_data_collector.operations.sample --run-id ownerclan-baseline --status
```

RPM 옵션은 이 실행의 요청 시작 간격을 제한하며 DB의 계정 공동 예산도 계속 적용된다. 목록·이력 타임아웃을 30초로 설정해도 묶음 상세의 읽기 타임아웃은 45초 이상이다. 비교 실험에서는 수집 호스트와 비교 대상 외의 설정을 고정하고 새 실행 ID를 쓴다. 일일 비교에는 이전 결과의 `requestedChangeWindow.to`를 `--ownerclan-window-end`에 전달해 같은 24시간 범위를 조회한다. [다음 오너클랜 실측 계획](OWNERCLAN_API_TEST_PLAN.md#다음-실측-설정-비교와-지속-처리량)을 따른다.

`--execute` 없이 실행하면 무접속 계획을 출력한다. 기본과 최대는 공급처별·작업별 각 100페이지와 실행 360분이다. 작업이 완료되면 즉시 종료한다. 도매매는 페이지당 최대 100개, 오너클랜은 기본 500개다. 따라서 최초/일일 도매매는 각각 최대 1만 상품, 오너클랜 최초는 최대 5만 상품, 일일은 최대 5만 이력 건이다. 이력의 고유 상품 수, 실제 응답 속도와 차단 여부에 따라 실행 시간은 달라진다. 상품, 점수, 순위는 별도의 로컬 `collector_nightly_sample` DB에만 저장하며, 공유 API 예약은 기존 로컬 DB를 사용한다.

최초 표본 수집과 점수 계산을 끝낸 뒤 직전 24시간 범위의 변경분 일부를 읽는다. 변경분 수집, 점수 재계산, 순위 발행 시간을 따로 기록한다. 시간을 초과하면 부분 보고서를 유지한다. 표본 기준 순위 저장과 운영 전체 순위 발행의 소요 시간은 각각 검증해야 한다. 도매매는 API가 전체 검색 결과 수를 제공할 때 표본 수집 처리량에서 전체 수집 시간을 환산한다.

오너클랜 최초 목록·변경 이력·상세는 실행 시작부터 80 RPM을 사용한다. 인증은 20 RPM 상한이고, 같은 로컬 계정의 모든 호출은 합산 80 RPM 상한을 공유한다. 도매매는 합산 100 RPM이다. 오너클랜의 일시적 오류와 상세 누락 재확인은 60초 간격이다. 공급사가 더 긴 대기를 명시한 경우 그 시각을 준수하고 명시적인 계정 제한은 공동 예산 차단 절차를 따른다.

표본의 오너클랜 목록 페이지와 이력 수집은 최초 실패 후 최대 두 번 재시도한다. 이력은 이미 저장한 페이지 이후부터 재개한다. 상세는 다른 준비된 상품을 먼저 처리하고, 재시도 시각이 남은 상품은 실행 시간 안에서 다시 처리한다. 상품별로 세 번 실패하면 자동 재시도 대상에서 제외하며 한도를 모두 소진한 상세는 보고서의 `exhaustedCount`에 남긴다.

보고서는 `artifacts/measurements/supplier-sample/<run-id>/`의 `run.json`과 공급처별 JSON에 남는다. 실행한 ID를 사용해 `python -m product_data_collector.operations.sample --run-id <run-id> --status`로 확인한다. 전체와 공급처별 `elapsed`는 시:분:초로 표시한다. `outcomes`와 `collectionResults`에서 완료 여부·페이지 상한 도달·실패·남은 상세 건수를 확인한다. 최초 수집은 `initial_collection`, 초기 점수는 `initial_scoring`을 본다. 변경분은 도매매의 `incremental_collection` 또는 오너클랜의 `incremental_history`와 `incremental_details`를 합한다. 이어 `incremental_scoring`과 `incremental_publication`을 따로 읽는다. 단계별 `errorsByReason`과 `lastError`에서 관측된 오류 유형·횟수·최근 시각을 볼 수 있다. `activeSeconds`와 `retryWaitSeconds`는 작업 및 대기 시간이다. 발행 시간에는 순위 정렬과 DB 저장이 포함된다.

결과 정리 시 실행 ID, `requestedChangeWindow`, RPM 설정, 실제 확정 건수, HTTP 시도·실패, 재시도 대기와 단계별 시간을 [VALIDATION](VALIDATION.md)에 남긴다. 단계가 시작되지 않았거나 실패했으면 미측정 또는 부분 결과로 표시한다. 도매매 전체 수집 환산값 `estimatedFullCollectionSeconds`는 표본의 실효 처리량과 API 집계에 따른 추정치다. 오너클랜 변경 이력 건수와 상세 상품 건수는 단위가 다르다.

## 야간 수집·점수·홈 반영 측정

이 절차는 실제 전체 수집용이다. 표본 검증은 앞 절의 `operations.sample`을 사용한다.

저장소 루트에서 실행한다. 검토된 `operations.reviewed.yaml`이 필요하다. 새 환경에서는 `product_data_collector/operations/example.yaml`을 복사하고 두 공급처의 `account`를 기존 공동 예산 별칭으로 지정한다. 도매매 `provider_timezone`은 이 시험에 사용한 `Asia/Seoul`, `state_dir`는 기존 체크포인트 경로를 사용한다. 최초 실행에서 도매매 증분 기준은 Private bootstrap의 시작 시각을 따른다. 기존 카탈로그에서 증분을 시작하는데 bootstrap·sync 체크포인트가 없다면 `initial_start`에 확인한 ISO 기준 시각을 넣는다.

이 진입점은 DB 설정이나 권한을 설치하지 않는다. 현재 저장 스키마, 점수·운영 마이그레이션 및 공유 예산 정책이 준비돼 있어야 한다. 도매매는 `private`, 오너클랜은 `default`와 `auth` 정책을 사용한다. `NIGHTLY_COLLECTOR_DSN`에는 대상 Collector 런타임 계정의 DSN을 주입한다. 오너클랜 최초 적재의 기존 `POSTGRES_*` 설정도 같은 호스트·포트·DB·사용자를 사용해야 한다. 도매매·오너클랜의 실제 자격증명은 환경변수 또는 로컬 `.env`로 읽는다. 같은 DB와 체크포인트를 쓰는 기존 수집 스케줄을 먼저 중지한다.

```powershell
# 환경에 실제 런타임 DSN을 설정한다. 이미 주입됐다면 생략한다.
$env:NIGHTLY_COLLECTOR_DSN = '<검토된 Collector DSN>'

# 무접속 계획 확인
python -m product_data_collector.operations.nightly --mode initial --run-id first-night --config operations.reviewed.yaml

# 최초 실수집 → 적재 중 변경분 따라잡기 → 초기 점수 → 순위 발행 → 홈 조회
python -m product_data_collector.operations.nightly --mode initial --run-id first-night --config operations.reviewed.yaml --hours 12 --home-url http://localhost:8080 --full-catalogue --execute

# 실행 중 또는 중단 후 다른 터미널에서 확인
python -m product_data_collector.operations.nightly --run-id first-night --status

# 초기 발행 완료 후 새로운 ID로 일일 변경분 측정
python -m product_data_collector.operations.nightly --mode incremental --run-id daily-night --config operations.reviewed.yaml --hours 8 --home-url http://localhost:8080 --full-catalogue --execute
```

Spring이 별도 호스트에 있으면 `--home-url`에 해당 주소를 준다. 옵션을 생략하면 DB의 홈 읽기 함수까지 검증한다. HTTP 검증은 같은 발행 시각과 상위 상품 ID·순위를 대조한다. `--source domeggook` 또는 `--source ownerclan`으로 한 공급처만 선택할 수 있다. 복구 시 같은 저장소·DB·공급처·모드·설정·run ID로 동일 명령을 재실행한다. `--hours`는 재실행마다 새로 적용되는 상한이다. 시간 제한이나 Ctrl+C에서는 진행 중인 요청·트랜잭션이 끝난 뒤 마지막 커밋된 위치를 보존한다. 종료 코드 2는 공급처 하나 이상이 미완료임을 뜻한다.

기본 설정 파일은 `operations.reviewed.yaml`이고 `--local-db`는 기존 `.env`의 루프백 `POSTGRES_*` 설정을 사용한다.

두 공급처는 따로 진행하고 점수·발행은 기존 DB 잠금에 맞춰 직렬로 실행한다. 도매매 검색·상세는 합산 100 RPM을 사용한다. 오너클랜은 표본과 같은 API별 속도 설정과 60초 재시도 간격을 적용한다. 공유 예산이 더 낮으면 그 제한이 적용된다. 도매매의 일시적 HTTP 오류 확인은 90초와 15분이고, 상세 누락을 한 번 보완한 뒤 전체 상세가 확인된 페이지까지 체크포인트를 남긴다. 오너클랜의 실패한 상세는 버전별 재시도 대기열에 남기고 다른 준비된 묶음을 진행한다. 공급사가 더 긴 `Retry-After`를 명시하면 그 시각을 따른다. 403·429 또는 본문의 명시적인 제한은 기존 공동 예산 차단을 유지하며, 원인이 해소되고 운영자가 정책 차단을 해제한 뒤 같은 명령으로 재개한다. Chozy 내부 기간 예산 소진은 해당 구간 경계까지 기다린다.

`artifacts/measurements/supplier-nightly/<run-id>/`의 공급처별 JSON은 확정 처리 건수, HTTP 시도, 단계별 활동·재시도 대기 시간, 확인된 전체 건수가 있는 구간의 ETA를 담는다. 추정은 관측 처리량을 바탕으로 하며 변동이 큰 API·장기 중단·미측정 점수나 발행 단계에 전체 소요 시간을 부여하지 않는다. 도매매의 대상 건수는 첫 검색 응답의 `totalCount`다. [도매매 공식 명세](https://openapi.domeggook.com/ko/articles/상품정보-동기화-6b5f900f)

## 공급처별 명령

### 오너클랜 호출 속도와 오류 후 재개

제공처 안내는 [API_USAGE](API_USAGE.md#외부-api-호출-한도), 시도·확보 수는 [VALIDATION](VALIDATION.md#오너클랜-호출-정책과-하루-1만-상품-조사)에 있다. 아래 수치는 내부 운영 권고로, 배포 전 계정 상태와 함께 검토한다.

- 회복 확인은 계정 합산30RPM 이하, 정상 확인 후 권고60RPM(worker1·최대100개). 120RPM은 공동사용/정상응답을 확인한 뒤 별도 지속 검증할 후보일 뿐이다. 응답이 느리면 시작 간격을 응답 뒤 추가로 매번 더하지 않는다.
- 11월 28일 시험은 20RPM 설정에서도 최초 목록과 100개 상세에 읽기 타임아웃을 관측했다. 최초 목록은 90초 후 회복했고, 같은 상세 묶음은 90초 후 다시 타임아웃됐다가 그 실패에서 15분 대기한 뒤 회복했다. RPM을 올리기 전에 워커 1개로 실제 목록·이력·상세가 연속 완료되는지 확인한다. [최근 회복 실측](VALIDATION.md#공급처-api-속도와-오류-후-회복-실측)
- HTTP시도/실패/보완/retry/인증과 Spring/외부호스트 사용을 함께 센다. JWT 재발급이 예산을 초기화하지 않는다. 최근 단건 성공으로 대량 회복·50개 축소·병렬 증가 효과를 확정하지 않는다.
- `itemHistories(first:1000, 고정구간/after)→고유key→100개상세`의 event/commit/checkpoint·누락 대조를 유지한다. 고정key의 최신상세만 필요하면 직접묶음과 비교하고, 최초key발견은 allItems(최대1000)를 사용한다. 둘을 같은 처리량으로 환산하지 않는다.

| 오류 | 중단/재개 |
| --- | --- |
| 429/GraphQL quota | 계정 전체 새 요청중단. Retry-After 숫자/HTTP-date·명시reset이 있으면 `max(90초, 해당대기)+0~10초jitter` 후 운영자 단일확인. 긴 값을90/300초로 자르지 않음 |
| 제한 대기정보 없음 | 90→180→360초 뒤 각1회만 확인. 계속제한이면 자동재개 중지·계정문의. 성공해도 이전속도 절반 이하/최대30~60RPM |
| 403 | 고정대기초 없음. 권한/승인/IP/WAF 원인을 해결하기 전 반복하지 않음. 제공처가 일시quota/reset을 명시한 경우만 그 시각 이후확인 |
| 시간/일 예산초과 | 명시reset까지 대기. reset미상은 문의/운영확인, 정각/KST자정 초기화 추정금지 |
| timeout/502/503/504 | 429와구분. Retry-After존중, 없으면90초이상 뒤1회확인. 근접확인에서 재발하면중지하고15분이상 후 재확인. 공식복구시간 실측값은 아님 |

공동 예산에서 차단한 계정은 운영자가 원인을 확인한 뒤 해제한다. 야간 실행기는 일시적 오류의 대기와 재개를 지원한다. legacy client의 Retry-After는 숫자와 설정 상한만 지원한다. 표준 근거는 [Retry-After/403](https://www.rfc-editor.org/rfc/rfc9110.html)과 [429](https://www.rfc-editor.org/rfc/rfc6585.html#section-4)다.

조사 도구는 기본 무호출계획, execute만 실제호출이다. 실행 전 local수집/계정사용·이번예산·중단조건을확인하고 기존결과의 우발재실행을 피한다. 진단별 과거 승인횟수는 새실행예산으로 전용하지 않는다. 첫timeout/제한/불완전반환 중단의 진단과 업무worker의 제한보완을 구분한다.

```powershell
python -m scripts.probes.ownerclan_live_e2e --bounded-recovery
python -m scripts.probes.ownerclan_session_probe
```

live_e2e는 실제 변경 피드 앞부분의 약 5,000개 key 표본을 대상으로 event→상세→점수→발행→SQL 조회를 연결한다. 별도 label의 PostgreSQL, localhost55449·collector_stage1_test만 사용한다. 전체 하루 피드·운영 checkpoint·Spring 완료로 간주하지 않으며 90일 coverage나 공급사 인증을 만들지 않는다. 계측 controller는 미반환으로 나머지 수집을 차단하지 않는다. 실제 worker가 누락1회 보완, 미완료/재시도 보존과 다음 묶음 진행을 담당한다. 네트워크/제공처 오류 및 호출/시간 상한은 별도 중단 조건이다. 전체 시도 후 pending이 남으면 새 점수/발행 차단을 확인한다. `--bounded-recovery`는 호환 옵션이며 같은 동작이다. 인증·조회·시간 상한과 계정 미확인 항목은 결과 JSON에 기록한다. 재실행에는 새 전용 서버와 기존 결과 보존이 필요하다.

개별 동작 확인·수동 복구용이다. **오너클랜과 기존 도매매의 `--dry-run`은 실제 API를 호출한다.** 네트워크 없는 검증은 pytest를 사용한다.

| 대상 | 명령 |
| --- | --- |
| 오너클랜 | `python -m ownerclan_API --mode bootstrap/daily/refresh/discovery/recovery/backfill` 중 모드 하나 선택 |
| 도매매 새 경로 | `python -m domeggook_API.workflows.sync_cli --help` |
| 도매매 기존 Open 경로 | `python -m domeggook_API --mode full` 또는 `--mode daily` |
| 쿠팡 best 계획 | `python -m coupang_API --config coupang.best.local.yaml --date 2026-11-20 --dsn-env COUPANG_BEST_DSN` |
| 네이버 계획 | `python -m naver_API --config naver.season.local.yaml --date 2026-11-20 --dsn-env NAVER_SEASON_DSN` |

쿠팡·네이버 계획에 실제 호출·저장을 선택하려면 --execute를 추가한다. 도매매 Private sync는 승인 후 확인한 provider-timezone과 초기 start를 지정하며 미완료 재개 시 범위를 바꾸지 않는다. 오너클랜 legacy-categories는 명시적으로 선택하는 기존 경로다.

도매매 동기화의 현재 진입점은 `domeggook_API.workflows.sync_cli`다. 기존 `domeggook_API.workflows.stage4_cli` 명령과 `stage4` import는 같은 구현으로 연결하는 호환용 파일로 남겼다. 새 설정·명령에는 기능 이름을 사용한다. 기존 설정의 `data/state/stage4`는 재개 데이터 경로이므로 이름만 바꾸어 새 작업을 시작하지 않는다. Compose command와 현재 실행 중인 수집 컨테이너의 시작 명령은 변경하지 않았다.

### 도매매 일일 동기화

1. 운영 실행 호스트에서 Private 키와 등록 IP로 검색이 성공하는지 확인한다. 통합 설정의 `sources.domeggook`에 기존 `state_dir`, `provider_timezone`, `initial_start`, `private_rpm`과 계정 예산을 설정한다. 11월 27일 실측은 로컬에서 KST 기준 요청값으로 성공했다. 운영 시간대와 허용 호출량은 실제 환경에서 확인한다. [호출 계약](API_CONTRACTS.md#private-상품-검색과-상세)
   11월 28일에는 검색·ES 상세 합산 120 RPM 설정에서 실제 108.3 RPM으로 65초간 118회가 성공했다. 합산 90 RPM 설정에서 최초·일일 경로별 5분 검증을 통과했다. 운영 호스트·공유 예산·시간 및 일 쿼터를 확인한 뒤 장시간 시험의 시작 후보로 사용한다. 429 회복 시간은 미측정이다. [속도 실측](VALIDATION.md#공급처-api-속도와-오류-후-회복-실측)
2. 최초 적재·신규 발견·복구와 일일 동기화 모두 Private 검색과 `getItemViewES` 권한을 사용한다. Open 카테고리 체크포인트에서 전환할 때는 Private 첫 페이지부터 읽는다. 첫 통합 일일 동기화는 Private bootstrap의 `startedAt`부터 변경분을 읽는다. Private bootstrap 상태가 없으면 `initial_start`를 사용한다. 독립 CLI는 `--state-dir`과 두 API가 공유하는 운영 예산 `--private-daily-budget`, `--private-rpm`을 받는다. 첫 독립 `sync`에는 시간대 오프셋이 포함된 `--start`와 `--provider-timezone`을 지정한다.
3. 미완료 실행은 같은 `sync.json`으로 잇는다. 기존 범위·시간대·페이지 크기를 유지하고 독립 CLI 재개에는 `--start`·`--end`를 생략한다. 마지막 완료 범위와 상세 저장 결과를 함께 확인한다. 별도 장애 구간이나 검색에서 빠진 종료·채널 이탈·삭제는 원본 신호와 필요 시 별도 복구 조회로 확인한다.

## 개발 도구와 배포

| 경로 | 용도 |
| --- | --- |
| `scripts/run_collectors.py`, `run_daily_collector.py` | 오너클랜·도매꾹 개발·표본 실행 |
| `scripts/check_postgres.py` | 로컬 DB 확인·공통 초기화 |
| `scripts/export_product_lookup.py` | 오너클랜·도매매 상품과 최신 완료 쿠팡 베스트 발행본을 CSV·JSONL로 내보내기 |
| `scripts/probes/` | 실제 API·변경 피드·묶음 상세 조사. 실행 전 각 --help와 호출 범위를 확인 |
| `scripts/benchmarks/` | 전용 PostgreSQL 합성 부하·전후 비교. [검증 절차](VALIDATION.md) 참조 |

응답 형식 확인용 상품 예시는 artifacts/samples/에 제공처별 최대 5개만 보관한다. 고정 카테고리 조사 도구의 기본도 5개 카테고리×상품 1개다. 과거 대량 조사를 재현할 때는 외부 백업을 작업 디렉터리에 복원하고, 이력·집계 도구에는 --input-dir, 1만 상품 묶음 실측 도구에는 --source로 원본을 지정한다. 소량 예시를 전체 피드·성능 검증의 입력으로 사용하지 않는다.

`python -m scripts.export_product_lookup --platform coupang`은 PostgreSQL에서 기준일이 가장 최근인 완료 발행본만 읽는다. 여러 카테고리에 나온 상품은 가장 높은 순위의 행을 남긴다. `--platform`을 생략하면 공급처 상품도 함께 내보낸다. 베스트 migration 적용 전이나 완료 발행본이 없을 때 쿠팡 행은 0개다.

Compose 기본 기동은 PostgreSQL만 실행한다. `data-collector`는 `collectors` profile에 있으며, 명시적으로 켜도 Python 대기 프로세스만 실행한다. 컨테이너 기동은 API 호출·DB 초기화·수집을 실행하지 않는다. 통합 운영 이미지는 별도 Dockerfile을 사용한다.

```powershell
docker compose up -d
```

기존 개발 wrapper로 실제 수집할 때만 다음 명령을 명시적으로 실행한다. 오너클랜 이후 도매매를 수집하며 기존 상태에서 재개한다. 실행 전에 계정 예산과 다른 수집 실행 여부를 확인한다.

```powershell
docker compose run --rm data-collector sh -c "pip install --no-cache-dir -r requirements.txt && python scripts/run_collectors.py"
```

DB 초기화가 필요한 경우에는 위의 로컬 DB 준비 절차를 별도로 따른다. 수집 명령에 DB 초기화나 migration을 자동으로 묶지 않는다.

```powershell
docker build -f Dockerfile.operations -t chozy-collector-operations .
docker run --rm chozy-collector-operations
```

기본 이미지는 오프라인 plan을 실행한다. 실제 배포는 검토한 설정·환경변수·DB 권한·보관 정책·프로세스 감시와 종료 유예를 준비해 수행한다. 소량 예시·집계·검증 결과는 artifacts/, 실제 collector 상태는 기존 data/ 경로에 둔다. 실험 중 사용한 대량 원본은 종료 후 저장소 밖으로 분리한다.

### 로컬 자료 정리

배치는 [README](../README.md#폴더와-문서)를 따른다. 조사 스크립트는 `artifacts/experiments/`에 결과를 생성한다. PostgreSQL 합성 smoke 측정은 `artifacts/experiments/scoring-smoke/`, pytest 캐시는 `artifacts/validation/pytest-cache/`를 사용한다. 최신 JUnit과 migration 계획은 같은 파일명을 갱신한다.

실험 종료 후 scratch·이전 검증 결과·집계에 포함된 개별 결과를 제거한다. 삭제 전에 고유 근거·재현용 baseline을 실험 폴더에 남기고, 결론·조건·한계는 해당 기준 문서에 반영한다. 원본 보존이 필요하면 저장소 밖에 백업하고 [VALIDATION](VALIDATION.md)에 복구 위치를 기록한다.

실제 수집의 `data/`와 기존 `logs/`는 정리에서 제외한다. 특히 로그 폴더의 `collector.lock`·`fixed-category-collector.lock`과 오너클랜 설정의 log_dir는 동시 실행 방지에도 사용된다. 이 경로를 옮기려면 수집 중단·재개 상태·기존 컨테이너 설정을 포함한 별도 전환이 필요하다.

### 기존 수집 컨테이너의 시작 명령 전환

이전 컨테이너에는 설치 → DB 확인 → 실제 수집 command가 남을 수 있다. Docker Desktop의 단순 시작·재시작은 저장된 command를 재사용하므로 Compose 파일만 수정해서는 해결되지 않는다. 실행 중 수집은 승인받아 중단하고, DB를 유지한 채 수집 컨테이너만 새 대기 명령으로 재생성한다.

```powershell
docker compose --profile collectors up -d --no-deps --force-recreate data-collector
docker inspect product-data-collector-app --format '{{json .Config.Cmd}}'
docker compose --profile collectors ps
```

현재 command는 `["python","-c","import signal; signal.pause()"]`다. 대기 컨테이너를 restart해도 수집하지 않는다. 소스 수정 후에는 다음 명시적 수집 실행에서 새 코드를 읽으며, 코드를 로딩하려고 대기 컨테이너를 재시작할 필요는 없다.
