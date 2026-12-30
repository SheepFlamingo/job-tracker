import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  Bell,
  Check,
  Clock,
  FileText,
  Layers,
  Loader2,
  Plus,
  Save,
  Send,
  Shield,
  SlidersHorizontal,
  Upload,
} from 'lucide-react';
import { api } from '../api';
import {
  CLEARANCE_OPTIONS,
  DEFAULT_FOLLOWUP_DAYS,
  SCRAPE_SOURCES,
} from '../constants';
import { formatFullDateTime } from '../utils/format';
import TagChipInput from './TagChipInput';

const DEFAULT_ENABLED_SOURCES = {
  jobspy: true,
  builtin: true,
  watchlists: true,
  remotive: true,
  usajobs: true,
};

function mergeEnabledSources(raw) {
  const merged = { ...DEFAULT_ENABLED_SOURCES };
  if (raw && typeof raw === 'object') {
    for (const source of SCRAPE_SOURCES) {
      if (typeof raw[source.id] === 'boolean') {
        merged[source.id] = raw[source.id];
      }
    }
  }
  return merged;
}

const QUICK_BLOCKED_TITLES = [
  'Senior',
  'Sr.',
  'Staff',
  'Lead',
  'Manager',
  'Director',
  'Level 3+',
];

function parseMaxYoeHint(experienceRange) {
  const text = String(experienceRange || '').trim();
  if (!text) return null;
  const bounded = text.match(/\b\d{1,2}\s*(?:[-–—]|to)\s*(\d{1,2})(?!\s*\+)\s*(?:years?|yrs?)?\b/i);
  if (bounded) {
    const val = Number.parseInt(bounded[1], 10);
    return val >= 0 && val <= 30 ? val : null;
  }
  const upper = text.match(
    /\b(?:up\s+to|max(?:imum)?|under|less\s+than)\s+(\d{1,2})(?!\s*\+)\s*(?:years?|yrs?)?\b|<=\s*(\d{1,2})(?!\s*\+)\s*(?:years?|yrs?)?\b/i
  );
  if (upper) {
    const val = Number.parseInt(upper[1] || upper[2], 10);
    return val >= 0 && val <= 30 ? val : null;
  }
  const exact = text.match(/^\s*(\d{1,2})\s*(?:years?|yrs?)?\s*$/i);
  if (exact) {
    const val = Number.parseInt(exact[1], 10);
    return val >= 0 && val <= 30 ? val : null;
  }
  return null;
}

export default function SettingsView({ onConfigOrResumeUpdated }) {
  // Config state
  const [configLoading, setConfigLoading] = useState(true);
  const [configSaving, setConfigSaving] = useState(false);
  const [configStatus, setConfigStatus] = useState(null); // { type: 'ok'|'err', text }
  const [configUpdatedAt, setConfigUpdatedAt] = useState('');
  const [config, setConfig] = useState({
    target_roles: [],
    experience_range: '',
    blocked_titles: [],
    blocked_cohorts: [],
    company_watchlists: [],
    confidence_threshold: 80,
    notification_threshold: null,
    webhook_url: '',
    enabled_sources: { ...DEFAULT_ENABLED_SOURCES },
    followup_days: DEFAULT_FOLLOWUP_DAYS,
    lookback_hours: 48,
    global_scoring_notes: '',
    clearance_status: 'None',
  });
  const [webhookTesting, setWebhookTesting] = useState(false);
  const [webhookStatus, setWebhookStatus] = useState(null); // { type: 'ok'|'err', text }

  // Resume state
  const [resumeLoading, setResumeLoading] = useState(true);
  const [resumeSaving, setResumeSaving] = useState(false);
  const [resumeUploading, setResumeUploading] = useState(false);
  const [resumeStatus, setResumeStatus] = useState(null); // { type: 'ok'|'err', text }
  const [resume, setResume] = useState({
    content: '',
    filename: '',
    updated_at: '',
  });

  const fileInputRef = useRef(null);

  useEffect(() => {
    let cancelled = false;

    async function loadSettings() {
      try {
        const [cfg, res] = await Promise.all([
          api.getConfig(),
          api.getResume(),
        ]);
        if (cancelled) return;
        const loadedThreshold =
          typeof cfg.confidence_threshold === 'number'
            ? cfg.confidence_threshold
            : 80;
        const loadedNotify =
          typeof cfg.notification_threshold === 'number' &&
          !Number.isNaN(cfg.notification_threshold)
            ? Math.min(100, Math.max(loadedThreshold, Math.round(cfg.notification_threshold)))
            : null;
        setConfig({
          target_roles: Array.isArray(cfg.target_roles) ? cfg.target_roles : [],
          experience_range: cfg.experience_range ?? '',
          blocked_titles: Array.isArray(cfg.blocked_titles) ? cfg.blocked_titles : [],
          blocked_cohorts: Array.isArray(cfg.blocked_cohorts) ? cfg.blocked_cohorts : [],
          company_watchlists: Array.isArray(cfg.company_watchlists)
            ? cfg.company_watchlists
            : [],
          confidence_threshold: loadedThreshold,
          notification_threshold: loadedNotify,
          webhook_url: typeof cfg.webhook_url === 'string' ? cfg.webhook_url : '',
          enabled_sources: mergeEnabledSources(cfg.enabled_sources),
          followup_days:
            typeof cfg.followup_days === 'number' && !Number.isNaN(cfg.followup_days)
              ? Math.min(90, Math.max(1, Math.round(cfg.followup_days)))
              : DEFAULT_FOLLOWUP_DAYS,
          lookback_hours:
            typeof cfg.lookback_hours === 'number' ? cfg.lookback_hours : 48,
          global_scoring_notes: cfg.global_scoring_notes ?? '',
          clearance_status: CLEARANCE_OPTIONS.includes(cfg.clearance_status)
            ? cfg.clearance_status
            : 'None',
        });
        setConfigUpdatedAt(cfg.updated_at || '');
        setResume({
          content: res.content ?? '',
          filename: res.filename ?? '',
          updated_at: res.updated_at ?? '',
        });
      } catch (err) {
        if (!cancelled) {
          setConfigStatus({
            type: 'err',
            text: err?.message || 'Failed to load settings.',
          });
        }
      } finally {
        if (!cancelled) {
          setConfigLoading(false);
          setResumeLoading(false);
        }
      }
    }

    loadSettings();
    return () => {
      cancelled = true;
    };
  }, []);

  const handleSaveConfig = async (e) => {
    e.preventDefault();
    setConfigSaving(true);
    setConfigStatus(null);

    const parsedLookback = Math.max(1, parseInt(config.lookback_hours, 10) || 48);
    const clampedThreshold = Math.min(
      95,
      Math.max(50, Number(config.confidence_threshold) || 80)
    );
    const clampedNotifyThreshold =
      config.notification_threshold === null ||
      config.notification_threshold === undefined
        ? null
        : Math.min(100, Math.max(clampedThreshold, Number(config.notification_threshold) || clampedThreshold));

    const validClearance = CLEARANCE_OPTIONS.includes(config.clearance_status)
      ? config.clearance_status
      : 'None';

    const trimmedWebhook = String(config.webhook_url || '').trim();
    const clampedFollowupDays = Math.min(
      90,
      Math.max(1, parseInt(config.followup_days, 10) || DEFAULT_FOLLOWUP_DAYS)
    );
    const nextEnabledSources = mergeEnabledSources(config.enabled_sources);

    try {
      const updated = await api.updateConfig({
        target_roles: config.target_roles,
        experience_range: config.experience_range.trim(),
        blocked_titles: config.blocked_titles,
        blocked_cohorts: config.blocked_cohorts,
        company_watchlists: config.company_watchlists,
        confidence_threshold: clampedThreshold,
        notification_threshold: clampedNotifyThreshold,
        webhook_url: trimmedWebhook || null,
        enabled_sources: nextEnabledSources,
        followup_days: clampedFollowupDays,
        lookback_hours: parsedLookback,
        global_scoring_notes: config.global_scoring_notes,
        clearance_status: validClearance,
      });
      setConfig({
        target_roles: updated.target_roles || [],
        experience_range: updated.experience_range || '',
        blocked_titles: updated.blocked_titles || [],
        blocked_cohorts: updated.blocked_cohorts || [],
        company_watchlists: Array.isArray(updated.company_watchlists)
          ? updated.company_watchlists
          : [],
        confidence_threshold: updated.confidence_threshold,
        notification_threshold:
          typeof updated.notification_threshold === 'number'
            ? updated.notification_threshold
            : null,
        webhook_url: typeof updated.webhook_url === 'string' ? updated.webhook_url : '',
        enabled_sources: mergeEnabledSources(updated.enabled_sources),
        followup_days:
          typeof updated.followup_days === 'number'
            ? updated.followup_days
            : DEFAULT_FOLLOWUP_DAYS,
        lookback_hours: updated.lookback_hours,
        global_scoring_notes: updated.global_scoring_notes || '',
        clearance_status: CLEARANCE_OPTIONS.includes(updated.clearance_status)
          ? updated.clearance_status
          : 'None',
      });
      setConfigUpdatedAt(updated.updated_at || '');
      setConfigStatus({ type: 'ok', text: 'Scoring & filter config saved.' });
      onConfigOrResumeUpdated?.({ config: updated });
    } catch (err) {
      setConfigStatus({
        type: 'err',
        text: err?.message || 'Failed to save configuration.',
      });
    } finally {
      setConfigSaving(false);
    }
  };

  const handleSaveResume = async () => {
    setResumeSaving(true);
    setResumeStatus(null);
    try {
      const nextFilename =
        !resume.filename || resume.filename === 'resume_template.md'
          ? 'resume.md'
          : resume.filename;
      const updated = await api.updateResume({
        content: resume.content,
        filename: nextFilename,
      });
      setResume({
        content: updated.content ?? '',
        filename: updated.filename ?? '',
        updated_at: updated.updated_at ?? '',
      });
      setResumeStatus({ type: 'ok', text: 'Resume content saved.' });
      onConfigOrResumeUpdated?.({ resume: updated });
    } catch (err) {
      setResumeStatus({
        type: 'err',
        text: err?.message || 'Failed to save resume.',
      });
    } finally {
      setResumeSaving(false);
    }
  };

  const handleFileUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;

    setResumeUploading(true);
    setResumeStatus(null);
    try {
      const updated = await api.uploadResume(file);
      setResume({
        content: updated.content ?? '',
        filename: updated.filename ?? file.name,
        updated_at: updated.updated_at ?? '',
      });
      setResumeStatus({
        type: 'ok',
        text: `Uploaded & extracted "${updated.filename || file.name}".`,
      });
      onConfigOrResumeUpdated?.({ resume: updated });
    } catch (err) {
      setResumeStatus({
        type: 'err',
        text: err?.message || 'Upload failed. Only .pdf and .md files are supported.',
      });
    } finally {
      setResumeUploading(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
    }
  };

  const lineCount = resume.content ? resume.content.split('\n').length : 0;

  const derivedMaxYoe = useMemo(
    () => parseMaxYoeHint(config.experience_range),
    [config.experience_range]
  );

  const availableQuickBlocked = useMemo(() => {
    const existing = new Set(
      (config.blocked_titles || []).map((t) => String(t).trim().toLowerCase())
    );
    return QUICK_BLOCKED_TITLES.filter(
      (item) => !existing.has(item.toLowerCase())
    );
  }, [config.blocked_titles]);

  const handleQuickAddBlockedTitle = (token) => {
    setConfig((prev) => {
      const exists = prev.blocked_titles.some(
        (t) => t.trim().toLowerCase() === token.toLowerCase()
      );
      if (exists) return prev;
      return { ...prev, blocked_titles: [...prev.blocked_titles, token] };
    });
  };

  const handleToggleEnabledSource = (sourceId) => {
    setConfig((prev) => ({
      ...prev,
      enabled_sources: {
        ...mergeEnabledSources(prev.enabled_sources),
        [sourceId]: !mergeEnabledSources(prev.enabled_sources)[sourceId],
      },
    }));
  };

  const handleTestWebhook = async () => {
    const trimmed = String(config.webhook_url || '').trim();
    setWebhookTesting(true);
    setWebhookStatus(null);
    try {
      const res = await api.testWebhook(trimmed || null);
      const providerLabel = res?.provider ? ` (${res.provider})` : '';
      setWebhookStatus({
        type: 'ok',
        text: `${res?.detail || 'Test webhook delivered.'}${providerLabel}`,
      });
    } catch (err) {
      setWebhookStatus({
        type: 'err',
        text: err?.message || 'Webhook test failed.',
      });
    } finally {
      setWebhookTesting(false);
    }
  };

  const effectiveAlertThreshold =
    config.notification_threshold !== null &&
    config.notification_threshold !== undefined
      ? config.notification_threshold
      : config.confidence_threshold;

  return (
    <div className="mx-auto w-full max-w-7xl px-4 py-6 lg:px-6">
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Left: Scoring & Filter Config */}
        <section className="lg:col-span-6 rounded-2xl border border-zinc-800 bg-zinc-900/50 overflow-hidden">
          <div className="flex items-center justify-between gap-2 border-b border-zinc-800 px-5 py-4">
            <div className="flex items-center gap-2.5">
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 border border-sky-500/30 text-sky-400">
                <SlidersHorizontal className="h-4 w-4" />
              </div>
              <div>
                <h2 className="text-sm font-semibold text-zinc-100">
                  Scoring &amp; Filter Config
                </h2>
                <p className="text-xs text-zinc-500">
                  Stage 1 local filters &amp; Stage 2 AI match threshold
                </p>
              </div>
            </div>
            {configUpdatedAt && (
              <span className="text-[11px] text-zinc-500 hidden sm:inline">
                Updated {formatFullDateTime(configUpdatedAt)}
              </span>
            )}
          </div>

          {configLoading ? (
            <div className="p-5 space-y-4">
              {[1, 2, 3, 4].map((n) => (
                <div key={n} className="h-12 rounded-lg bg-zinc-800/50 animate-pulse" />
              ))}
            </div>
          ) : (
            <form onSubmit={handleSaveConfig} className="p-5 space-y-5">
              {configStatus && (
                <div
                  className={`flex items-center gap-2 rounded-lg border px-3.5 py-2.5 text-xs font-medium ${
                    configStatus.type === 'ok'
                      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                      : 'border-rose-500/40 bg-rose-500/10 text-rose-300'
                  }`}
                >
                  {configStatus.type === 'ok' && <Check className="h-4 w-4 shrink-0" />}
                  <span>{configStatus.text}</span>
                </div>
              )}

              <TagChipInput
                id="cfg-target-roles"
                label="Target Roles"
                description="Roles searched when scraping job boards (Enter or comma to add)."
                values={config.target_roles}
                onChange={(vals) =>
                  setConfig((prev) => ({ ...prev, target_roles: vals }))
                }
                placeholder="e.g. Financial Analyst, Project Manager, Software Engineer, Registered Nurse"
                splitOnComma
                chipTone="sky"
              />

              <div className="space-y-2">
                <TagChipInput
                  id="cfg-blocked-titles"
                  label="Blocked Titles"
                  description='Word-boundary title skips ($0 local filter). Add specific terms (e.g. Senior, III, IV) or "Level 3+" to skip level 3+ titles.'
                  values={config.blocked_titles}
                  onChange={(vals) =>
                    setConfig((prev) => ({ ...prev, blocked_titles: vals }))
                  }
                  placeholder="e.g. Senior, Director, VP, Intern, Level 3+"
                  splitOnComma
                  chipTone="rose"
                />
                {availableQuickBlocked.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-[11px] text-zinc-500">Quick add:</span>
                    {availableQuickBlocked.map((token) => (
                      <button
                        key={token}
                        type="button"
                        onClick={() => handleQuickAddBlockedTitle(token)}
                        title={
                          token === 'Level 3+'
                            ? 'Skips titles with III, IV, V, Level 3+, E3+, IC3+, or L4+ markers'
                            : `Add "${token}" to Blocked Titles`
                        }
                        className="inline-flex items-center gap-0.5 rounded-md border border-zinc-800 bg-zinc-950/80 px-2 py-0.5 text-[11px] text-zinc-400 hover:border-rose-500/40 hover:bg-rose-500/10 hover:text-rose-200 transition-colors cursor-pointer"
                      >
                        <Plus className="h-2.5 w-2.5" />
                        <span>{token}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <TagChipInput
                id="cfg-blocked-cohorts"
                label="Blocked Cohorts (Optional)"
                description="Optional phrases skipped in titles or descriptions (useful for excluding campus/new-grad cohorts)."
                values={config.blocked_cohorts}
                onChange={(vals) =>
                  setConfig((prev) => ({ ...prev, blocked_cohorts: vals }))
                }
                placeholder="e.g. 2027 New Grad, currently enrolled"
                splitOnComma
                chipTone="amber"
              />

              <TagChipInput
                id="cfg-company-watchlists"
                label="Company Watchlists (Optional)"
                description="Enter greenhouse:<slug>, lever:<slug>, ashby:<slug>, smartrecruiters:<slug>, or paste full public board URLs — zero API keys required."
                values={config.company_watchlists}
                onChange={(vals) =>
                  setConfig((prev) => ({ ...prev, company_watchlists: vals }))
                }
                placeholder="e.g. greenhouse:stripe, lever:netflix, ashby:linear, smartrecruiters:visa"
                splitOnComma
                chipTone="sky"
              />

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div className="space-y-1.5">
                  <label
                    htmlFor="cfg-experience"
                    className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
                  >
                    Experience Range
                  </label>
                  <input
                    id="cfg-experience"
                    type="text"
                    value={config.experience_range}
                    onChange={(e) =>
                      setConfig((prev) => ({
                        ...prev,
                        experience_range: e.target.value,
                      }))
                    }
                    placeholder="e.g. 0–3 years, 3–5 years, 5+ years, Mid-level"
                    className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30"
                  />
                  <p className="text-[11px] leading-relaxed text-zinc-500">
                    {derivedMaxYoe !== null
                      ? `Also skips roles requiring ${derivedMaxYoe + 1}+ yrs in Stage 1. Use "5+ years" or "Mid-level" for no hard cap.`
                      : 'Guided by AI scorer only (no hard Stage 1 upper YoE cap).'}
                  </p>
                </div>

                <div className="space-y-1.5">
                  <label
                    htmlFor="cfg-lookback"
                    className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
                  >
                    Default Lookback Hours
                  </label>
                  <input
                    id="cfg-lookback"
                    type="number"
                    min={1}
                    step={1}
                    value={config.lookback_hours}
                    onChange={(e) =>
                      setConfig((prev) => ({
                        ...prev,
                        lookback_hours: e.target.value,
                      }))
                    }
                    className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 tabular-nums focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30"
                  />
                </div>
              </div>

              {/* Security Clearance */}
              <div className="space-y-1.5">
                <label
                  htmlFor="cfg-clearance"
                  className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-wider text-zinc-400"
                >
                  <Shield className="h-3.5 w-3.5 text-zinc-500" />
                  <span>Security Clearance</span>
                </label>
                <select
                  id="cfg-clearance"
                  value={config.clearance_status}
                  onChange={(e) =>
                    setConfig((prev) => ({
                      ...prev,
                      clearance_status: e.target.value,
                    }))
                  }
                  className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 cursor-pointer"
                >
                  {CLEARANCE_OPTIONS.map((opt) => (
                    <option key={opt} value={opt} className="bg-zinc-950 text-zinc-100">
                      {opt}
                    </option>
                  ))}
                </select>
                <p className="text-[11px] leading-relaxed text-zinc-500">
                  Jobs requiring a clearance strictly higher than this are filtered out unless sponsorship is stated.
                </p>
              </div>

              {/* Confidence Threshold Slider + Desktop Alert Threshold */}
              <div className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/70 p-3.5">
                <div className="flex items-center justify-between">
                  <label
                    htmlFor="cfg-threshold"
                    className="text-xs font-medium uppercase tracking-wider text-zinc-400"
                  >
                    Confidence Threshold
                  </label>
                  <span className="rounded-md border border-sky-500/40 bg-sky-500/15 px-2.5 py-0.5 text-sm font-bold text-sky-300 tabular-nums">
                    {config.confidence_threshold}
                  </span>
                </div>
                <input
                  id="cfg-threshold"
                  type="range"
                  min={50}
                  max={95}
                  step={1}
                  value={config.confidence_threshold}
                  onChange={(e) => {
                    const nextThreshold = Number(e.target.value);
                    setConfig((prev) => ({
                      ...prev,
                      confidence_threshold: nextThreshold,
                      notification_threshold:
                        prev.notification_threshold !== null &&
                        prev.notification_threshold < nextThreshold
                          ? nextThreshold
                          : prev.notification_threshold,
                    }));
                  }}
                  className="w-full accent-sky-500 cursor-pointer"
                />
                <div className="flex justify-between text-[11px] text-zinc-500 tabular-nums">
                  <span>50 (Broad)</span>
                  <span>70</span>
                  <span>80 (Default)</span>
                  <span>95 (Strict)</span>
                </div>

                {/* Desktop Alert Threshold (Optional) */}
                <div className="mt-3 border-t border-zinc-800/80 pt-3 space-y-2">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <Bell className="h-3.5 w-3.5 text-zinc-500 shrink-0" />
                      <span className="text-xs font-medium text-zinc-300 truncate">
                        Desktop Alert Threshold (Optional)
                      </span>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      {config.notification_threshold !== null && (
                        <span className="rounded-md border border-sky-500/35 bg-sky-500/15 px-2 py-0.5 text-xs font-semibold text-sky-300 tabular-nums">
                          ≥ {config.notification_threshold}
                        </span>
                      )}
                      <button
                        type="button"
                        role="switch"
                        aria-checked={config.notification_threshold !== null}
                        aria-label="Toggle custom desktop alert threshold"
                        onClick={() =>
                          setConfig((prev) => ({
                            ...prev,
                            notification_threshold:
                              prev.notification_threshold === null
                                ? Math.min(100, Math.max(prev.confidence_threshold, 90))
                                : null,
                          }))
                        }
                        className={`relative inline-flex h-5 w-9 items-center rounded-full border transition-colors cursor-pointer ${
                          config.notification_threshold !== null
                            ? 'border-sky-400/60 bg-sky-500'
                            : 'border-zinc-700 bg-zinc-800'
                        }`}
                      >
                        <span
                          className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-xs transition-transform ${
                            config.notification_threshold !== null
                              ? 'translate-x-4'
                              : 'translate-x-0.5'
                          }`}
                        />
                      </button>
                    </div>
                  </div>

                  {config.notification_threshold === null ? (
                    <p className="text-[11px] leading-relaxed text-zinc-500">
                      Notify on any match added to Inbox (≥ {config.confidence_threshold})
                    </p>
                  ) : (
                    <div className="space-y-1.5">
                      <input
                        id="cfg-notify-threshold"
                        type="range"
                        min={config.confidence_threshold}
                        max={100}
                        step={1}
                        value={config.notification_threshold}
                        onChange={(e) =>
                          setConfig((prev) => ({
                            ...prev,
                            notification_threshold: Number(e.target.value),
                          }))
                        }
                        className="w-full accent-sky-500 cursor-pointer"
                      />
                      <div className="flex justify-between text-[11px] text-zinc-500 tabular-nums">
                        <span>{config.confidence_threshold} (Inbox min)</span>
                        <span>100</span>
                      </div>
                    </div>
                  )}
                </div>
              </div>

              {/* Board Sources Toggle Grid */}
              <div className="space-y-2.5 rounded-xl border border-zinc-800 bg-zinc-950/70 p-3.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <Layers className="h-3.5 w-3.5 text-zinc-500" />
                    <span className="text-xs font-medium uppercase tracking-wider text-zinc-400">
                      Board Sources
                    </span>
                  </div>
                  <span className="text-[11px] text-zinc-500 tabular-nums">
                    {
                      SCRAPE_SOURCES.filter(
                        (s) => mergeEnabledSources(config.enabled_sources)[s.id]
                      ).length
                    }
                    /{SCRAPE_SOURCES.length} enabled
                  </span>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  {SCRAPE_SOURCES.map((source) => {
                    const enabled = Boolean(
                      mergeEnabledSources(config.enabled_sources)[source.id]
                    );
                    return (
                      <div
                        key={source.id}
                        className={`flex items-start justify-between gap-2.5 rounded-lg border px-3 py-2 transition-colors ${
                          enabled
                            ? 'border-zinc-700/80 bg-zinc-900/80'
                            : 'border-zinc-800/70 bg-zinc-950/60 opacity-70'
                        }`}
                      >
                        <div className="min-w-0 leading-snug">
                          <div className="text-xs font-medium text-zinc-200">
                            {source.label}
                          </div>
                          <div className="text-[11px] text-zinc-500">
                            {source.description}
                          </div>
                        </div>
                        <button
                          type="button"
                          role="switch"
                          aria-checked={enabled}
                          aria-label={`Toggle ${source.label} source`}
                          onClick={() => handleToggleEnabledSource(source.id)}
                          className={`relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors cursor-pointer ${
                            enabled
                              ? 'border-sky-400/60 bg-sky-500'
                              : 'border-zinc-700 bg-zinc-800'
                          }`}
                        >
                          <span
                            className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-xs transition-transform ${
                              enabled ? 'translate-x-4' : 'translate-x-0.5'
                            }`}
                          />
                        </button>
                      </div>
                    );
                  })}
                </div>
                <p className="text-[11px] leading-relaxed text-zinc-500">
                  Defaults used by scheduled/CLI runs and Run Scrape. USAJOBS also requires{' '}
                  <code className="font-mono text-zinc-400">USAJOBS_API_KEY</code> and{' '}
                  <code className="font-mono text-zinc-400">USAJOBS_EMAIL</code> in{' '}
                  <code className="font-mono text-zinc-400">.env</code>.
                </p>
              </div>

              {/* Follow-Up Reminder (Days) */}
              <div className="space-y-1.5">
                <label
                  htmlFor="cfg-followup-days"
                  className="flex items-center gap-1.5 text-xs font-medium uppercase tracking-wider text-zinc-400"
                >
                  <Clock className="h-3.5 w-3.5 text-zinc-500" />
                  <span>Follow-Up Reminder (Days)</span>
                </label>
                <div className="flex items-center gap-3">
                  <input
                    id="cfg-followup-days"
                    type="number"
                    min={1}
                    max={90}
                    step={1}
                    value={config.followup_days}
                    onChange={(e) =>
                      setConfig((prev) => ({
                        ...prev,
                        followup_days: e.target.value,
                      }))
                    }
                    className="w-24 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 tabular-nums focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30"
                  />
                  <p className="text-[11px] leading-relaxed text-zinc-500">
                    Highlights <span className="text-zinc-300">Applied</span> and{' '}
                    <span className="text-zinc-300">Waiting</span> cards after this many inactive days (1–90).
                  </p>
                </div>
              </div>

              {/* Webhook Alerts (Optional) */}
              <div className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/70 p-3.5">
                <div className="flex items-center gap-1.5">
                  <Bell className="h-3.5 w-3.5 text-zinc-500" />
                  <label
                    htmlFor="cfg-webhook-url"
                    className="text-xs font-medium uppercase tracking-wider text-zinc-400"
                  >
                    Webhook Alerts (Optional)
                  </label>
                </div>
                <div className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
                  <input
                    id="cfg-webhook-url"
                    type="url"
                    value={config.webhook_url}
                    onChange={(e) => {
                      setConfig((prev) => ({
                        ...prev,
                        webhook_url: e.target.value,
                      }));
                      if (webhookStatus) setWebhookStatus(null);
                    }}
                    placeholder="https://discord.com/api/webhooks/… or Slack / ntfy URL"
                    className="flex-1 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30"
                  />
                  <button
                    type="button"
                    disabled={webhookTesting}
                    onClick={handleTestWebhook}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-2 text-xs font-medium text-zinc-100 hover:bg-zinc-700 disabled:opacity-50 transition-colors shrink-0 cursor-pointer"
                  >
                    {webhookTesting ? (
                      <>
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        <span>Testing…</span>
                      </>
                    ) : (
                      <>
                        <Send className="h-3.5 w-3.5 text-sky-400" />
                        <span>Test Webhook</span>
                      </>
                    )}
                  </button>
                </div>
                <p className="text-[11px] leading-relaxed text-zinc-500">
                  Sends Discord, Slack, or ntfy alerts when new jobs score ≥{' '}
                  <span className="font-semibold text-zinc-300 tabular-nums">
                    {effectiveAlertThreshold}
                  </span>{' '}
                  (uses {config.notification_threshold !== null ? 'Alert Threshold' : 'Confidence Threshold'}). Leave blank to disable.
                </p>
                {webhookStatus && (
                  <div
                    className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-[11px] font-medium ${
                      webhookStatus.type === 'ok'
                        ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                        : 'border-rose-500/40 bg-rose-500/10 text-rose-300'
                    }`}
                  >
                    {webhookStatus.type === 'ok' ? (
                      <Check className="h-3.5 w-3.5 shrink-0" />
                    ) : (
                      <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                    )}
                    <span className="break-words">{webhookStatus.text}</span>
                  </div>
                )}
              </div>

              {/* Global Scoring Notes */}
              <div className="space-y-1.5">
                <label
                  htmlFor="cfg-global-notes"
                  className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
                >
                  Global Scoring Notes
                </label>
                <textarea
                  id="cfg-global-notes"
                  rows={4}
                  value={config.global_scoring_notes}
                  onChange={(e) =>
                    setConfig((prev) => ({
                      ...prev,
                      global_scoring_notes: e.target.value,
                    }))
                  }
                  placeholder="Optional scoring guidance (e.g., prioritize healthcare analytics, hybrid schedules, or avoid commission-only sales)…"
                  className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 resize-y"
                />
              </div>

              <div className="flex justify-end pt-2 border-t border-zinc-800">
                <button
                  type="submit"
                  disabled={configSaving}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-sky-400 disabled:opacity-50 transition-colors cursor-pointer"
                >
                  <Save className="h-3.5 w-3.5" />
                  <span>{configSaving ? 'Saving…' : 'Save Changes'}</span>
                </button>
              </div>
            </form>
          )}
        </section>

        {/* Right: Resume Editor & Upload */}
        <section className="lg:col-span-6 rounded-2xl border border-zinc-800 bg-zinc-900/50 overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 px-5 py-4">
            <div className="flex items-center gap-2.5">
              <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-emerald-400">
                <FileText className="h-4 w-4" />
              </div>
              <div>
                <h2 className="text-sm font-semibold text-zinc-100">
                  Active Resume
                </h2>
                <p className="text-xs text-zinc-500">
                  Used by the AI scorer to evaluate match score, strengths, and gaps
                </p>
              </div>
            </div>

            <div>
              <input
                ref={fileInputRef}
                type="file"
                accept=".pdf,.md"
                onChange={handleFileUpload}
                className="hidden"
                id="resume-file-upload"
              />
              <button
                type="button"
                disabled={resumeUploading}
                onClick={() => fileInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-1.5 text-xs font-medium text-zinc-100 hover:bg-zinc-700 disabled:opacity-50 transition-colors cursor-pointer"
              >
                <Upload className="h-3.5 w-3.5 text-sky-400" />
                <span>
                  {resumeUploading ? 'Uploading…' : 'Upload .pdf / .md'}
                </span>
              </button>
            </div>
          </div>

          {resumeLoading ? (
            <div className="p-5 space-y-4">
              <div className="h-10 rounded-lg bg-zinc-800/50 animate-pulse" />
              <div className="h-96 rounded-lg bg-zinc-800/50 animate-pulse" />
            </div>
          ) : (
            <div className="p-5 space-y-4">
              {resumeStatus && (
                <div
                  className={`flex items-center gap-2 rounded-lg border px-3.5 py-2.5 text-xs font-medium ${
                    resumeStatus.type === 'ok'
                      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                      : 'border-rose-500/40 bg-rose-500/10 text-rose-300'
                  }`}
                >
                  {resumeStatus.type === 'ok' && <Check className="h-4 w-4 shrink-0" />}
                  <span>{resumeStatus.text}</span>
                </div>
              )}

              {/* Resume Metadata Bar */}
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-zinc-950/80 px-3.5 py-2 text-xs">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="text-zinc-500">File:</span>
                  <span className="font-mono font-medium text-zinc-200 truncate">
                    {resume.filename || 'resume.md'}
                  </span>
                </div>
                <div className="flex items-center gap-3 text-[11px] text-zinc-500">
                  <span>{lineCount} lines</span>
                  <span>·</span>
                  <span>
                    Updated {formatFullDateTime(resume.updated_at)}
                  </span>
                </div>
              </div>

              {/* Monospace Plain Text / Markdown Editor */}
              <div className="space-y-1.5">
                <label
                  htmlFor="resume-editor"
                  className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
                >
                  Resume Content (Plain Text or Markdown)
                </label>
                <textarea
                  id="resume-editor"
                  rows={22}
                  value={resume.content}
                  onChange={(e) =>
                    setResume((prev) => ({ ...prev, content: e.target.value }))
                  }
                  placeholder="Paste your resume text here, or upload a .pdf / .md file above…"
                  spellCheck={false}
                  className="w-full rounded-xl border border-zinc-800 bg-zinc-950 p-3.5 font-mono text-xs leading-relaxed text-zinc-200 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 resize-y"
                />
              </div>

              <div className="flex items-center justify-between pt-2 border-t border-zinc-800">
                <span className="text-[11px] text-zinc-500 tabular-nums">
                  {resume.content.length.toLocaleString()} characters
                </span>
                <button
                  type="button"
                  disabled={resumeSaving}
                  onClick={handleSaveResume}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-50 transition-colors cursor-pointer"
                >
                  <Save className="h-3.5 w-3.5" />
                  <span>{resumeSaving ? 'Saving…' : 'Save Resume'}</span>
                </button>
              </div>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
