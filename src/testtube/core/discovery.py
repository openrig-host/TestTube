"""Discovery orchestration across manifest tests and configured adapters."""

from __future__ import annotations

from pathlib import Path

from testtube.constants import SCHEMA_VERSION, AdapterKind
from testtube.core.adapters.base import AdapterContext, TestAdapter
from testtube.core.adapters.command import CommandAdapter
from testtube.core.adapters.ctest import CTestAdapter
from testtube.models import DiscoveryItem, DiscoveryReport, Manifest


def default_adapters() -> dict[AdapterKind, TestAdapter]:
    return {
        AdapterKind.COMMAND: CommandAdapter(),
        AdapterKind.CTEST: CTestAdapter(),
    }


def discover_tests(
    manifest: Manifest,
    project_root: Path,
    available_capabilities: frozenset[str],
    build_dir: Path | None = None,
    build_config: str = "",
    adapters: dict[AdapterKind, TestAdapter] | None = None,
    tier_filter: str | None = None,
) -> DiscoveryReport:
    adapter_map = adapters or default_adapters()
    context = AdapterContext(
        project_root=project_root.resolve(),
        build_dir=build_dir.resolve() if build_dir else None,
        build_config=build_config,
        available_capabilities=available_capabilities,
        logs_dir=project_root.resolve(),
        native_dir=project_root.resolve(),
    )

    items: list[DiscoveryItem] = []
    errors: list[str] = []
    selected_count = 0

    for test_def in sorted(manifest.tests, key=lambda item: item.id):
        if not test_def.enabled:
            continue
        if tier_filter and tier_filter != "all" and test_def.tier != tier_filter:
            continue
        selected_count += 1
        adapter = adapter_map.get(test_def.adapter)
        if adapter is None:
            msg = f"No adapter registered for {test_def.adapter.value} (test {test_def.id})"
            errors.append(msg)
            items.append(
                DiscoveryItem(
                    test_id=test_def.id,
                    adapter=test_def.adapter.value,
                    found=False,
                    matched_targets=(),
                    missing_capabilities=(),
                    reason=msg,
                )
            )
            continue
        item = adapter.discover(test_def, context)
        items.append(item)
        if not item.found and test_def.required:
            errors.append(f"{test_def.id}: {item.reason}")

    if selected_count == 0:
        errors.append("Discovery selected zero enabled tests")

    return DiscoveryReport(
        schema_version=SCHEMA_VERSION,
        project=manifest.project,
        manifest_hash=manifest.manifest_hash,
        items=tuple(items),
        errors=tuple(errors),
        ok=(len(errors) == 0),
    )
