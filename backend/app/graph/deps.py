"""What the graph needs from outside. Kept out of the state, which is saved and must stay plain
data: no clients, keys or open connections are ever checkpointed."""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.categories.definition import CategoryDefinition
from app.config import Settings
from app.llm.client import LLMClient
from app.models.fields import ExtractedData
from app.models.state import RunEvent
from app.observability.langfuse_utils import Tracer
from app.sql.verify import ScriptResult, prepare_script

MAX_EDITS = 10  # reviewer edits per run; stops an endless loop

PrepareScript = Callable[..., ScriptResult]
Listener = Callable[[str, RunEvent], None]


@dataclass
class GraphDeps:
    client: LLMClient
    categories: dict[str, CategoryDefinition]
    settings: Settings
    runs_dir: Path
    threshold: float = 0.8
    # Phase 6 attaches the SSE stream and the audit record here
    listener: Listener | None = None
    # Replaceable so tests can run without the database
    prepare: PrepareScript = prepare_script
    max_edits: int = MAX_EDITS
    tracer: Tracer = field(default_factory=Tracer)
    extras: dict[str, object] = field(default_factory=dict)

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def build_script(
        self, category: CategoryDefinition, extracted: ExtractedData, run_id: str
    ) -> ScriptResult:
        return self.prepare(category, extracted, run_id, settings=self.settings)
