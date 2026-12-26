# 테스트와 실측 결과

현재 진척은 [CONTEXT](CONTEXT.md), 실행·중단·재개는 [RUNBOOK](RUNBOOK.md), 데이터 의미는 [ARCHITECTURE](ARCHITECTURE.md)와 [API_CONTRACTS](API_CONTRACTS.md)가 기준이다. 여기에서 회귀 실행 방법과 결과 문서를 확인한다. 아래 수치는 실측과 조건부 환산을 구분한다.

## 현재 검증 결과

**2026-12-26** · `807217b` 기반 작업본에서 Python 3.12 새 가상환경으로 단위 620개, 격리 PostgreSQL 16 통합 262개가 모두 통과했다. `pip check`도 통과했다. 개발 도구인 pytest는 `requirements-dev.txt`로 분리했다. python-dotenv, requests와 전송 라이브러리의 최소 버전을 올린 뒤 설치 패키지 18개(pip 제외)를 [OSV](https://google.github.io/osv.dev/post-v1-querybatch/)에 대조해 일치하는 공지가 없었다. 운영 이미지의 설치 버전은 빌드 후 따로 확인한다.

[실제 API 표본과 미해결 사항](validation/SUPPLIER_COLLECTION.md#배포-전-실제-api-표본)을 먼저 확인한다. 이번 표본은 별도 DB에 저장했고 기존 상품·발행본과 운영 설정은 바꾸지 않았다. 로컬 공동 예산 DB에는 [개발 정책](API_USAGE.md#chozy-내부-호출-예산)을 반영했다.

- [공급처 수집 검증](validation/SUPPLIER_COLLECTION.md) — 오너클랜·도매매 호출량과 지연, 표본 수집, 쿠팡 베스트 실데이터.
- [오너클랜 실험 기록](validation/OWNERCLAN_EXPERIMENTS.md) — 최초 조회 및 페이지·RPM·동시성·접속 환경 비교.
- [PostgreSQL·점수·발행 검증](validation/DATABASE_AND_SCORING.md) — 실패·재개와 발행 안전성, 복원·권한 검증, 규모별 성능.
- [옵션 일괄 저장과 병렬 조회 검증](validation/SUPPLIER_COLLECTION.md#오너클랜-최초-적재-옵션-일괄-저장과-병렬-조회-검증) — 저장 방식과 구간 분할의 성능 비교.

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
