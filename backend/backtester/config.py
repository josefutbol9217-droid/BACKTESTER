"""Configuración del usuario guardada en config.json."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from .paths import app_state_dir, default_data_dir

SECOND_SOURCES = ("futures_aggtrades", "spot")


@dataclass
class Config:
    data_dir: str = field(default_factory=lambda: str(default_data_dir()))
    # Fuente de las velas de 1 s: "futures_aggtrades" (exactas, por defecto) o "spot" (rápidas).
    second_source: str = "futures_aggtrades"
    symbols: list[str] = field(default_factory=lambda: ["DOGEUSDT"])
    default_symbol: str = "DOGEUSDT"
    # Repositorio de GitHub con los paquetes de datos preparados en la nube (debe ser público).
    cloud_repo: str = "josefutbol9217-droid/BACKTESTER"
    use_cloud: bool = True

    def validate(self) -> None:
        if self.second_source not in SECOND_SOURCES:
            raise ValueError(f"second_source debe ser uno de {SECOND_SOURCES}")
        if not self.data_dir:
            raise ValueError("data_dir no puede estar vacío")
        if self.default_symbol not in self.symbols:
            self.symbols.append(self.default_symbol)


def config_path() -> Path:
    return app_state_dir() / "config.json"


def load_config() -> Config:
    path = config_path()
    cfg = Config()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            known = {f.name for f in fields(Config)}
            cfg = Config(**{k: v for k, v in raw.items() if k in known})
            cfg.validate()
        except Exception:
            # Archivo dañado o inválido: se respalda y se usan los valores por defecto.
            path.replace(path.with_suffix(".json.bak"))
            cfg = Config()
    return cfg


def save_config(cfg: Config) -> None:
    cfg.validate()
    path = config_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(asdict(cfg), indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
