# 테스트와 실측 결과

현재 진척은 [CONTEXT](CONTEXT.md), 실행·중단·재개는 [RUNBOOK](RUNBOOK.md), 데이터 의미는 [ARCHITECTURE](ARCHITECTURE.md)와 [API_CONTRACTS](API_CONTRACTS.md)가 기준이다. 주제별 기록에서는 실측값과 표본으로 환산한 예상 시간을 구분한다.

## 현재 검증 결과

**2027-01-02 05:16:12~05:45:00 KST** · 오너클랜 실계정, Windows, 폐기용 PostgreSQL 16에서 28분 48초간 비교했다. 로컬 공동 예산에 인증 7회, 목록 51회, 이력 284회, 상세 145회를 예약했다. 487회 모두 HTTP 200이고 계정 차단은 없었다. 상세 키 미반환은 별도 집계했다. [최초 수집](validation/OWNERCLAN_INITIAL.md#실계정-최초-수집과-이력-재조회-비용) 기본 중복 구간에서는 개선이 작았고, [일일 표본](validation/OWNERCLAN_DAILY.md#실계정-변경분-교차-비교)은 첫 처리 시간만 30.1% 감소했다. 전체 적재나 하루치 발행을 완료한 결과는 아니다. 근거는 `artifacts/experiments/owner-live-0102-0515/`의 `log.jsonl`, `checks.json`, `summary.json`이다. 임시 DB와 상태 디렉터리는 폐기했다.

**2027-01-02** · 오너클랜 [목록·이력 미리 읽기와 상세 일괄 저장 비교](validation/OWNERCLAN_DAILY.md#최초-수집과-일일-갱신-최적화). 단위 630개 통과. 격리 PostgreSQL 16에서 기존 통합 263개 통과 후 추가 사례를 포함해 오너클랜 관련 3개 파일 24개를 다시 검증했다. 중복되는 테스트 수는 합산하지 않는다.

**2027-01-02** · Windows 로컬에서 오너클랜 [목록·이력·상세 응답](validation/OWNERCLAN_DAILY.md#로컬-응답-재확인)과 [페이지 크기별 저장 속도](validation/OWNERCLAN_INITIAL.md#로컬-페이지-크기-비교)를 확인했다. 격리 PostgreSQL 16에서 `pytest tests/integration -k "ownerclan or options"` 38개 통과. 전체 적재와 일일 발행은 이번 측정에서 제외했다.

**2026-12-30** · [홈 추천 저장 상한](validation/DATABASE_AND_SCORING.md#홈-추천-저장-상한) 적용 후 Python 3.12 단위 620개와 격리 PostgreSQL 16 통합 263개 통과. 합성 10만 건의 상위 1,000개 상품 ID·순위·내용은 이전 구현과 일치했다.

**2026-12-30** · 59b021a의 추적 파일로 Python 3.12, 격리 PostgreSQL 16에서 단위 620개와 통합 262개, pip check를 통과했다. ARM64 Docker 에뮬레이션에서 psycopg 바이너리 로딩과 읽기 전용·비루트·무네트워크 plan을 확인했다. execute와 automatic_enabled가 모두 false이고 slots는 비었다. 서울 워크플로는 actionlint를 통과했다. 실제 GitHub 실행, AWS 환경 및 실상품 10만 건 측정은 포함하지 않았다.

**2026-12-26** · `807217b` 기반 작업본에서 Python 3.12 새 가상환경으로 단위 620개, 격리 PostgreSQL 16 통합 262개가 모두 통과했다. `pip check`도 통과했다. 개발 도구인 pytest는 `requirements-dev.txt`로 분리했다. python-dotenv, requests와 전송 라이브러리의 최소 버전을 올린 뒤 설치 패키지 18개(pip 제외)를 [OSV](https://google.github.io/osv.dev/post-v1-querybatch/)에 대조해 일치하는 공지가 없었다. 운영 이미지의 설치 버전은 빌드 후 따로 확인한다.

[실제 API 표본과 미해결 사항](validation/SUPPLIER_COLLECTION.md#배포-전-실제-api-표본)을 먼저 확인한다. 이번 표본은 별도 DB에 저장했고 기존 상품·발행본과 운영 설정은 바꾸지 않았다. 로컬 공동 예산 DB에는 [개발 정책](API_USAGE.md#chozy-내부-호출-예산)을 반영했다.

- [공급처 수집 검증](validation/SUPPLIER_COLLECTION.md) — 최근 실호출, 두 공급처 비교, 도매매 동기화와 쿠팡 베스트 실데이터.
- [오너클랜 실험 기록](validation/OWNERCLAN_EXPERIMENTS.md) — 최초 조회 및 페이지·RPM·동시성·접속 환경 비교.
- [PostgreSQL·점수·발행 검증](validation/DATABASE_AND_SCORING.md) — 실패·재개와 발행 안전성, 복원·권한 검증, 규모별 성능.
- [오너클랜 최초 적재](validation/OWNERCLAN_INITIAL.md) — 옵션 일괄 저장, 페이지 크기, 조회·저장 겹치기와 구간 분할.
- [오너클랜 일일 갱신](validation/OWNERCLAN_DAILY.md) — 고유 변경량, 상세 묶음·미반환·재시도, 완료 시간 환산의 한계.

<a name="회귀-실행-방법"></a>
<a name="격리-postgresql-검증"></a>

[회귀 실행 방법](RUNBOOK.md#회귀-실행-방법) · [격리 PostgreSQL 준비](RUNBOOK.md#격리-postgresql-검증) · [실제 API 시험 순서](NEXT_STEPS.md)

## 이전 회귀 결과

- 야간 측정 실행기 회귀에서 오프라인 단위 **587개**, 격리 PostgreSQL 16 통합 **259개**가 통과했다. 모의 공급처로 도매매 최초·일일 수집→점수→홈 발행, 완료 ID 재실행의 호출 생략, 오너클랜 상세 타임아웃 후 다음 묶음 저장과 대기 묶음 재개를 확인했다. 실제 야간 실행과 Spring HTTP 조회는 대상 환경에서 검증한다. [야간 실행 명령](runbooks/MEASUREMENTS.md#야간-수집점수홈-반영-측정)

- 2026-11-27 공동 예산 브랜치에서 오프라인 단위 회귀 **579 passed**, 격리 Docker PostgreSQL 16의 통합 운영 검증 **30 passed**. 시간 한도, 쿠팡 리포트 몫과 본문 403의 공동 차단, HUB 동시 예약, 기존 기록·함수 권한 보존, 독립 경로의 HTTP 전 예약을 확인했다. [회귀 실행 방법](RUNBOOK.md#회귀-실행-방법)

2026-11-26 PostgreSQL 저장 모듈 분리 후 오프라인 단위 회귀 **579 passed**(12.51초), 격리 WSL의 Python 3.12·PostgreSQL 16.15 통합 회귀 **252 passed**(71.36초)다. 기존 상품 저장·이력, 재개·발행 및 쿠팡 완료 발행본 내보내기를 검증했다. 통합 실행과 migration의 오프라인 계획도 확인했다. 최신 JUnit은 `artifacts/validation/unit.xml`, `integration.xml`이다. [회귀 실행 방법](RUNBOOK.md#회귀-실행-방법)

## 근거 색인과 복구 위치

구형 쿠팡 키워드 검색의 8월 산출물 5개는 작업공간의 `backups/retired-coupang-keyword-search-20261126/`에 보관했다.

아래 경로는 별도 표기가 없으면 `artifacts/experiments/` 상대경로다. 대량 원본은 저장소 밖, 일반 예시는 공급처별 최대 5개, 임시 파일은 실험별 scratch에만 둔다. JWT/비밀번호를 결과 로그에 출력하지 않는다.

| 조사 | 보존 근거 |
| --- | --- |
| 일일 변경량 | `daily-change-2026-11-20/owner-history-followup/analysis.json`: 2026-11-19 고유 변경 상품 104,251개·중복 제거 사건 153,614개. 전체 분모 미확인으로 변경률 산출 불가 |
| 과거 상세 1만 | `owner-items-batch-20261120-130311/analysis.json`, 원본은 외부 retained-originals |
| API/query/누락/Session | `ownerclan-query-comparison/`의 plan, small/batch/missing/session 측정·analysis·code-history-audit |
| 공식 호출 정책 | `ownerclan-api-policy/sources.json`, rate/detail-measurement, analysis. PDF 원본 [Seller API 매뉴얼](references/OwnerclanAPI_Seller_Manual.pdf) |
| 지연/병렬 비교 | `ownerclan-detail-latency/analysis.json`, `ownerclan-batch-size-comparison/measurement.json`, 과거 E2E `ownerclan-e2e/` |
| migration/정합성 | `artifacts/validation/migration-rehearsal.json`, replay, operations-copy-integrity, operations-backup, migration-preflight, migration-backup-restore |
| 동기화/과거 제한 | `domeggook-private-rate/analysis.json`, `domeggook-private-sync/20261119-223214.json`. 오래된 일일 환산의 단위 불일치는 근거에서 제외 |

외부 복구점은 `C:/dev/Chozy/backups/` 아래의 `collector-cleanup-20261120-133841/retained-originals/`(대량 원본), `collector-layout-cleanup-20261120-222336/`(artifacts/sources-before.zip·status/patch), `collector-purpose-names-20261120-224447/`(이름 변경 전), `docs-consolidation-20261122/documents-before.zip`(이번 문서 정리 전)이다. CRC/hash와 layout-cleanup.json·purpose-names.json을 대조하고 별도 디렉터리에 복원해 필요한 파일만 비교한다. 현재 source/data/log/lock을 일괄 덮어쓰지 않는다.
