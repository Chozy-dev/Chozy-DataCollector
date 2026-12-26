"""Administrator configuration for shared database call quotas."""
import math

from psycopg.types.json import Jsonb


def validate_coupang_policy(config):
    """Check the reviewed Partners account only, without changing other providers."""
    from coupang_API.api.rate_limiter import PARTNERS_RPM

    account = config.get("sources", {}).get("coupang", {}).get("account")
    if not account:
        return
    policies = {item["api"]: item for item in config.get("budgets", []) if item["account"] == account}
    root = policies.get("default")
    best = policies.get("best")
    if root is None and best is None:
        return
    if root is None or root.get("shared_api") is not None:
        raise ValueError("Coupang requires a default root policy")
    rpm = root["limits"].get("minute")
    if type(rpm) is not int or not 1 <= rpm <= PARTNERS_RPM:
        raise ValueError(f"Coupang default minute must be 1..{PARTNERS_RPM}")
    if root.get("min_interval", 0) < 60 / PARTNERS_RPM:
        raise ValueError("Coupang default min_interval must be at least 1.5 seconds")
    if best is not None:
        if best.get("shared_api") != "default":
            raise ValueError("Coupang best must share default")
        for period, maximum in root["limits"].items():
            limit = best["limits"].get(period)
            if type(limit) is not int or not 0 < limit < maximum:
                raise ValueError(f"Coupang best must leave search capacity for {period}")


def install_policies(conn, policies):
    names = set()
    for policy in policies:
        key = policy['account'], policy['api']
        limits = policy['limits']
        interval = policy.get('min_interval', 0)
        shared_api = policy.get('shared_api')
        if not all(isinstance(name, str) and name.strip() for name in key) or key in names:
            raise ValueError('Budget account and API must be unique nonblank names')
        if not isinstance(limits, dict) or not limits or any(
            period not in {'second', 'minute', 'hour', 'day', 'month'}
            or type(value) is not int or not 1 <= value <= 2**63 - 1
            for period, value in limits.items()
        ):
            raise ValueError('Invalid budget limits')
        if type(interval) not in (int, float) or not math.isfinite(interval) or interval < 0:
            raise ValueError('Budget min_interval must be finite and nonnegative')
        if shared_api is not None and (not isinstance(shared_api, str) or not shared_api.strip()
                                      or shared_api == policy['api']):
            raise ValueError('Invalid shared_api')
        if type(policy.get('platform_integrated', False)) is not bool:
            raise ValueError('platform_integrated must be boolean')
        names.add(key)

    accounts = sorted({account for account, _ in names})
    for account in accounts:
        conn.execute("""SELECT pg_advisory_xact_lock(
            hashtextextended('chozy-api-budget:' || %s, 0))""", (account,))
    for policy in policies:
        conn.execute("""INSERT INTO api_budget_policy(account,api,limits,min_interval,platform_integrated,shared_api)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(account,api) DO UPDATE SET
            limits=EXCLUDED.limits,min_interval=EXCLUDED.min_interval,
            platform_integrated=EXCLUDED.platform_integrated,shared_api=EXCLUDED.shared_api""",
            (policy['account'], policy['api'], Jsonb(policy['limits']), policy.get('min_interval', 0),
             policy.get('platform_integrated', False), policy.get('shared_api')))
    if conn.execute("""SELECT 1 FROM api_budget_policy leaf
        LEFT JOIN api_budget_policy parent ON (parent.account,parent.api)=(leaf.account,leaf.shared_api)
        WHERE leaf.account=ANY(%s) AND leaf.shared_api IS NOT NULL
          AND (parent.api IS NULL OR parent.shared_api IS NOT NULL)
        LIMIT 1""", (accounts,)).fetchone():
        raise ValueError('shared_api must name a root budget in the same account')

def validate_naver_policy(config):
    """Check HUB linkage before both offline review and installation."""
    account = config.get("sources", {}).get("naver", {}).get("account")
    if not account:
        return
    rows = [item for item in config.get("budgets", []) if item["account"] == account]
    policies = {item["api"]: item for item in rows}
    if len(rows) != len(policies):
        raise ValueError("Naver budget APIs must be unique")
    if policies.get("ad", {}).get("shared_api") is not None:
        raise ValueError("Naver ad requires an independent policy")
    if not policies.keys() & {"hub", "trend", "shopping"}:
        return
    hub = policies.get("hub", {})
    second = hub.get("limits", {}).get("second")
    if hub.get("shared_api") is not None or type(second) is not int or not 1 <= second <= 50:
        raise ValueError("Naver hub requires a root policy with second in 1..50")
    for api in ("trend", "shopping"):
        if api not in policies:
            continue
        leaf = policies[api]
        month = leaf.get("limits", {}).get("month")
        if leaf.get("shared_api") != "hub" or type(month) is not int or not 1 <= month <= 50_000:
            raise ValueError(f"Naver {api} requires hub and month in 1..50000")
