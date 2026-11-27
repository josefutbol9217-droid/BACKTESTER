import json

import pytest

from backtester.config import Config, config_path, load_config, save_config


def test_defaults():
    cfg = load_config()
    assert cfg.second_source == "futures_aggtrades"
    assert cfg.default_symbol == "DOGEUSDT"
    assert cfg.data_dir.endswith("data")


def test_roundtrip(tmp_path):
    cfg = Config(data_dir=str(tmp_path / "d"), second_source="spot")
    save_config(cfg)
    assert load_config() == cfg


def test_invalid_source_rejected():
    with pytest.raises(ValueError):
        save_config(Config(second_source="xx"))


def test_corrupt_file_falls_back_to_defaults():
    config_path().write_text("{no es json", encoding="utf-8")
    cfg = load_config()
    assert cfg == Config()
    assert config_path().with_suffix(".json.bak").exists()


def test_unknown_keys_ignored():
    config_path().write_text(json.dumps({"second_source": "spot", "otra": 1}), encoding="utf-8")
    assert load_config().second_source == "spot"
