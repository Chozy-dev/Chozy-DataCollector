# 수집·점수·발행 측정 절차

설정과 복구는 [수집 실행과 복구](../RUNBOOK.md)를 참고한다.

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

RPM 옵션은 이 실행의 요청 시작 간격을 제한하며 DB의 계정 공동 예산도 계속 적용된다. 목록·이력 타임아웃을 30초로 설정해도 묶음 상세의 읽기 타임아웃은 45초 이상이다. 비교 실험에서는 수집 호스트와 비교 대상 외의 설정을 고정하고 새 실행 ID를 쓴다. 일일 비교에는 이전 결과의 `requestedChangeWindow.to`를 `--ownerclan-window-end`에 전달해 같은 24시간 범위를 조회한다. [다음 오너클랜 실측 계획](../OWNERCLAN_API_TEST_PLAN.md#다음-실측-설정-비교와-지속-처리량)을 따른다.

`--execute` 없이 실행하면 무접속 계획을 출력한다. 기본과 최대는 공급처별·작업별 각 100페이지와 실행 360분이다. 작업이 완료되면 즉시 종료한다. 도매매는 페이지당 최대 100개, 오너클랜은 기본 500개다. 따라서 최초/일일 도매매는 각각 최대 1만 상품, 오너클랜 최초는 최대 5만 상품, 일일은 최대 5만 이력 건이다. 이력의 고유 상품 수, 실제 응답 속도와 차단 여부에 따라 실행 시간은 달라진다. 상품, 점수, 순위는 별도의 로컬 `collector_nightly_sample` DB에만 저장하며, 공유 API 예약은 기존 로컬 DB를 사용한다.

최초 표본 수집과 점수 계산을 끝낸 뒤 직전 24시간 범위의 변경분 일부를 읽는다. 변경분 수집, 점수 재계산, 순위 발행 시간을 따로 기록한다. 시간을 초과하면 부분 보고서를 유지한다. 표본 기준 순위 저장과 운영 전체 상품에서 상위 1,000건을 발행하는 작업의 소요 시간은 각각 검증해야 한다. 도매매는 API가 전체 검색 결과 수를 제공할 때 표본 수집 처리량에서 전체 수집 시간을 환산한다.

오너클랜 최초 목록·변경 이력·상세는 실행 시작부터 80 RPM을 사용한다. 인증은 20 RPM 상한이고, 같은 로컬 계정의 모든 호출은 합산 80 RPM 상한을 공유한다. 도매매는 합산 100 RPM이다. 오너클랜의 일시적 오류와 상세 누락 재확인은 60초 간격이다. 공급사가 더 긴 대기를 명시한 경우 그 시각을 준수하고 명시적인 계정 제한은 공동 예산 차단 절차를 따른다.

표본의 오너클랜 목록 페이지와 이력 수집은 최초 실패 후 최대 두 번 재시도한다. 이력은 이미 저장한 페이지 이후부터 재개한다. 상세는 다른 준비된 상품을 먼저 처리하고, 재시도 시각이 남은 상품은 실행 시간 안에서 다시 처리한다. 상품별로 세 번 실패하면 자동 재시도 대상에서 제외하며 한도를 모두 소진한 상세는 보고서의 `exhaustedCount`에 남긴다.

보고서는 `artifacts/measurements/supplier-sample/<run-id>/`의 `run.json`과 공급처별 JSON에 남는다. 실행한 ID를 사용해 `python -m product_data_collector.operations.sample --run-id <run-id> --status`로 확인한다. 전체와 공급처별 `elapsed`는 시:분:초로 표시한다. `outcomes`와 `collectionResults`에서 완료 여부·페이지 상한 도달·실패·남은 상세 건수를 확인한다. 최초 수집은 `initial_collection`, 초기 점수는 `initial_scoring`을 본다. 변경분은 도매매의 `incremental_collection` 또는 오너클랜의 `incremental_history`와 `incremental_details`를 합한다. 이어 `incremental_scoring`과 `incremental_publication`을 따로 읽는다. 단계별 `errorsByReason`과 `lastError`에서 관측된 오류 유형·횟수·최근 시각을 볼 수 있다. `activeSeconds`와 `retryWaitSeconds`는 작업 및 대기 시간이다. 발행 시간에는 순위 정렬과 DB 저장이 포함된다.

결과 정리 시 실행 ID, `requestedChangeWindow`, RPM 설정, 실제 확정 건수, HTTP 시도·실패, 재시도 대기와 단계별 시간을 [VALIDATION](../VALIDATION.md)에 남긴다. 단계가 시작되지 않았거나 실패했으면 미측정 또는 부분 결과로 표시한다. 도매매 전체 수집 환산값 `estimatedFullCollectionSeconds`는 표본의 실효 처리량과 API 집계에 따른 추정치다. 오너클랜 변경 이력 건수와 상세 상품 건수는 단위가 다르다.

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

## 격리 DB 점수와 발행 성능 재현

성능 재현 도구는 `scripts.benchmarks.pipeline/scoring/verify_scoring/operations/publication/publication_profile/publication_costs/publication_conflicts`다. 기본 plan과 guard를 먼저 확인한다. pipeline 계열은 localhost55449·label `chozy.collector-benchmark=true`·C: 여유30GiB·RAM4GiB·DockerFS10GiB·volume4GiB·1500초를 검사한다. 기존 50,000 확대는 예상1200초 gate에서 거부됐다. 전용 서버 예시는 아래이며 재실행은 새 서버/DB, 과거 집계를 외부 보존한 후 수행한다.

```powershell
docker run --name chozy-publication-profile --label chozy.collector-benchmark=true --cpus 2 --memory 2g --publish 127.0.0.1:55449:5432 --env POSTGRES_DB=collector_stage1_test --env POSTGRES_PASSWORD=collector_benchmark_only --detach postgres:16 -c shared_buffers=256MB -c work_mem=8MB -c max_wal_size=512MB -c shared_preload_libraries=pg_stat_statements -c track_io_timing=on
python -m scripts.benchmarks.publication_profile
```

실행은 승인된 범위에서 `--execute`를 추가한다. publication_profile은 새 schema만 사용하며, operations/publication은 각각의 전용 container명과 1,000개 fixture를 전제로 한다. 원래 재현 조건은 집계/provenance와 대조한다.

## 시험 결과 기록 방법

[최초 적재](../validation/OWNERCLAN_INITIAL.md)와 [일일 갱신](../validation/OWNERCLAN_DAILY.md)은 별도 기록한다. 두 공급처 비교는 [공통 실측](../validation/SUPPLIER_COLLECTION.md), DB와 추천 발행 비용은 [점수·발행 검증](../validation/DATABASE_AND_SCORING.md)에 둔다.

| 기록 항목 | 측정 기준 |
| --- | --- |
| 재현 조건 | 날짜·시간대, 실행 ID, 커밋, 호스트·DB 사양, 대상 기간, 페이지 및 묶음 크기, 워커 수, 호출 상한 |
| 처리량 | 재시도와 대기를 포함한 경과 시간, 고유 커밋 수, API 응답 p95, DB 저장 시간, 오류·미반환·중복 수 |
| 완료 여부 | 전체 또는 표본, 종료 사유, 마지막 체크포인트, 미완료 상세, 발행 ID와 완료 시각, 이전 발행본 유지 여부 |
| 판단 | 실제 완료 시간과 조건부 환산을 구분하고 채택·보류 사유와 비밀값을 제외한 근거 파일 위치 기록 |
