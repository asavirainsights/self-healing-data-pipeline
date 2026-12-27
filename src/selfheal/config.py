"""Load and validate YAML configuration."""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(os.environ.get("SELFHEAL_HOME", Path(__file__).resolve().parents[2]))
CONFIG_DIR = PROJECT_ROOT / "config"
DEFAULT_WORKSPACE = Path(os.environ.get("SELFHEAL_WORKSPACE", PROJECT_ROOT / "runtime" / "main"))

SUPPORTED_TYPES = {"string", "integer", "float", "date"}


class ConfigError(ValueError):
    """Raised when a configuration file is inconsistent."""


@dataclass(frozen=True)
class ColumnSpec:
    """Expected properties of one column."""

    name: str
    type: str
    required: bool = True
    pattern: str | None = None
    min: Any = None
    max: Any = None
    allowed: tuple[str, ...] = ()
    synonyms: dict[str, str] = field(default_factory=dict)
    aliases: tuple[str, ...] = ()
    accepted_formats: tuple[str, ...] = ()
    impute: Any = None


@dataclass(frozen=True)
class Contract:
    """Baseline schema plus validation rules."""

    dataset: str
    version: int
    primary_key: str
    columns: dict[str, ColumnSpec]
    null_tokens: frozenset[str]
    extra_rules: tuple[dict[str, Any], ...] = ()

    @property
    def column_names(self) -> list[str]:
        return list(self.columns)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Contract":
        columns: dict[str, ColumnSpec] = {}
        for name, spec in raw["columns"].items():
            if spec.get("type") not in SUPPORTED_TYPES:
                raise ConfigError(f"column {name}: unsupported type {spec.get('type')!r}")
            values = dict(spec)
            for key in ("allowed", "aliases", "accepted_formats"):
                values[key] = tuple(values.get(key, ()))
            columns[name] = ColumnSpec(name=name, **values)
            spec_obj = columns[name]
            if spec_obj.impute is not None and spec_obj.required:
                raise ConfigError(f"column {name}: required columns must never be imputed")
            if spec_obj.impute is not None and spec_obj.allowed and spec_obj.impute not in spec_obj.allowed:
                raise ConfigError(f"column {name}: impute value is not an allowed value")
        if raw["primary_key"] not in columns:
            raise ConfigError("primary_key is not a declared column")
        return cls(
            dataset=raw["dataset"],
            version=int(raw["version"]),
            primary_key=raw["primary_key"],
            columns=columns,
            null_tokens=frozenset(raw.get("null_tokens", [""])),
            extra_rules=tuple(raw.get("extra_rules", ())),
        )


@dataclass
class AppConfig:
    """All configuration the pipeline needs."""

    settings: dict[str, Any]
    contract: Contract
    root_causes: list[dict[str, Any]]
    policies: dict[str, dict[str, Any]]

    def with_overrides(
        self,
        settings: dict[str, dict[str, Any]] | None = None,
        policies: dict[str, dict[str, Any]] | None = None,
    ) -> "AppConfig":
        """Return a copy with selected settings sections or policies updated."""
        clone = AppConfig(
            settings=copy.deepcopy(self.settings),
            contract=self.contract,
            root_causes=self.root_causes,
            policies=copy.deepcopy(self.policies),
        )
        for section, values in (settings or {}).items():
            clone.settings[section].update(values)
        for cause, values in (policies or {}).items():
            clone.policies[cause].update(values)
        return clone


def read_yaml(path: Path) -> Any:
    with open(path, encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def load_config(config_dir: Path = CONFIG_DIR) -> AppConfig:
    """Load the configuration directory and check cross-file consistency."""
    causes = read_yaml(config_dir / "root_causes.yaml")["causes"]
    policies = read_yaml(config_dir / "recovery_policies.yaml")["policies"]
    missing = {c["id"] for c in causes} - set(policies)
    if missing:
        raise ConfigError(f"no recovery policy for causes: {sorted(missing)}")
    return AppConfig(
        settings=read_yaml(config_dir / "pipeline.yaml"),
        contract=Contract.from_dict(read_yaml(config_dir / "contract.yaml")),
        root_causes=causes,
        policies=policies,
    )
