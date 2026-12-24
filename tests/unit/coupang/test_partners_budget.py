import pytest

from coupang_API.api.rate_limiter import RateLimiter
from coupang_API.config.best import BestConfig
from product_data_collector.operations.budget_policy import validate_coupang_policy


def test_default_delays_41st_request():
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0], sleeper=lambda delay: now.__setitem__(0, now[0] + delay))
    for _ in range(40):
        limiter.wait()
    assert now[0] == 0
    limiter.wait()
    assert now[0] == 60


def test_best_config_respects_partners_ceiling():
    BestConfig(((1, "one"),), 100, 40)
    with pytest.raises(ValueError, match="requests_per_minute"):
        BestConfig(((1, "one"),), 100, 41)


def config():
    return {"sources": {"coupang": {"account": "cp"}}, "budgets": [
        {"account": "cp", "api": "default", "limits": {"minute": 40}, "min_interval": 1.5},
        {"account": "cp", "api": "best", "limits": {"minute": 30}, "shared_api": "default"},
        {"account": "other", "api": "default", "limits": {"minute": 80}},
    ]}


def test_accepts_shared_budget_without_changing_other_providers():
    settings = config()
    validate_coupang_policy(settings)
    assert settings == config()


@pytest.mark.parametrize("index, override", [
    (0, {"limits": {"day": 20}}),
    (0, {"limits": {"minute": 41}}),
    (0, {"min_interval": 1}),
    (1, {"limits": {"minute": 40}}),
    (1, {"shared_api": None}),
    (0, {"limits": {"minute": 40, "hour": 100}}),
])
def test_rejects_inconsistent_budget_before_install(index, override):
    settings = config()
    settings["budgets"][index].update(override)
    with pytest.raises(ValueError, match="Coupang"):
        validate_coupang_policy(settings)


def test_offline_policy_check_rejects_stale_daily_budget(tmp_path):
    import yaml
    from product_data_collector.operations.__main__ import main

    settings = config()
    settings["budgets"][0]["limits"] = {"day": 20}
    path = tmp_path / "operations.yaml"
    path.write_text(yaml.safe_dump(settings), encoding="utf8")
    with pytest.raises(ValueError, match="default minute"):
        main(["policy", "--config", str(path)])
