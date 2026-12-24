# 테스트와 실측 결과

현재 진척은 [CONTEXT](CONTEXT.md), 실행·중단·재개는 [RUNBOOK](RUNBOOK.md), 데이터 의미는 [ARCHITECTURE](ARCHITECTURE.md)와 [API_CONTRACTS](API_CONTRACTS.md)가 기준이다. 여기에서 회귀 실행 방법과 결과 문서를 확인한다. 아래 수치는 실측과 조건부 환산을 구분한다.

## 현재 검증 결과

12월 24일 쿠팡 호출 한도와 오프라인 정책 검사 추가 후 전체 단위 테스트 608개가 통과했다. 다음 DB 결과는 12월 1일 기준이다. 격리 PostgreSQL 16.15에서 전체 실행 261개와 저장·복구 재실행 20개를 통해 통합 테스트 262개의 통과를 확인했다.

- [공급처 수집 검증](validation/SUPPLIER_COLLECTION.md) — 오너클랜·도매매 호출량과 지연, 표본 수집, 쿠팡 베스트 실데이터.
- [오너클랜 실험 기록](validation/OWNERCLAN_EXPERIMENTS.md) — 최초 조회 및 페이지·RPM·동시성·접속 환경 비교.
- [PostgreSQL·점수·발행 검증](validation/DATABASE_AND_SCORING.md) — 실패·재개와 발행 안전성, 복원·권한 검증, 규모별 성능.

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
