from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
CONTRACT_PATH = ROOT / "contracts/workflow-a-production-runtime-context.yaml"
LONG_TASK_CONTRACT_PATH = ROOT / "contracts/long-task-interaction.yaml"


def _load(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _workflow_a_entry():
    registry = _load(ROOT / "workflow-registry.yaml")
    return next(
        item
        for item in registry["workflows"]
        if item["id"] == "document-to-markdown-assets"
    )


def test_registry_exposes_the_production_runtime_context():
    registry = _load(ROOT / "workflow-registry.yaml")
    entry = _workflow_a_entry()

    assert "production_runtime_contract" in registry["schema"]["optional_entry_fields"]
    assert entry["production_runtime_contract"] == str(
        CONTRACT_PATH.relative_to(ROOT)
    )
    assert entry["background_task_contract"] == str(
        LONG_TASK_CONTRACT_PATH.relative_to(ROOT)
    )
    assert (
        "--task-type "
        "<workflow-a|native-pdf|native-pdf-batch|local-ocr-pdf|hybrid-pdf|visual-pdf>"
        in entry["background_task_entrypoint"]
    )
    assert CONTRACT_PATH.is_file()
    assert LONG_TASK_CONTRACT_PATH.is_file()


def test_production_context_keeps_requirement_history_and_source_code_out():
    contract = _load(CONTRACT_PATH)
    excluded = set(contract["default_context"]["do_not_load_by_default"])

    assert {
        ".prompt/**",
        "requirements/PROJECT-GOAL-AND-SCOPE.md",
        "requirements/REQUIREMENT-TREE.md",
        "execution/ENGINEERING-TASK-TREE.md",
        "workflows/document-to-markdown-assets/workflow.yaml",
        "adapters/**/*.py",
        "tests/**",
        "archive/**",
    } <= excluded
    assert contract["execution"]["source_code"]["default"] == "do-not-inspect"
    assert contract["execution"]["parameter_discovery"].endswith("--help")
    assert len(contract["execution"]["source_code"]["inspection_triggers"]) == 3


def test_production_context_uses_compact_progress_and_independent_acceptance():
    contract = _load(CONTRACT_PATH)
    workflow = _load(ROOT / "workflows/document-to-markdown-assets/workflow.yaml")
    during_run = contract["observability"]["during_run"]

    assert during_run["first_read"] == "progress-current.json"
    assert during_run["never_bulk_read"] == "progress.jsonl"
    assert contract["acceptance"]["passed_requires"] == "independent-validator-passed"
    assert workflow["execution_observability"]["status_meanings"]["passed"].startswith(
        "independent-validator-passed;"
    )


def test_preview_page_repair_contract_keeps_paused_work_scoped():
    pdf = _load(CONTRACT_PATH)["execution"]["ebook_conversion"]["pdf"]
    recovery = pdf["preview_recovery"]
    pause = recovery["pdf_failure_pause"]
    assert pause["threshold"] == 2
    assert pause["scope"] == "same-source-base-task-run-and-target-pages"
    assert "without-a-new-verified-page-checkpoint" in pause["repeat"]
    assert "no-budget-charge-for-cancel-or-request-replay" in pause["persistence"]
    assert pause["retry"].startswith("one-scoped-attempt-after-a-verified-")
    assert "block-mismatched-source-or-base-binding" in recovery["pdf_checkpoint_projection"]
    assert recovery["pdf_full_retry"].startswith("separate-explicit-action-only")
    assert "archive-current-verified-report-before-reusing-candidate-id" in pdf["preview_page_review"]["resume_reports"]
    delivery = pdf["preview_reader_delivery"]
    assert delivery["requires"].startswith("latest-surviving-task-with-matching-independent-acceptance")
    assert {"browser-zip", "batch-export", "revision"} <= set(delivery["applies_to"])


def test_agents_routes_daily_execution_through_the_compact_contract():
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")

    assert "contracts/workflow-a-production-runtime-context.yaml" in agents
    assert "正常生产执行不得读取 `adapters/*.py`" in agents


def test_long_tasks_default_to_detached_silent_mode():
    production = _load(CONTRACT_PATH)
    contract = _load(LONG_TASK_CONTRACT_PATH)

    assert production["execution"]["long_tasks"]["threshold_seconds"] == 30
    assert production["execution"]["long_tasks"]["default_mode"] == "detached-silent"
    assert contract["scope"]["default_mode"] == "detached-silent"
    assert contract["dialogue_policy"]["start"]["max_messages"] == 1
    assert contract["dialogue_policy"]["periodic_progress"]["max_messages"] == 0
    assert contract["dialogue_policy"]["terminal"]["max_messages"] == 1


def test_long_task_status_is_latest_only_and_agent_polling_is_forbidden():
    contract = _load(LONG_TASK_CONTRACT_PATH)
    query = contract["dialogue_policy"]["user_status_query"]
    orchestration = contract["agent_orchestration"]

    assert query["read"] == "progress-current.json"
    assert query["never_read_for_summary"] == "progress.jsonl"
    assert query["response"] == "latest-snapshot-only"
    assert orchestration["autonomous_polling"] == "forbidden"
    assert orchestration["tool_stdout_forwarding"] == "forbidden"
    assert orchestration["task_survives_conversation_close"] is True
    assert orchestration["automatic_polling_resume_on_new_conversation"] is False
    assert contract["commands"]["resume_support"] == {
        "native-pdf": "supported-reuse-existing-run-root",
        "native-pdf-batch": "supported-reuse-existing-run-root",
        "local-ocr-pdf": "supported-reuse-existing-run-root",
        "hybrid-pdf": "supported-reuse-existing-run-root-with-page-route-validation",
        "visual-pdf": "supported-reuse-existing-run-root",
        "workflow-a": "unsupported-until-source-runner-has-a-verified-in-place-resume-contract",
    }


def test_pdf_production_route_defaults_to_page_hybrid_not_full_visual():
    contract = _load(CONTRACT_PATH)
    entry = _workflow_a_entry()
    pdf_route = contract["execution"]["media_routes"]["pdf"]

    assert pdf_route["default_mode"] == "page-hybrid"
    assert pdf_route["page_routes"] == [
        "native-only",
        "native-plus-visual",
        "visual-only",
    ]
    assert pdf_route["explicit_full_visual"] == "--visual-only"
    assert "--visual-only" not in entry["pdf_execution_entrypoint"]
    assert "--visual-only" in entry["pdf_visual_only_entrypoint"]
    assert contract["execution"]["long_tasks"]["pdf_default_task_type"] == "hybrid-pdf"


def test_ebook_trigger_routes_pdfs_to_mineru_and_epub_to_native():
    production = _load(CONTRACT_PATH)
    workflow_path = ROOT / "workflows/document-to-markdown-assets/workflow.yaml"
    workflow = _load(workflow_path)
    entry = _workflow_a_entry()
    ebook_entry = entry["ebook_conversion"]
    ebook = production["execution"]["ebook_conversion"]
    pdf = ebook["pdf"]
    lifecycle = _load(LONG_TASK_CONTRACT_PATH)
    mineru_lifecycle = lifecycle["mineru_pdf_collection"]
    ebook_commands = workflow["entrypoint"]["ebook_conversion"]

    assert ebook_entry["trigger"] == ebook["trigger"] == "转换电子书格式"
    assert entry["trigger_keywords"] == ["文档转 Markdown"]
    legacy_collection = production["execution"]["pdf_collection"]
    assert entry["pdf_collection_entrypoint"] == legacy_collection["entrypoint"]
    assert legacy_collection["routes"] == ["hybrid", "native-only"]
    assert ebook_entry["pdf_default_route"] == pdf["default_route"] == "mineru"
    assert ebook_entry["pdf_collection_entrypoint"] == pdf["entrypoint"]
    assert ebook_entry["single_pdf_entrypoint"] == pdf["single_source_entrypoint"]
    assert ebook_commands["pdf_collection"] == pdf["entrypoint"]
    assert ebook_commands["single_pdf"] == pdf["single_source_entrypoint"]
    for start, command, source_flag in (
        ("start", ebook_commands["pdf_collection"], "--source-list"),
        ("single_source_start", ebook_commands["single_pdf"], "--source"),
    ):
        assert command == f"{lifecycle['commands']['entrypoint']} {mineru_lifecycle[start]}"
        assert "--task-type pdf-collection --route mineru" in command
        assert source_flag in command.split()
        assert "[--output-root <root>]" in command
        assert command.endswith("--pages all")

    assert ebook["epub"]["default_mode"] == "native-epub"
    assert ebook_entry["epub_skill"] == ebook["epub"]["skill"] == "native-epub-to-markdown"
    assert (workflow_path.parent / ebook_commands["epub_skill"]).is_file()


def test_mineru_contract_limits_local_work_and_requires_independent_acceptance():
    mineru = _load(CONTRACT_PATH)["execution"]["ebook_conversion"]["pdf"]
    lifecycle = _load(LONG_TASK_CONTRACT_PATH)["mineru_pdf_collection"]
    runtime = mineru["runtime"]

    assert runtime["version"] == "4.3.0"
    assert runtime["executable_resolution"] == [
        "--mineru-kit",
        "WORKFLOW_MINERU_KIT",
        "PATH",
        "unique-workspace-environment",
    ]
    assert runtime["parse_profile"] == {"tier": "flash", "ocr_mode": "auto", "offline": True}
    assert mineru["default_output_root"] == lifecycle["default_output_root"] == "runs/ebook-<digest>"
    assert mineru["output_root_digest_inputs"] == lifecycle["output_root_digest_inputs"] == [
        "normalized-source-selection",
        "pages",
    ]
    batch_root = "<output-root>/conversions/mineru"
    assert mineru["batch_root"] == lifecycle["new_run_root"] == batch_root
    assert mineru["scheduling"] == lifecycle["concurrency"]
    assert mineru["scheduling"]["active_books_per_queue"] == 1
    assert mineru["scheduling"]["book_jobs_override"] == "--mineru-book-jobs <1..4>"
    assert mineru["scheduling"]["machine_local_lock"] == "shared-across-managed-mineru-queues"
    assert mineru["acceptance"]["passed_requires"] == "independent-validator-passed"
    assert set(mineru["acceptance"]["retained_evidence"]) == {"raw-zip", "reports"}
    assert lifecycle["fallback_to_legacy_pdf"] == "forbidden-without-explicit-route-selection"


def test_long_task_contract_separates_the_four_consumption_categories():
    contract = _load(LONG_TASK_CONTRACT_PATH)

    assert set(contract["scope"]["problem_boundary"]) == {
        "background_task_resource_consumption",
        "current_conversation_context_consumption",
        "agent_polling_consumption",
        "user_query_consumption",
    }
