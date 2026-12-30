import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Briefcase,
  Check,
  ChevronDown,
  ChevronUp,
  Clock,
  Copy,
  Download,
  Layers,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Square,
  Terminal,
  X,
} from 'lucide-react';
import { api } from '../api';
import { LOOKBACK_PRESETS, SCRAPE_SOURCES } from '../constants';
import { formatFullDateTime, formatRelativeTime } from '../utils/format';

function formatHoursLabel(hours) {
  const preset = LOOKBACK_PRESETS.find((p) => p.hours === Number(hours));
  if (preset) return preset.label;
  return `${hours}h`;
}

export default function StatusBar({
  runs = [],
  activeTab = 'all',
  activeLocation,
  isRefreshing,
  onRefresh,
  scrapeStatus = null,
  isStartingScrape = false,
  isStoppingScrape = false,
  lookbackHours = 48,
  onLookbackHoursChange,
  onStartScrape,
  onStopScrape,
  selectedSources = null,
  defaultSources = null,
  onToggleSource,
  onResetSources,
  onOpenAddJob,
  showFailedScrapeBanner = false,
  onDismissFailedScrapeBanner,
}) {
  const [copied, setCopied] = useState(false);
  const [cliOpen, setCliOpen] = useState(false);
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const [errorsExpanded, setErrorsExpanded] = useState(false);
  const [logsExpanded, setLogsExpanded] = useState(false);

  const cliPopoverRef = useRef(null);
  const sourcesPopoverRef = useRef(null);
  const logBoxRef = useRef(null);

  const latestRun = runs[0] || null;
  const errorList = Array.isArray(latestRun?.errors) ? latestRun.errors : [];
  const hasErrors = errorList.length > 0;

  const isScraping = Boolean(scrapeStatus?.running);
  const isBusy = isScraping || isStartingScrape;

  const allSourceIds = SCRAPE_SOURCES.map((s) => s.id);
  const effectiveDefaultSources = Array.isArray(defaultSources)
    ? defaultSources
    : allSourceIds;
  const activeSources = Array.isArray(selectedSources)
    ? selectedSources
    : effectiveDefaultSources;
  const isSourcesCustomized = Array.isArray(selectedSources);
  const showSourcesBadge =
    isSourcesCustomized || activeSources.length < SCRAPE_SOURCES.length;

  const rawLogs = Array.isArray(scrapeStatus?.logs) ? scrapeStatus.logs : [];
  const recentLogs = rawLogs.slice(-20);

  const cliCommand = activeLocation?.name
    ? `docker compose run --rm worker --hours ${lookbackHours} --location "${activeLocation.name}"`
    : `docker compose run --rm worker --hours ${lookbackHours}`;

  const exportUrl = api.getExportUrl({
    format: 'csv',
    location_id: activeLocation?.id,
    include_archived: activeTab === 'archive',
  });

  // Close CLI popover on outside click or Escape
  useEffect(() => {
    if (!cliOpen) return;
    const handleMouseDown = (e) => {
      if (cliPopoverRef.current && !cliPopoverRef.current.contains(e.target)) {
        setCliOpen(false);
      }
    };
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') setCliOpen(false);
    };
    document.addEventListener('mousedown', handleMouseDown);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleMouseDown);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [cliOpen]);

  // Close Sources popover on outside click or Escape
  useEffect(() => {
    if (!sourcesOpen) return;
    const handleMouseDown = (e) => {
      if (
        sourcesPopoverRef.current &&
        !sourcesPopoverRef.current.contains(e.target)
      ) {
        setSourcesOpen(false);
      }
    };
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') setSourcesOpen(false);
    };
    document.addEventListener('mousedown', handleMouseDown);
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleMouseDown);
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [sourcesOpen]);

  // Auto-scroll expanded live log box to newest line
  useEffect(() => {
    if (logsExpanded && logBoxRef.current) {
      logBoxRef.current.scrollTop = logBoxRef.current.scrollHeight;
    }
  }, [logsExpanded, recentLogs.length, scrapeStatus?.last_line]);

  const handleCopy = async () => {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(cliCommand);
      } else {
        const ta = document.createElement('textarea');
        ta.value = cliCommand;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Fallback silent catch
    }
  };

  const scrapeScopeLabel = scrapeStatus?.params?.location
    ? scrapeStatus.params.location
    : 'All locations';
  const scrapeHoursLabel = scrapeStatus?.params?.hours
    ? formatHoursLabel(scrapeStatus.params.hours)
    : formatHoursLabel(lookbackHours);

  const showLiveStrip = isScraping;
  const showFailedStrip =
    !isScraping &&
    !scrapeStatus?.cancelled &&
    showFailedScrapeBanner &&
    scrapeStatus?.exit_code !== null &&
    scrapeStatus?.exit_code !== undefined &&
    scrapeStatus.exit_code !== 0;

  const failureHeadline =
    rawLogs.find((line) => /^\s*ERROR:/i.test(line)) ||
    scrapeStatus?.last_line ||
    '';

  // Auto-expand diagnostic logs when a scrape fails so non-technical users immediately see the cause
  useEffect(() => {
    if (showFailedStrip) {
      setLogsExpanded(true);
    }
  }, [showFailedStrip]);

  return (
    <header className="sticky top-0 z-30 border-b border-zinc-800/80 bg-zinc-950/95 backdrop-blur-md">
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-2.5 lg:px-6">
        {/* Brand & Latest Scrape Run Telemetry */}
        <div className="flex flex-wrap items-center gap-3 min-w-0">
          <div className="flex items-center gap-2.5 pr-3 border-r border-zinc-800">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-sky-500/20 to-indigo-500/20 border border-sky-500/30 text-sky-400 shadow-sm">
              <Briefcase className="h-4 w-4" />
            </div>
            <div className="leading-tight">
              <h1 className="text-sm font-semibold tracking-tight text-zinc-100">
                JobTrack
              </h1>
              <p className="text-[11px] text-zinc-500">AI Job Kanban</p>
            </div>
          </div>

          {/* Latest Run Info */}
          {latestRun ? (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span
                title={`Last scrape: ${formatFullDateTime(latestRun.ran_at)}`}
                className="inline-flex items-center gap-1.5 rounded-md bg-zinc-900 border border-zinc-800 px-2 py-1 text-zinc-300"
              >
                <Clock className="h-3.5 w-3.5 text-zinc-500" />
                <span className="text-zinc-500">Last run</span>
                <span className="font-medium text-zinc-200">
                  {formatRelativeTime(latestRun.ran_at)}
                </span>
              </span>

              {Array.isArray(latestRun.locations_run) &&
                latestRun.locations_run.length > 0 && (
                  <div className="hidden xl:flex items-center gap-1">
                    {latestRun.locations_run.map((locName) => (
                      <span
                        key={locName}
                        className="rounded-md bg-zinc-900/80 border border-zinc-800/80 px-1.5 py-0.5 text-[11px] text-zinc-400"
                      >
                        {locName}
                      </span>
                    ))}
                  </div>
                )}

              <div className="inline-flex items-center gap-2 rounded-md bg-zinc-900 border border-zinc-800 px-2.5 py-1 tabular-nums">
                <span className="text-emerald-400 font-medium">
                  +{latestRun.added_count} added
                </span>
                <span className="text-zinc-700">·</span>
                <span className="text-zinc-400">
                  {latestRun.filtered_count} filtered
                </span>
                <span className="text-zinc-700">·</span>
                <span className="text-zinc-500">
                  {latestRun.scraped_count} scraped
                </span>
              </div>

              {hasErrors && (
                <button
                  type="button"
                  onClick={() => setErrorsExpanded((prev) => !prev)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-xs font-medium text-amber-300 hover:bg-amber-500/25 transition-colors cursor-pointer"
                >
                  <AlertTriangle className="h-3.5 w-3.5" />
                  <span>
                    {errorList.length}{' '}
                    {errorList.length === 1 ? 'warning' : 'warnings'}
                  </span>
                  {errorsExpanded ? (
                    <ChevronUp className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5" />
                  )}
                </button>
              )}
            </div>
          ) : (
            <span className="inline-flex items-center gap-1.5 rounded-md bg-zinc-900/70 border border-zinc-800/80 px-2.5 py-1 text-xs text-zinc-500">
              <Clock className="h-3.5 w-3.5" />
              No scrape runs yet
            </span>
          )}
        </div>

        {/* Right: Sources, Run Scrape (Primary), Add Job, Export CSV, CLI Popover, Refresh */}
        <div className="flex flex-wrap items-center gap-2 max-w-full">
          {/* Sources Override Popover */}
          <div ref={sourcesPopoverRef} className="relative">
            <button
              type="button"
              disabled={isBusy}
              onClick={() => setSourcesOpen((prev) => !prev)}
              aria-expanded={sourcesOpen}
              aria-label="Select scrape sources"
              title="Choose which job board sources to include for this run"
              className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-medium transition-colors shrink-0 disabled:opacity-50 cursor-pointer ${
                sourcesOpen || isSourcesCustomized
                  ? 'border-sky-500/45 bg-sky-500/15 text-sky-200'
                  : 'border-zinc-800 bg-zinc-900 text-zinc-300 hover:border-zinc-700 hover:bg-zinc-800'
              }`}
            >
              <Layers className="h-3.5 w-3.5 text-zinc-400" />
              <span className="hidden sm:inline">Sources</span>
              {showSourcesBadge && (
                <span className="rounded bg-zinc-950/70 border border-sky-500/30 px-1 py-0.5 text-[10px] font-semibold leading-none tabular-nums text-sky-300">
                  {activeSources.length}/{SCRAPE_SOURCES.length}
                </span>
              )}
            </button>

            {sourcesOpen && (
              <div className="absolute right-0 top-full mt-2 z-40 w-[290px] sm:w-[320px] rounded-xl border border-zinc-800 bg-zinc-900 p-3 shadow-2xl">
                <div className="flex items-center justify-between gap-2 pb-2 mb-2 border-b border-zinc-800">
                  <div>
                    <p className="text-xs font-semibold text-zinc-100">
                      Scrape Sources
                    </p>
                    <p className="text-[11px] text-zinc-500">
                      {isSourcesCustomized
                        ? 'Override active for next run'
                        : 'Using Settings defaults'}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => onResetSources?.()}
                    disabled={!isSourcesCustomized}
                    className="text-[11px] font-medium text-sky-400 hover:text-sky-300 disabled:text-zinc-600 disabled:cursor-not-allowed cursor-pointer"
                  >
                    Reset to defaults
                  </button>
                </div>

                <div className="space-y-1">
                  {SCRAPE_SOURCES.map((source) => {
                    const checked = activeSources.includes(source.id);
                    return (
                      <label
                        key={source.id}
                        className={`flex items-start gap-2.5 rounded-lg border px-2.5 py-2 transition-colors cursor-pointer ${
                          checked
                            ? 'border-zinc-700/80 bg-zinc-950/70'
                            : 'border-transparent hover:bg-zinc-800/50'
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => onToggleSource?.(source.id)}
                          className="mt-0.5 h-3.5 w-3.5 rounded border-zinc-700 bg-zinc-950 accent-sky-500 cursor-pointer"
                        />
                        <div className="min-w-0 leading-snug">
                          <div className="text-xs font-medium text-zinc-200">
                            {source.label}
                          </div>
                          <div className="text-[11px] text-zinc-500">
                            {source.description}
                          </div>
                        </div>
                      </label>
                    );
                  })}
                </div>
              </div>
            )}
          </div>

          {/* Lookback Selector + Run Scrape Trigger */}
          <div className="inline-flex h-8 items-center gap-1 rounded-lg border border-sky-500/40 bg-zinc-900/90 p-0.5 shadow-sm">
            <select
              aria-label="Scrape lookback window"
              value={lookbackHours}
              disabled={isBusy}
              onChange={(e) =>
                onLookbackHoursChange?.(Number(e.target.value))
              }
              title="Lookback window for postings"
              className="h-7 rounded-md bg-transparent pl-2 pr-2 text-xs font-medium leading-none text-zinc-200 focus:outline-none disabled:opacity-50 shrink-0 cursor-pointer"
            >
              {LOOKBACK_PRESETS.map((preset) => (
                <option
                  key={preset.hours}
                  value={preset.hours}
                  className="bg-zinc-900 text-zinc-100"
                >
                  {preset.label}
                </option>
              ))}
            </select>

            <span
              aria-hidden="true"
              className="h-4 w-px bg-zinc-800 shrink-0"
            />

            <button
              type="button"
              disabled={isBusy || activeSources.length === 0}
              onClick={onStartScrape}
              title={
                activeSources.length === 0
                  ? 'Select at least one scrape source first'
                  : activeLocation?.name
                    ? `Scrape "${activeLocation.name}" jobs posted in the last ${formatHoursLabel(lookbackHours)}`
                    : `Scrape all enabled locations posted in the last ${formatHoursLabel(lookbackHours)}`
              }
              className="inline-flex h-7 items-center gap-1 rounded-md bg-sky-500 px-2.5 text-xs font-semibold text-zinc-950 hover:bg-sky-400 disabled:bg-sky-500/70 disabled:cursor-not-allowed transition-colors shrink-0 whitespace-nowrap cursor-pointer"
            >
              {isBusy ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>Scraping…</span>
                </>
              ) : (
                <>
                  <Play className="h-3 w-3 fill-current" />
                  <span>Run Scrape</span>
                </>
              )}
            </button>
          </div>

          {/* Add Job Manually */}
          {onOpenAddJob && (
            <button
              type="button"
              onClick={onOpenAddJob}
              title="Add a job manually by URL or pasted description"
              className="inline-flex h-8 items-center gap-1 rounded-lg border border-emerald-500/35 bg-emerald-500/10 px-2.5 text-xs font-medium text-emerald-300 hover:border-emerald-400/50 hover:bg-emerald-500/20 transition-colors shrink-0 cursor-pointer"
            >
              <Plus className="h-3.5 w-3.5" />
              <span>Add Job</span>
            </button>
          )}

          {/* Export CSV Button */}
          <a
            href={exportUrl}
            download="jobs_export.csv"
            title={
              activeLocation?.name
                ? `Export "${activeLocation.name}" jobs to CSV`
                : activeTab === 'archive'
                  ? 'Export all jobs (including archived & ignored) to CSV'
                  : 'Export all active jobs to CSV'
            }
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-zinc-800 bg-zinc-900 px-2.5 text-xs font-medium text-zinc-200 hover:border-zinc-700 hover:bg-zinc-800 transition-colors shrink-0"
          >
            <Download className="h-3.5 w-3.5 text-zinc-400" />
            <span>Export CSV</span>
          </a>

          {/* Secondary CLI Command Popover */}
          <div ref={cliPopoverRef} className="relative">
            <button
              type="button"
              onClick={() => setCliOpen((prev) => !prev)}
              aria-expanded={cliOpen}
              aria-label="CLI scrape command"
              title="Copy CLI scrape command"
              className={`inline-flex h-8 w-8 items-center justify-center rounded-lg border transition-colors shrink-0 cursor-pointer ${
                cliOpen
                  ? 'border-sky-500/50 bg-sky-500/15 text-sky-300'
                  : 'border-zinc-800 bg-zinc-900 text-zinc-400 hover:border-zinc-700 hover:text-zinc-100'
              }`}
            >
              <Terminal className="h-3.5 w-3.5" />
            </button>

            {cliOpen && (
              <div className="absolute right-0 top-full mt-2 z-40 w-[330px] sm:w-[440px] rounded-xl border border-zinc-800 bg-zinc-900 p-3 shadow-2xl">
                <div className="flex items-center justify-between gap-2 mb-2">
                  <div className="flex items-center gap-1.5">
                    <Terminal className="h-3.5 w-3.5 text-sky-400" />
                    <span className="text-xs font-semibold text-zinc-200">
                      Run via CLI
                    </span>
                    <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] font-medium text-zinc-400">
                      {activeLocation?.name || 'All enabled locations'}
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setCliOpen(false)}
                    className="rounded p-0.5 text-zinc-500 hover:bg-zinc-800 hover:text-zinc-200 cursor-pointer"
                    aria-label="Close CLI command popover"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>

                <div className="flex items-center gap-2 rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-2">
                  <code
                    className="flex-1 overflow-x-auto whitespace-nowrap font-mono text-[11px] text-zinc-300"
                    title={cliCommand}
                  >
                    {cliCommand}
                  </code>
                  <button
                    type="button"
                    onClick={handleCopy}
                    className={`inline-flex items-center gap-1 rounded-md px-2 py-1 text-[11px] font-medium transition-colors shrink-0 cursor-pointer ${
                      copied
                        ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/40'
                        : 'bg-zinc-800 text-zinc-200 border border-zinc-700 hover:bg-zinc-700'
                    }`}
                  >
                    {copied ? (
                      <>
                        <Check className="h-3 w-3" />
                        <span>Copied</span>
                      </>
                    ) : (
                      <>
                        <Copy className="h-3 w-3" />
                        <span>Copy</span>
                      </>
                    )}
                  </button>
                </div>
              </div>
            )}
          </div>

          {/* Refresh Data */}
          <button
            type="button"
            onClick={onRefresh}
            disabled={isRefreshing}
            title="Refresh data from database"
            className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-zinc-800 bg-zinc-900 text-zinc-400 hover:border-zinc-700 hover:text-zinc-100 disabled:opacity-50 transition-colors shrink-0 cursor-pointer"
          >
            <RefreshCw
              className={`h-3.5 w-3.5 ${isRefreshing ? 'animate-spin' : ''}`}
            />
          </button>
        </div>
      </div>

      {/* Live Scrape Progress Strip */}
      {showLiveStrip && (
        <div className="border-t border-sky-500/25 bg-sky-950/25 px-4 py-2 lg:px-6">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5 min-w-0">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-400 shrink-0" />
              <span className="shrink-0 rounded border border-sky-500/30 bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-sky-300">
                {scrapeScopeLabel} · {scrapeHoursLabel}
              </span>
              <span
                className="truncate font-mono text-xs text-sky-100/90"
                title={scrapeStatus?.last_line || 'Starting scrape worker…'}
              >
                {scrapeStatus?.last_line || 'Starting scrape worker…'}
              </span>
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              {onStopScrape && (
                <button
                  type="button"
                  disabled={isStoppingScrape}
                  onClick={onStopScrape}
                  className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/15 px-2 py-0.5 text-[11px] font-medium text-rose-200 hover:bg-rose-500/25 disabled:opacity-60 disabled:cursor-not-allowed transition-colors shrink-0 cursor-pointer"
                >
                  {isStoppingScrape ? (
                    <>
                      <Loader2 className="h-3 w-3 animate-spin" />
                      <span>Stopping…</span>
                    </>
                  ) : (
                    <>
                      <Square className="h-2.5 w-2.5 fill-current" />
                      <span>Cancel</span>
                    </>
                  )}
                </button>
              )}

              <button
                type="button"
                onClick={() => setLogsExpanded((prev) => !prev)}
                className="inline-flex items-center gap-1 rounded-md border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-300 hover:bg-sky-500/20 transition-colors shrink-0 cursor-pointer"
              >
                <span>
                  {logsExpanded ? 'Hide logs' : `Logs (${recentLogs.length})`}
                </span>
                {logsExpanded ? (
                  <ChevronUp className="h-3 w-3" />
                ) : (
                  <ChevronDown className="h-3 w-3" />
                )}
              </button>
            </div>
          </div>

          {logsExpanded && (
            <div
              ref={logBoxRef}
              className="mt-2 max-h-52 overflow-y-auto rounded-lg border border-zinc-800/90 bg-zinc-950/90 p-2.5 font-mono text-[11px] leading-relaxed text-zinc-300"
            >
              {recentLogs.length > 0 ? (
                recentLogs.map((line, idx) => (
                  <div key={idx} className="whitespace-pre-wrap break-words">
                    {line}
                  </div>
                ))
              ) : (
                <div className="text-zinc-500">Waiting for worker output…</div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Dismissible Failed Scrape Diagnostics Strip */}
      {showFailedStrip && (
        <div className="border-t border-rose-500/30 bg-rose-950/30 px-4 py-2 lg:px-6">
          <div className="flex items-center justify-between gap-3">
            <div className="flex items-center gap-2.5 min-w-0">
              <AlertTriangle className="h-3.5 w-3.5 text-rose-400 shrink-0" />
              <span className="shrink-0 text-xs font-semibold text-rose-300">
                Scrape exited with code {scrapeStatus.exit_code}
              </span>
              {failureHeadline && (
                <span
                  className="truncate font-mono text-xs text-rose-200/80"
                  title={failureHeadline}
                >
                  {failureHeadline}
                </span>
              )}
            </div>

            <div className="flex items-center gap-1.5 shrink-0">
              {recentLogs.length > 0 && (
                <button
                  type="button"
                  onClick={() => setLogsExpanded((prev) => !prev)}
                  className="inline-flex items-center gap-1 rounded-md border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-[11px] font-medium text-rose-300 hover:bg-rose-500/20 transition-colors cursor-pointer"
                >
                  <span>
                    {logsExpanded ? 'Hide logs' : `Logs (${recentLogs.length})`}
                  </span>
                  {logsExpanded ? (
                    <ChevronUp className="h-3 w-3" />
                  ) : (
                    <ChevronDown className="h-3 w-3" />
                  )}
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  setLogsExpanded(false);
                  onDismissFailedScrapeBanner?.();
                }}
                className="rounded p-1 text-rose-300/70 hover:bg-rose-500/15 hover:text-rose-200 cursor-pointer"
                aria-label="Dismiss scrape error strip"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {logsExpanded && recentLogs.length > 0 && (
            <div
              ref={logBoxRef}
              className="mt-2 max-h-52 overflow-y-auto rounded-lg border border-rose-500/25 bg-zinc-950/90 p-2.5 font-mono text-[11px] leading-relaxed text-rose-100/90"
            >
              {recentLogs.map((line, idx) => (
                <div key={idx} className="whitespace-pre-wrap break-words">
                  {line}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Expandable Scrape Run Errors / Warnings Banner */}
      {hasErrors && errorsExpanded && (
        <div className="border-t border-amber-500/25 bg-amber-950/30 px-4 py-2.5 lg:px-6">
          <div className="flex items-start justify-between gap-4">
            <div className="space-y-1 min-w-0">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-300">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                <span>
                  Scrape Run Warnings / Errors (
                  {formatFullDateTime(latestRun.ran_at)})
                </span>
              </div>
              <ul className="space-y-1 pl-5 list-disc text-xs text-amber-200/90 font-mono">
                {errorList.map((errMsg, idx) => (
                  <li key={idx} className="break-words">
                    {errMsg}
                  </li>
                ))}
              </ul>
            </div>
            <button
              type="button"
              onClick={() => setErrorsExpanded(false)}
              className="rounded-md p-1 text-amber-300/70 hover:bg-amber-500/15 hover:text-amber-200 transition-colors cursor-pointer"
              aria-label="Close warnings panel"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>
      )}
    </header>
  );
}
