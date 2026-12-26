from pathlib import Path

import pytest
import yaml

from product_data_collector.operations.__main__ import main
from product_data_collector.operations.budget_policy import validate_naver_policy


EXAMPLE = Path(__file__).resolve().parents[3] / "product_data_collector/operations/budget.local.example.yaml"


def test_offline_policy():
    assert main(["policy", "--config", str(EXAMPLE)]) == 0


@pytest.mark.parametrize("api, override", [
    ("ad", {"shared_api": "hub"}),
    ("hub", {"limits": {"second": 51}}),
    ("hub", {"shared_api": "trend"}),
    ("trend", {"shared_api": None}),
    ("shopping", {"limits": {"month": 50001}}),
    ("trend", {"limits": {"month": True}}),
])
def test_bad_policy_rejected_offline(api, override, tmp_path):
    config = yaml.safe_load(EXAMPLE.read_text())
    next(row for row in config["budgets"] if row["api"] == api).update(override)
    path = tmp_path / "policy.yaml"
    path.write_text(yaml.safe_dump(config))
    with pytest.raises(ValueError, match="Naver"):
        main(["policy", "--config", str(path)])


def test_missing_root_or_duplicate():
    config = yaml.safe_load(EXAMPLE.read_text())
    config["budgets"].append(config["budgets"][0])
    with pytest.raises(ValueError, match="unique"):
        validate_naver_policy(config)
    config["budgets"].pop()
    config["budgets"].pop(1)
    with pytest.raises(ValueError, match="hub"):
        validate_naver_policy(config)
