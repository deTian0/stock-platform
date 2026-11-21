<#
.SYNOPSIS
  Smoke-check required docs exist and internal markdown links resolve.

.DESCRIPTION
  Used locally and in CI (via pwsh). Fails on missing relative targets.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = Resolve-Path (Join-Path $PSScriptRoot '..')
Set-Location $root

$required = @(
  'VERSION',
  'README.md',
  'CHANGELOG.md',
  'CONTRIBUTING.md',
  'AGENTS.md',
  'docs/STATUS.md',
  'docs/ROADMAP.md',
  'docs/versioning.md',
  'docs/architecture/0001-target-architecture.md',
  'docs/architecture/0002-m0-2-contracts.md',
  'docs/architecture/0003-providers-normalize-symbol.md',
  'docs/architecture/0004-replay-daily-realtime.md',
  'docs/architecture/0005-em-get-capability-matrix.md',
  'docs/architecture/0006-workbench-shell.md',
  'docs/architecture/0007-fail-closed-alignment.md',
  'docs/architecture/0008-research-lvrev-pit.md',
  'docs/architecture/0009-agent-plugins.md',
  'docs/architecture/0010-market-strategy-global.md',
  'docs/architecture/0011-paper-execution-safety.md',
  'docs/architecture/0012-v1-product-boundary.md',
  'docs/architecture/0013-astock-http-live.md',
  'docs/architecture/0014-global-http-live.md',
  'docs/architecture/0015-cn-trading-calendar.md',
  'docs/architecture/0016-workbench-minimal-ui.md',
  'docs/architecture/0017-light-debate.md',
  'docs/architecture/0018-us-hk-trading-calendar.md',
  'docs/architecture/0019-multi-market-paper-timing.md',
  'docs/architecture/0020-cn-fund-flow.md',
  'docs/architecture/0021-cn-lhb.md',
  'docs/architecture/0022-cn-unlock.md',
  'docs/architecture/0023-cn-minute.md',
  'docs/architecture/0024-cn-depth5.md',
  'docs/architecture/0025-cn-financial.md',
  'docs/architecture/0026-cn-adj-factor.md',
  'docs/architecture/0027-cn-full-minute.md',
  'docs/architecture/0028-cn-apply-adjust.md',
  'docs/architecture/0029-cn-universe-cross-section.md',
  'docs/architecture/0030-cn-daily-refresh.md',
  'docs/architecture/0031-live-presets-em-circuit.md',
  'docs/architecture/0032-ops-health.md',
  'docs/architecture/0033-recommend-performance.md',
  'docs/architecture/0034-optional-llm-debate.md',
  'docs/architecture/0035-strategy-config-compare.md',
  'docs/architecture/0036-broker-port.md',
  'docs/architecture/0037-ths-sim-broker.md',
  'docs/architecture/0038-ths-sim-gates.md',
  'docs/architecture/0039-phase-d-e2e.md',
  'docs/architecture/0040-daily-universe-readable-reasons.md',
  'docs/architecture/0041-daily-pipeline.md',
  'docs/architecture/0042-sector-fund-flow-news.md',
  'docs/architecture/0043-portfolio-paper-performance.md',
  'docs/architecture/0044-calendar-2028-scheduler.md',
  'docs/architecture/0045-llm-cost-quality.md',
  'docs/architecture/0046-workbench-ia-wizard.md',
  'docs/architecture/0047-workbench-ui-progressive.md',
  'docs/architecture/0048-tushare-http-provider.md',
  'docs/architecture/0050-engine-pit-fundamentals-readonly.md',
  'docs/architecture/0051-concept-blocks.md',
  'docs/architecture/0052-tsp-ui-subset.md',
  'docs/architecture/0053-intel-report-brief-crosswalk.md',
  'docs/architecture/0054-data-source-adapters.md',
  'docs/architecture/0055-market-universe.md',
  'docs/architecture/0056-ranking-boards.md',
  'docs/architecture/0057-hit-tracking.md',
  'docs/architecture/0058-market-db-source-of-truth.md',
  'docs/architecture/0059-picks-backtest-parity.md',
  'docs/architecture/0060-strategy-ab-full-engine.md',
  'docs/architecture/0061-factor-library-admission.md',
  'docs/architecture/0062-gate-parameter-sensitivity.md',
  'docs/architecture/0063-industry-neutralization.md',
  'docs/architecture/0064-live-trading-charter.md',
  'docs/architecture/0065-llm-debate-lane.md',
  'docs/architecture/0066-refresh-throughput-and-env-loading.md',
  'docs/architecture/0067-workbuddy-mcp-bridge.md',
  'docs/architecture/0068-performance-pnl-closed-loop.md',
  'docs/architecture/0069-test-data-isolation.md',
  'docs/architecture/0070-daily-loop-self-sufficiency.md',
  'docs/architecture/0071-report-html-theme.md',
  'docs/architecture/0072-symbol-master-name-authority.md',
  'docs/architecture/0073-daily-loop-health-single-point.md',
  'docs/architecture/0074-performance-proxy-ledger.md',
  'docs/architecture/0075-loop-health-export-and-history.md',
  'docs/architecture/0076-ops-run-ledger-and-brief-continuity.md',
  'docs/architecture/0077-strategy-adoption-gate.md',
  'docs/architecture/0078-loss-attribution.md',
  'docs/architecture/0079-settle-after-on-premarket.md',
  'docs/architecture/0082-day-quote-attribution.md',
  'docs/architecture/0083-digest-pre-post-and-secondary-pick.md',
  'docs/architecture/0084-secondary-pick-import-blocks.md',
  'docs/architecture/0085-ohlc-multi-source-fallback.md',
  'docs/architecture/0086-westock-fourth-source-and-provider.md',
  'docs/architecture/0087-brief-due-and-ok-summary.md',
  'docs/architecture/0088-llm-sidecar-package-boundary.md',
  'docs/architecture/0089-llm-provider-selection.md',
  'docs/architecture/0090-benchmark-identity-and-sh-fund-prefix.md',
  'docs/architecture/0091-data-quality-scan.md',
  'docs/architecture/0092-etf-universe-platform-side.md',
  'docs/architecture/0093-multi-strategy-shadow-board.md',
  'docs/architecture/0094-lvrev-trail-tp-exit.md',
  'docs/architecture/0095-aux-market-store.md',
  'docs/architecture/0096-midday-digest-session.md',
  'docs/architecture/0097-holdings-single-source-and-post-close.md',
  'docs/architecture/0098-shadow-explanation-and-paper-capital.md',
  'docs/architecture/0099-paper-auto-ledger.md',
  'docs/contracts/benchmark-identity.md',
  'docs/contracts/data-quality.md',
  'docs/contracts/multi-strategy-shadow.md',
  'docs/ops/llm-providers.md',
  'docs/ops/cli-catalog.md',
  'docs/ops/refresh-and-fixtures.md',
  'docs/ops/daily-universe.md',
  'docs/ops/daily-pipeline.md',
  'docs/ops/scheduler.md',
  'docs/ops/calendar-maintenance.md',
  'docs/ops/live-startup.md',
  'docs/ops/engine-market-db.md',
  'docs/ops/market-universe-benchmark.md',
  'docs/ops/factor-ic-benchmark.md',
  'docs/ops/gate-sensitivity-benchmark.md',
  'docs/ops/neutralization-benchmark.md',
  'docs/ops/broker-port-honesty.md',
  'docs/ops/paper-cabin.md',
  'docs/ops/paper-auto.md',
  'docs/ops/lvrev-trail-tp.md',
  'docs/ops/workbuddy-runbook.md',
  'docs/ops/midday-digest.md',
  'docs/ops/aux-market.md',
  'docs/ops/shadow-board.md',
  'docs/ops/m-d6-batch-recipe-upstream-feedback.md',
  'docs/README.md',
  'docs/plans/README.md',
  'docs/plans/workspace-projects-capability-inventory.md',
  'docs/plans/capability-domain-merge-roadmap.md',
  'docs/plans/usable-recommend-review-milestones.md',
  'docs/plans/market-report-dashboard-merge-milestones.md',
  'docs/plans/m-d1-capability-gap-matrix.md',
  'docs/plans/m-r1-tsp-backtest-first-knife.md',
  'docs/plans/m-a1-tradingagents-portability.md',
  'docs/plans/trading-system-roadmap.md',
  'docs/plans/b3-cost-model-milestone.md',
  'docs/plans/dual-line-responsibility.md',
  'docs/plans/duplicate-implementation-convergence.md',
  'docs/plans/opensource-sanitization.md',
  'docs/plans/llm-vs-deterministic-boundary.md',
  'docs/plans/next-milestones-t3-cli-y2-fix-r5.md',
  'docs/plans/multi-strategy-final-board.md',
  'docs/plans/s2-event-theme-data.md',
  'docs/plans/shadow-s4-s5-diagnosis.md',
  'docs/plans/lvrev-enhancement.md',
  'docs/plans/lvrev-entry-filter.md',
  'docs/plans/midday-session.md',
  'docs/ops/local-runtime.md',
  'docs/archive/README.md',
  'docs/archive/handoffs/handoff-v4.2.0.md',
  'docs/archive/handoffs/handoff-v4.3.0.md',
  'docs/archive/handoffs/handoff-v4.3.1.md',
  'docs/archive/handoffs/handoff-v4.4.0.md',
  'docs/engineering/README.md',
  'docs/engineering/openapi-testing-ci.md',
  'docs/upstream/README.md',
  'docs/upstream/a-stock-data-em-get-recipe.md',
  'docs/upstream/global-stock-symbol-semantics.md',
  'docs/upstream/a-stock-engine-lvrev-notes.md',
  'docs/upstream/tick-stock-panel-notes.md',
  'docs/upstream/tradingagents-roles-notes.md',
  'docs/upstream/v2-execution-safety-notes.md',
  'docs/upstream/market-report-dashboard-capability-report.md',
  'docs/upstream/market-report-templates/README.md',
  'docs/upstream-archive.md',
  'docs/release-checklist.md',
  'docs/contracts/datasets.md',
  'docs/contracts/capability-matrix.md',
  'docs/contracts/market-strategy.md',
  'docs/contracts/eastmoney-http.md',
  'docs/contracts/portfolio-metrics.md',
  'docs/contracts/cost-model.md',
  'docs/contracts/asset-classes.md',
  'docs/contracts/trading-rules.md',
  'docs/contracts/data-source-adapters.md',
  'docs/contracts/market-universe.md',
  'docs/contracts/rankings.md',
  'docs/contracts/hit-tracking.md',
  'docs/contracts/picks-backtest.md',
  'docs/contracts/strategy-ab.md',
  'docs/contracts/factor-library.md',
  'docs/contracts/gate-sensitivity.md',
  'docs/contracts/industry-neutralization.md',
  'docs/contracts/compliance-boundary.md',
  'docs/contracts/debate-lane.md',
  'docs/contracts/dotenv-loading.md',
  'docs/contracts/refresh-throughput.md',
  'docs/contracts/performance-pnl.md',
  'docs/contracts/symbol-naming.md',
  'docs/contracts/loop-health.md',
  'docs/contracts/performance-proxy.md',
  'docs/contracts/ops-ledger.md',
  'docs/contracts/adoption-gate.md',
  'docs/contracts/attribution.md',
  'docs/contracts/day-quote.md',
  'scripts/release_tag.ps1',
  'scripts/check_docs.ps1',
  'scripts/check_versions.ps1',
  'packages/providers/README.md',
  'packages/providers/pyproject.toml',
  'packages/providers/src/stock_platform_providers/__init__.py',
  'apps/workbench/README.md',
  'apps/workbench/pyproject.toml',
  'apps/workbench/src/stock_platform_workbench/__init__.py',
  'packages/research/README.md',
  'packages/research/pyproject.toml',
  'packages/research/src/stock_platform_research/__init__.py',
  'packages/agents/README.md',
  'packages/agents/pyproject.toml',
  'packages/agents/src/stock_platform_agents/__init__.py',
  'packages/execution/README.md',
  'packages/execution/pyproject.toml',
  'packages/execution/src/stock_platform_execution/__init__.py'
)

$failed = $false
foreach ($rel in $required) {
  $path = Join-Path $root $rel
  if (-not (Test-Path $path)) {
    Write-Error "Missing required file: $rel"
    $failed = $true
  }
}

$ver = (Get-Content (Join-Path $root 'VERSION') -Raw).Trim()
if ($ver -notmatch '^\d+\.\d+\.\d+') {
  Write-Error "VERSION not semver-ish: $ver"
  $failed = $true
}
$changelog = Get-Content (Join-Path $root 'CHANGELOG.md') -Raw
if ($changelog -notmatch [regex]::Escape("[$ver]")) {
  Write-Error "CHANGELOG.md missing section [$ver]"
  $failed = $true
}

# Relative markdown links: ](path) or ](path#anchor) — skip http(s), mailto, anchors-only
# Skip machine-local / IDE scratch so private md cannot fail public CI.
$mdFiles = Get-ChildItem -Path $root -Recurse -Filter *.md |
  Where-Object {
    $_.FullName -notmatch '\\\.git\\' -and
    $_.FullName -notmatch '\\\.venv\\' -and
    $_.FullName -notmatch '\\node_modules\\' -and
    $_.FullName -notmatch '\\local\\' -and
    $_.FullName -notmatch '\\data\\' -and
    $_.FullName -notmatch '\\\.cursor\\' -and
    $_.FullName -notmatch '\\\.workbuddy\\' -and
    $_.FullName -notmatch '\\_[^\\]*\\'
  }

$linkPattern = '\[([^\]]+)\]\(([^)]+)\)'
foreach ($file in $mdFiles) {
  $text = Get-Content $file.FullName -Raw
  foreach ($m in [regex]::Matches($text, $linkPattern)) {
    $target = $m.Groups[2].Value.Trim()
    if ($target -match '^(https?://|mailto:|#)') { continue }
    $pathPart = ($target -split '#', 2)[0]
    if ([string]::IsNullOrWhiteSpace($pathPart)) { continue }
    $resolved = [System.IO.Path]::GetFullPath((Join-Path $file.DirectoryName $pathPart))
    if (-not (Test-Path -LiteralPath $resolved)) {
      $relFile = $file.FullName.Substring($root.Path.Length).TrimStart('\', '/')
      Write-Error "Broken link in ${relFile}: ($target)"
      $failed = $true
    }
  }
}

if ($failed) {
  throw 'docs check failed'
}

Write-Host "docs check OK (VERSION=$ver, files=$($required.Count), md=$($mdFiles.Count))"
