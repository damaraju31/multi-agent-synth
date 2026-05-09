"""Typer CLI entry point for multi-agent-synth."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import Counter
from pathlib import Path

import typer
from rich.console import Console

from multi_agent_synth.logger import get_logger

app = typer.Typer(name="multi-agent-synth", help="Multi-agent fact-verifying report synthesizer.")
console = Console()
log = get_logger(__name__)


@app.command()
def ingest(
    manifest: str = typer.Option("data/sources/manifest.json", help="Path to source manifest."),
    run_id: str = typer.Option("", help="Optional run ID; generated if empty."),
) -> None:
    """Ingest all sources from manifest and emit chunks to data/runs/<run_id>/chunks.jsonl."""
    from multi_agent_synth.ingest.loader import load_all_sources

    manifest_path = Path(manifest)
    effective_run_id = run_id.strip() or uuid.uuid4().hex

    console.print(f"[bold]Ingesting sources from[/bold] {manifest_path}")

    chunks = load_all_sources(manifest_path)

    # Write chunks.jsonl
    runs_dir = Path("data/runs") / effective_run_id
    runs_dir.mkdir(parents=True, exist_ok=True)
    chunks_path = runs_dir / "chunks.jsonl"

    with chunks_path.open("w", encoding="utf-8") as fh:
        for chunk in chunks:
            fh.write(chunk.model_dump_json() + "\n")

    # Summary
    fmt_counts = Counter(c.source_format for c in chunks)
    console.print("\n[bold green]Ingest complete[/bold green]")
    console.print(f"  run_id       : {effective_run_id}")
    console.print(f"  total chunks : {len(chunks)}")
    for fmt, count in sorted(fmt_counts.items()):
        console.print(f"  {fmt:<12} : {count}")
    console.print(f"  output       : {chunks_path}")


_DEFAULT_SIMPLE_MODEL = "gemini-2.5-flash"                  # Gemini Flash via LiteLLM
_DEFAULT_COMPLEX_MODEL = "gemini-2.5-flash"                 # Flash on complex tier; override with
                                                            # --complex-model gemini-2.5-pro for
                                                            # higher-quality outline + critic
_DEFAULT_CITATIONS_MODEL = "claude-sonnet-4-6"              # Anthropic Sonnet — Citations API


@app.command()
def run(
    manifest: str = typer.Option("data/sources/manifest.json", help="Path to source manifest."),
    run_id: str = typer.Option("", help="Optional run ID; generated if empty."),
    stop_after: str = typer.Option(
        "",
        help="Stop after this node: ingest|researcher|reconciler|critic|synthesizer",
    ),
    chunks_path: str = typer.Option(
        "",
        help="Path to chunks.jsonl; default data/runs/<run_id>/chunks.jsonl",
    ),
    mock_llm: bool = typer.Option(
        False,
        help="Swap in a mock LLM client (returns fixed ResearcherOutput). Useful without an API key.",
    ),
    cost_cap: float = typer.Option(
        0.0,
        help="Hard cost cap in USD. 0 means use settings default (50 USD). Example: --cost-cap 5",
    ),
    simple_model: str = typer.Option(
        _DEFAULT_SIMPLE_MODEL,
        help="Model ID for the simple tier (Researcher, Reconciler-merge).",
    ),
    complex_model: str = typer.Option(
        _DEFAULT_COMPLEX_MODEL,
        help="Model ID for the complex tier (Critic, Synthesizer outline). Routed via LiteLLM.",
    ),
    citations_model: str = typer.Option(
        _DEFAULT_CITATIONS_MODEL,
        help="Model ID for citations tier (Synthesizer render). Uses raw Anthropic SDK.",
    ),
) -> None:
    """Run the full pipeline: ingest -> Researcher -> Reconciler -> Critic -> Synthesizer.

    Pass --stop-after researcher to run only through the Researcher node.
    Pass --mock-llm to run without a real API key (for CI / dry-run testing).
    Pass --cost-cap 5 to set a $5 hard cost cap for the run.

    IMPORTANT: LangGraph recursion_limit=500 is set automatically on every invoke call.
    """
    asyncio.run(
        _run_async(
            manifest=manifest,
            run_id=run_id.strip() or None,
            stop_after=stop_after.strip() or None,
            chunks_path_override=chunks_path.strip() or None,
            mock_llm=mock_llm,
            cost_cap=cost_cap if cost_cap > 0 else None,
            simple_model=simple_model,
            complex_model=complex_model,
            citations_model=citations_model,
        )
    )


async def _run_async(
    manifest: str,
    run_id: str | None,
    stop_after: str | None,
    chunks_path_override: str | None,
    mock_llm: bool,
    cost_cap: float | None = None,
    simple_model: str = _DEFAULT_SIMPLE_MODEL,
    complex_model: str = _DEFAULT_COMPLEX_MODEL,
    citations_model: str = _DEFAULT_CITATIONS_MODEL,
) -> None:
    from multi_agent_synth.cache import make_cache
    from multi_agent_synth.config import get_settings
    from multi_agent_synth.graph import RunConfig, build_graph
    from multi_agent_synth.llm.client import get_client
    from multi_agent_synth.llm.cost import CostTracker
    from multi_agent_synth.trace.jsonl_writer import JsonlTraceWriter

    settings = get_settings()
    effective_run_id = run_id or uuid.uuid4().hex

    run_dir = settings.runs_dir / effective_run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    # --- Ingest if no chunks_path provided and no existing chunks.jsonl ---
    default_chunks_path = run_dir / "chunks.jsonl"
    if chunks_path_override:
        effective_chunks_path = Path(chunks_path_override)
    else:
        effective_chunks_path = default_chunks_path

    if not effective_chunks_path.exists():
        console.print(
            f"[yellow]chunks.jsonl not found at {effective_chunks_path}. Running ingest first.[/yellow]"
        )
        from multi_agent_synth.ingest.loader import load_all_sources

        manifest_path = Path(manifest)
        if not manifest_path.exists():
            console.print(f"[red]Manifest not found: {manifest_path}[/red]")
            raise typer.Exit(code=1)
        chunks = load_all_sources(manifest_path)
        with effective_chunks_path.open("w", encoding="utf-8") as fh:
            for c in chunks:
                fh.write(c.model_dump_json() + "\n")
        console.print(f"[green]Ingested {len(chunks)} chunks → {effective_chunks_path}[/green]")

    # --- Build runtime ---
    effective_cap = cost_cap if cost_cap is not None else settings.cost_cap_usd
    cost_tracker = CostTracker(cap_usd=effective_cap)
    if cost_cap is not None:
        console.print(f"[bold]Cost cap:[/bold] ${effective_cap:.2f}")
    trace_path = run_dir / "trace.jsonl"
    trace_writer = JsonlTraceWriter(path=trace_path)

    cache = make_cache(
        kind=settings.cache_backend,
        directory=settings.cache_dir,
        url=settings.redis_url,
    )

    if mock_llm:
        llm_client = _make_mock_llm_client()
        llm_simple = None
        llm_complex = None
        llm_complex_with_citations = None
        console.print("[yellow]Using mock LLM client — no real API calls.[/yellow]")
    else:
        if not settings.anthropic_api_key:
            console.print(
                "[red]ANTHROPIC_API_KEY is not set. Pass --mock-llm for a dry run.[/red]"
            )
            raise typer.Exit(code=1)
        if not settings.google_api_key:
            console.print(
                "[red]GOOGLE_API_KEY is not set. Required for Gemini routing via LiteLLM.[/red]"
            )
            raise typer.Exit(code=1)

        # simple tier: Gemini Flash via LiteLLM
        llm_simple = get_client(
            provider="litellm",
            model=f"gemini/{simple_model}" if not simple_model.startswith("gemini/") else simple_model,
            cost_tracker=cost_tracker,
            cache=cache,
            api_key=settings.google_api_key or None,
            trace_writer=trace_writer,
            run_id=effective_run_id,
        )
        # complex tier: Gemini 3.1 Pro via LiteLLM (Critic + Synthesizer outline)
        llm_complex = get_client(
            provider="litellm",
            model=f"gemini/{complex_model}" if not complex_model.startswith("gemini/") else complex_model,
            cost_tracker=cost_tracker,
            cache=cache,
            api_key=settings.google_api_key or None,
            trace_writer=trace_writer,
            run_id=effective_run_id,
        )
        # citations tier: Anthropic Sonnet via raw SDK (Synthesizer render — Citations API)
        llm_complex_with_citations = get_client(
            provider="anthropic",
            model=citations_model,
            cost_tracker=cost_tracker,
            cache=cache,
            api_key=settings.anthropic_api_key or None,
            trace_writer=trace_writer,
            run_id=effective_run_id,
        )
        # llm_client default fallback — point at the SIMPLE tier (cheapest,
        # broadly compatible). If this were the citations client, any agent
        # calling cfg.client_for() with a typo'd tier would silently get
        # Anthropic where it expected Gemini. Simple is the safest fallback.
        llm_client = llm_simple  # type: ignore[assignment]
        console.print(
            f"[green]Tiered: simple=gemini/{simple_model}  complex=gemini/{complex_model}  "
            f"citations={citations_model}[/green]"
        )

    from langgraph.checkpoint.memory import MemorySaver

    checkpointer = MemorySaver()

    cfg = RunConfig(
        run_id=effective_run_id,
        cost_tracker=cost_tracker,
        trace_writer=trace_writer,
        cache=cache,
        llm_client=llm_client,  # type: ignore[arg-type]  # mock client satisfies the protocol at runtime
        checkpointer=checkpointer,
        stop_after=stop_after,
        settings=settings,
        llm_simple=llm_simple,                            # type: ignore[arg-type]
        llm_complex=llm_complex,                          # type: ignore[arg-type]
        llm_complex_with_citations=llm_complex_with_citations,  # type: ignore[arg-type]
    )

    graph = build_graph(cfg)

    initial_state = {
        "run_id": effective_run_id,
        "chunks": [],
        "claims": [],
        "clusters": [],
        "verdicts": [],
        "retry_targets": [],
        "retry_round": 0,
        "sections": [],
        "report_md": None,
        "_run_config": cfg,
        "_chunks_path": str(effective_chunks_path),
    }

    console.print(
        f"\n[bold]Running pipeline[/bold] run_id={effective_run_id}"
        + (f" stop_after={stop_after}" if stop_after else "")
    )

    wall_start = time.time()
    try:
        final_state = await graph.ainvoke(
            initial_state,
            config={"recursion_limit": 500},
        )
    except Exception as exc:
        console.print(f"[red]Pipeline error: {exc}[/red]")
        log.exception("Pipeline failed for run_id=%s", effective_run_id)
        raise typer.Exit(code=1)  # noqa: B904  # typer.Exit is a control-flow signal, not a re-raise

    wall_elapsed = time.time() - wall_start

    # --- Print summary ---
    total_chunks = len(final_state.get("chunks", []))
    total_claims = len(final_state.get("claims", []))
    total_clusters = len(final_state.get("clusters", []))
    verdicts = final_state.get("verdicts", [])
    total_verdicts = len(verdicts)
    label_counts = Counter(v.label for v in verdicts)
    retry_round = final_state.get("retry_round", 0)
    cost_summary = cost_tracker.summary()

    console.print("\n[bold green]Pipeline complete[/bold green]")
    console.print(f"  run_id       : {effective_run_id}")
    console.print(f"  total chunks : {total_chunks}")
    console.print(f"  total claims : {total_claims}")
    console.print(f"  clusters     : {total_clusters}")
    console.print(f"  verdicts     : {total_verdicts}")
    if label_counts:
        console.print(
            f"    SUPPORTED={label_counts.get('SUPPORTED', 0)} "
            f"CONTRADICTED={label_counts.get('CONTRADICTED', 0)} "
            f"NEI={label_counts.get('NEI', 0)}"
        )
    console.print(f"  retry_round  : {retry_round}")
    console.print(f"  total cost   : ${cost_summary['total_usd']:.4f}")
    console.print(f"  llm calls    : {cost_summary['calls']}")
    console.print(f"  cache hits   : {cost_summary['cache_hits']}")
    console.print(f"  elapsed      : {wall_elapsed:.1f}s")

    # --- Write report.md path to console if it exists ---
    report_md_path = run_dir / "report.md"
    if report_md_path.exists():
        console.print(f"  report       : {report_md_path}")

    # --- Read citation audit if available ---
    citation_audit_path = run_dir / "citation_audit.json"
    citation_audit: dict = {}
    if citation_audit_path.exists():
        try:
            citation_audit = json.loads(citation_audit_path.read_text(encoding="utf-8"))
            val_passed = citation_audit.get("validation_passed", "?")
            n_markers = citation_audit.get("n_markers", "?")
            n_unknown = citation_audit.get("n_unknown", "?")
            console.print(
                f"  citation val : passed={val_passed} markers={n_markers} unknown={n_unknown}"
            )
        except Exception:
            pass

    # --- Write report.audit.json ---
    audit = {
        "run_id": effective_run_id,
        "stop_after": stop_after,
        "total_chunks": total_chunks,
        "total_claims": total_claims,
        "n_clusters": total_clusters,
        "n_supported": label_counts.get("SUPPORTED", 0),
        "n_contradicted": label_counts.get("CONTRADICTED", 0),
        "n_nei": label_counts.get("NEI", 0),
        "retry_round": retry_round,
        "elapsed_seconds": wall_elapsed,
        "cost": cost_summary,
        "citation_validation": citation_audit,
    }
    audit_path = run_dir / "report.audit.json"
    with audit_path.open("w", encoding="utf-8") as fh:
        json.dump(audit, fh, indent=2)
    console.print(f"  audit        : {audit_path}")
    console.print(f"  trace        : {trace_path}")


def _make_mock_llm_client() -> object:
    """Return a mock LLM client that returns fixed structured outputs for all agent roles."""
    from multi_agent_synth.agents.reconciler import MergedClaimDraft
    from multi_agent_synth.agents.researcher import ClaimDraft, ResearcherOutput
    from multi_agent_synth.agents.synthesizer import OutlineSection, ReportOutline

    class _MockBlock:
        """Minimal Anthropic response block for citation-mode mock."""

        def __init__(self, text: str, citations: list | None = None) -> None:
            self.type = "text"
            self.text = text
            self.citations = citations or []

    class _MockCitation:
        def __init__(self, document_index: int) -> None:
            self.document_index = document_index
            self.cited_text = "mock cited text"

    class _MockCitationResponse:
        def __init__(self, content: list) -> None:
            self.content = content

    class MockLLMClient:
        @property
        def model(self) -> str:
            return "mock-model"

        async def complete(self, messages: list, response_model: type | None = None, **kwargs: object) -> object:  # type: ignore[override]
            if response_model is ResearcherOutput:
                return ResearcherOutput(
                    claims=[
                        ClaimDraft(
                            text="CrowdStrike released a faulty channel file update on 2024-07-19.",
                            entity_hints=["CrowdStrike", "channel file"],
                        ),
                        ClaimDraft(
                            text="Approximately 8.5 million Windows endpoints were impacted.",
                            entity_hints=["Windows", "8.5 million"],
                        ),
                    ]
                )
            if response_model is MergedClaimDraft:
                # Extract representative text from the first claim bullet in the user message
                user_text = ""
                for msg in messages:
                    if msg.get("role") == "user":
                        user_text = msg.get("content", "")
                        break
                # Return the first bullet as canonical (deterministic, cache-friendly)
                lines = [ln.lstrip("- ").strip() for ln in user_text.splitlines() if ln.strip().startswith("-")]
                canonical = lines[0] if lines else "CrowdStrike released a faulty update on 2024-07-19."
                return MergedClaimDraft(canonical_text=canonical[:120], contradicts_input=False)
            # Block E: VerdictDraft — return SUPPORTED by default
            from multi_agent_synth.agents.critic import VerdictDraft
            if response_model is VerdictDraft:
                return VerdictDraft(
                    label="SUPPORTED",
                    rationale="Mock: claim is supported by chunk text.",
                    evidence_chunk_ids=[],
                    contradicting_chunk_ids=[],
                )
            # Block F: ReportOutline — return a two-section outline
            if response_model is ReportOutline:
                # Parse cluster_ids from the user message verdict lines
                user_text = ""
                for msg in messages:
                    if msg.get("role") == "user":
                        user_text = msg.get("content", "")
                        break
                import re
                cluster_ids = re.findall(r"cluster_id=([^\s|]+)", user_text)
                supported_ids = []
                contradicted_ids = []
                import re as _re
                for line in user_text.splitlines():
                    m = _re.search(r"cluster_id=([^\s|]+).*label=(\w+)", line)
                    if m:
                        cid, label = m.group(1), m.group(2)
                        if label == "CONTRADICTED":
                            contradicted_ids.append(cid)
                        else:
                            supported_ids.append(cid)
                sections = []
                if supported_ids:
                    sections.append(OutlineSection(
                        section_id="findings",
                        heading="Key Findings",
                        cluster_ids=supported_ids,
                        narrative_intent="Summarise the supported findings from the source corpus.",
                    ))
                else:
                    sections.append(OutlineSection(
                        section_id="summary",
                        heading="Summary",
                        cluster_ids=cluster_ids[:2] if cluster_ids else [],
                        narrative_intent="Summarise the available information.",
                    ))
                if contradicted_ids:
                    sections.append(OutlineSection(
                        section_id="disputed",
                        heading="Disputed Claims",
                        cluster_ids=contradicted_ids,
                        narrative_intent="Present the contradicted claims and their conflicting sources.",
                    ))
                if len(sections) < 2:
                    sections.append(OutlineSection(
                        section_id="impact",
                        heading="Impact",
                        cluster_ids=[],
                        narrative_intent="Describe the known impact of the incident.",
                    ))
                return ReportOutline(sections=sections)
            return None

        async def complete_with_citations(  # type: ignore[override]
            self,
            document_blocks: list,
            user_text: str,
            agent_role: str = "synthesizer_render",
            cache_key: str | None = None,
            max_tokens: int = 1024,
        ) -> object:
            """Return a synthetic Anthropic Citations-style response.

            Cites the first two document blocks (if present) to exercise the
            citation extraction path in synthesizer_render_node.
            """
            # Extract chunk_ids from document block titles for inline markers
            chunk_ids = [db.get("title", f"chunk_{i}") for i, db in enumerate(document_blocks)]
            # Build synthetic body with inline markers pointing at first 2 chunks
            markers = " ".join(f"[^{cid}]" for cid in chunk_ids[:2])
            body = f"Mock rendered section with citations. {markers}"

            citations = [
                _MockCitation(document_index=i)
                for i in range(min(2, len(document_blocks)))
            ]
            block = _MockBlock(text=body, citations=citations)
            return _MockCitationResponse(content=[block])

    return MockLLMClient()


@app.command()
def eval(  # noqa: A001
    run_id: str = typer.Argument(..., help="Run ID to evaluate (must exist under data/runs/)."),
    golden: Path = typer.Option(  # noqa: B008  # typer.Option() in defaults is the canonical Typer pattern
        Path("data/eval/golden.yaml"),
        help="Path to golden YAML fact file.",
    ),
    output_format: str = typer.Option("table", help="Output format: table | json"),
) -> None:
    """Evaluate a completed run against the golden fact set.

    Computes citation precision, citation recall, and claim coverage.
    Run IDs are directory names under data/runs/ (e.g. 'demo').
    """
    import json as _json
    from dataclasses import asdict

    from multi_agent_synth.config import get_settings
    from multi_agent_synth.eval.harness import evaluate

    settings = get_settings()
    run_dir = settings.runs_dir / run_id

    if not run_dir.exists():
        console.print(f"[red]Run directory not found: {run_dir}[/red]")
        raise typer.Exit(code=1)

    if not golden.exists():
        console.print(f"[red]Golden YAML not found: {golden}[/red]")
        raise typer.Exit(code=1)

    try:
        result = evaluate(run_dir, golden)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1)  # noqa: B904  # typer.Exit is a control-flow signal, not a re-raise

    if output_format == "json":
        console.print(_json.dumps(asdict(result), indent=2))
        return

    # Markdown table output
    console.print(f"\n[bold]Eval results — run_id={run_id}[/bold]\n")
    console.print("| Metric | Value |")
    console.print("|---|---|")
    console.print(f"| Citation precision | {result.citation_precision:.2f} |")
    console.print(
        f"| Citation recall | {result.citation_recall:.2f} "
        f"({result.n_facts_recalled}/{result.n_facts}) |"
    )
    console.print(f"| Claim coverage | {result.claim_coverage:.2f} |")
    console.print(
        f"| Markers in report | {result.n_markers_in_report} "
        f"({result.n_markers_correct} match golden set) |"
    )
    console.print(
        f"| Clusters (supported/total) | {result.n_clusters_supported}/{result.n_clusters_total} |"
    )
    console.print(f"| Unknown markers | {result.n_unknown_markers} |")

    if result.notes:
        console.print("\n[yellow]Notes:[/yellow]")
        for note in result.notes:
            console.print(f"  - {note}")
