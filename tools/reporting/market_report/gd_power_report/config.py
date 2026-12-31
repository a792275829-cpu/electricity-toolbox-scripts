from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from toolbox_shared.storage import tool_data_dir


@dataclass(frozen=True)
class AppConfig:
    workspace: Path

    @classmethod
    def from_workspace(cls, workspace: str | Path) -> "AppConfig":
        return cls(workspace=Path(workspace).resolve())

    @property
    def outputs_dir(self) -> Path:
        return tool_data_dir("market-report", "outputs", workspace=self.workspace)

    @property
    def state_dir(self) -> Path:
        return tool_data_dir("market-report", workspace=self.workspace)

    def run_dir(self, analysis_date: date) -> Path:
        return self.outputs_dir / analysis_date.isoformat()
