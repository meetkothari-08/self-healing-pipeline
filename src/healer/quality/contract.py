from pathlib import Path

import yaml
from pydantic import BaseModel


class RawContract(BaseModel):
    required: dict[str, str]  # key -> jsonb type
    optional: list[str]
    event_types: list[str]


def load_contract(path: Path = Path("config/raw_contract.yaml")) -> RawContract:
    return RawContract.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
