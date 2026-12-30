import React, { useEffect, useMemo, useState } from 'react';
import {
  BarChart3,
  Clock,
  Filter,
  Globe,
  MapPin,
  Send,
  Sparkles,
  Target,
  TrendingUp,
  Trophy,
} from 'lucide-react';
import { api } from '../api';
import { formatSourceBoard, getScoreStyle } from '../utils/format';

const TIME_RANGES = [
  { id: '30', label: '30d' },
  { id: '90', label: '90d' },
  { id: 'all', label: 'All Time' },
];

const FUNNEL_COLORS = {
  Added: {
    bar: 'bg-sky-400',
    text: 'text-sky-300',
    hint: 'Tracked jobs',
  },
  Applied: {
    bar: 'bg-indigo-400',
    text: 'text-indigo-300',
    hint: 'from Added',
  },
  Interview: {
    bar: 'bg-violet-400',
    text: 'text-violet-300',
    hint: 'from Applied',
  },
  Offer: {
    bar: 'bg-emerald-400',
    text: 'text-emerald-300',
    hint: 'from Interview',
  },
};

const BAND_COLORS = {
  '90-100': 'bg-emerald-400',
  '80-89': 'bg-sky-400',
  '70-79': 'bg-amber-400',
  '<70': 'bg-rose-400',
};

const FILTER_REASON_LABELS = {
  blocked_title: 'Blocked Title',
  blocked_cohort: 'Blocked Cohort',
  yoe_mismatch: 'YoE Mismatch',
  location_mismatch: 'Location Mismatch',
  clearance_mismatch: 'Clearance Mismatch',
  below_threshold: 'Below Threshold',
  user_ignored: 'User Ignored',
  stale_posting: 'Stale Posting',
};

function formatFilterReason(reason) {
  if (!reason) return 'Unknown';
  const key = String(reason).trim().toLowerCase();
  if (FILTER_REASON_LABELS[key]) return FILTER_REASON_LABELS[key];
  return key
    .split('_')
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');
}

function formatWeekLabel(weekStart) {
  if (!weekStart || typeof weekStart !== 'string') return '';
  const match = weekStart.match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (match) return `${match[2]}/${match[3]}`;
  return weekStart;
}

function formatDaysPair(avg, median) {
  const hasAvg = avg !== null && avg !== undefined && !Number.isNaN(Number(avg));
  const hasMed = median !== null && median !== undefined && !Number.isNaN(Number(median));
  if (!hasAvg && !hasMed) return '—';
  const avgStr = hasAvg ? `${avg}d avg` : '—';
  const medStr = hasMed ? `${median}d med` : '—';
  return `${avgStr} · ${medStr}`;
}

function WeeklyActivityChart({ weeks = [] }) {
  const width = 720;
  const height = 240;
  const pad = { top: 18, right: 16, bottom: 34, left: 38 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const rawMax = useMemo(() => {
    let m = 0;
    for (const w of weeks) {
      m = Math.max(m, Number(w.added) || 0, Number(w.applied) || 0, Number(w.interviews) || 0);
    }
    return m;
  }, [weeks]);

  const { yMax, ticks } = useMemo(() => {
    if (rawMax <= 4) {
      return { yMax: 4, ticks: [0, 1, 2, 3, 4] };
    }
    const step = Math.ceil(rawMax / 4);
    const maxVal = step * 4;
    return {
      yMax: maxVal,
      ticks: [0, step, step * 2, step * 3, maxVal],
    };
  }, [rawMax]);

  const slotW = weeks.length > 0 ? plotW / weeks.length : plotW;
  const groupW = Math.min(slotW * 0.72, 54);
  const barGap = 2;
  const barW = Math.max(4, (groupW - barGap * 2) / 3);

  const series = [
    { key: 'added', label: 'Added', color: '#38bdf8' },
    { key: 'applied', label: 'Applied', color: '#818cf8' },
    { key: 'interviews', label: 'Interviews', color: '#a78bfa' },
  ];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-3 text-[11px] text-zinc-400">
          {series.map((s) => (
            <span key={s.key} className="inline-flex items-center gap-1.5">
              <span
                className="h-2.5 w-2.5 rounded-xs shrink-0"
                style={{ backgroundColor: s.color }}
              />
              <span>{s.label}</span>
            </span>
          ))}
        </div>
        {rawMax === 0 && (
          <span className="text-[11px] text-zinc-500">No activity recorded in the last 8 weeks</span>
        )}
      </div>

      <div className="w-full overflow-x-auto">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="w-full h-auto min-w-[460px] select-none"
          role="img"
          aria-label="Weekly job search activity chart"
        >
          {/* Horizontal gridlines & Y labels */}
          {ticks.map((tick) => {
            const y = pad.top + plotH - (tick / yMax) * plotH;
            return (
              <g key={tick}>
                <line
                  x1={pad.left}
                  x2={width - pad.right}
                  y1={y}
                  y2={y}
                  stroke={tick === 0 ? '#3f3f46' : '#27272a'}
                  strokeDasharray={tick === 0 ? undefined : '3 3'}
                  strokeWidth={1}
                />
                <text
                  x={pad.left - 8}
                  y={y + 3.5}
                  textAnchor="end"
                  fill="#71717a"
                  fontSize="10"
                  className="tabular-nums"
                >
                  {tick}
                </text>
              </g>
            );
          })}

          {/* Grouped bars per week */}
          {weeks.map((week, idx) => {
            const groupX = pad.left + idx * slotW + (slotW - groupW) / 2;
            const centerX = pad.left + idx * slotW + slotW / 2;
            return (
              <g key={week.week_start || idx}>
                {series.map((s, sIdx) => {
                  const val = Math.max(0, Number(week[s.key]) || 0);
                  const h = yMax > 0 ? (val / yMax) * plotH : 0;
                  const x = groupX + sIdx * (barW + barGap);
                  const y = pad.top + plotH - h;
                  const renderH = val > 0 ? Math.max(h, 2) : 0;
                  const renderY = val > 0 ? Math.min(y, pad.top + plotH - renderH) : pad.top + plotH;

                  return (
                    <rect
                      key={s.key}
                      x={x}
                      y={renderY}
                      width={barW}
                      height={renderH}
                      rx={2}
                      ry={2}
                      fill={s.color}
                      className="transition-opacity hover:opacity-80"
                    >
                      <title>
                        {`Week of ${week.week_start} · ${s.label}: ${val}`}
                      </title>
                    </rect>
                  );
                })}
                <text
                  x={centerX}
                  y={height - 12}
                  textAnchor="middle"
                  fill="#71717a"
                  fontSize="10"
                  className="tabular-nums"
                >
                  {formatWeekLabel(week.week_start)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}

function FilterReasonsPanel({ reasons = [] }) {
  const maxReasonCount = useMemo(
    () => reasons.reduce((max, item) => Math.max(max, Number(item.count) || 0), 0),
    [reasons]
  );
  const totalDropped = useMemo(
    () => reasons.reduce((sum, item) => sum + (Number(item.count) || 0), 0),
    [reasons]
  );

  return (
    <section className="rounded-2xl border border-zinc-800 bg-zinc-900/50 p-5 space-y-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Filter className="h-4 w-4 text-amber-400" />
          <h3 className="text-sm font-semibold text-zinc-100">Filter Drop Reasons</h3>
        </div>
        <span className="rounded-full border border-zinc-800 bg-zinc-950/70 px-2 py-0.5 text-[11px] font-medium text-zinc-400 tabular-nums">
          {totalDropped.toLocaleString()} filtered
        </span>
      </div>

      {reasons.length === 0 ? (
        <p className="py-6 text-center text-xs text-zinc-500">
          No filtered postings recorded for this scope.
        </p>
      ) : (
        <div className="space-y-3">
          {reasons.map((item) => {
            const count = Number(item.count) || 0;
            const widthPct = maxReasonCount > 0 ? Math.max(4, (count / maxReasonCount) * 100) : 0;
            const sharePct = totalDropped > 0 ? Math.round((count / totalDropped) * 1000) / 10 : 0;
            return (
              <div key={item.reason} className="space-y-1.5">
                <div className="flex items-center justify-between gap-2 text-xs">
                  <span className="font-medium text-zinc-200">
                    {formatFilterReason(item.reason)}
                  </span>
                  <div className="flex items-center gap-2 tabular-nums">
                    <span className="text-[11px] text-zinc-500">{sharePct}%</span>
                    <span className="rounded-md border border-amber-500/30 bg-amber-500/10 px-1.5 py-0.5 text-[11px] font-semibold text-amber-300">
                      {count.toLocaleString()}
                    </span>
                  </div>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-zinc-800/80">
                  <div
                    className="h-full rounded-full bg-amber-400/85 transition-all"
                    style={{ width: `${widthPct}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

export default function AnalyticsView({ locations = [], refreshKey = 0 }) {
  const [locationFilter, setLocationFilter] = useState('all');
  const [daysFilter, setDaysFilter] = useState('all');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  // Reset location filter cleanly if the selected location was deleted
  useEffect(() => {
    if (
      locationFilter !== 'all' &&
      locations.length > 0 &&
      !locations.some((loc) => String(loc.id) === locationFilter)
    ) {
      setLocationFilter('all');
    }
  }, [locations, locationFilter]);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setError('');
      try {
        const res = await api.getAnalytics({
          location_id:
            locationFilter === 'all' ? undefined : Number(locationFilter),
          days: daysFilter === 'all' ? undefined : Number(daysFilter),
        });
        if (!cancelled) {
          setData(res);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err?.message || 'Failed to load analytics.');
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [locationFilter, daysFilter, refreshKey]);

  const summary = data?.summary || {};
  const funnel = data?.funnel || [];
  const rt = data?.response_timelines || {};
  const bySourceBoard = data?.by_source_board || [];
  const byScoreBand = data?.by_score_band || [];
  const filterReasons = data?.filter_reasons || [];
  const weeklyActivity = data?.weekly_activity || [];

  const totalJobs = Number(summary.total_jobs) || 0;
  const totalScraped = Number(summary.total_scraped) || 0;
  const maxFunnelCount = useMemo(
    () => funnel.reduce((max, item) => Math.max(max, Number(item.count) || 0), 0),
    [funnel]
  );

  const medianRespDisplay =
    rt.applied_to_response_median_days !== null &&
    rt.applied_to_response_median_days !== undefined
      ? `${rt.applied_to_response_median_days}d`
      : '—';
  const respSample = Number(rt.response_sample_size) || 0;

  return (
    <div className="mx-auto w-full max-w-7xl px-4 py-6 lg:px-6 space-y-5">
      {/* Header & Controls */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-base font-semibold text-zinc-100 flex items-center gap-2">
            <BarChart3 className="h-4 w-4 text-sky-400" />
            <span>Analytics</span>
          </h2>
          <p className="mt-0.5 text-xs text-zinc-500">
            Conversion funnel, weekly activity, board performance, and AI score calibration
            {!loading && !error && data && (
              <span className="text-zinc-400 tabular-nums">
                {' · '}
                {totalScraped.toLocaleString()} scraped · {totalJobs.toLocaleString()} tracked
              </span>
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* Time-Range Pills */}
          <div className="inline-flex items-center rounded-lg border border-zinc-800 bg-zinc-900/80 p-0.5">
            {TIME_RANGES.map((range) => (
              <button
                key={range.id}
                type="button"
                onClick={() => setDaysFilter(range.id)}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                  daysFilter === range.id
                    ? 'bg-zinc-800 text-zinc-100 shadow-xs'
                    : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                {range.label}
              </button>
            ))}
          </div>

          {/* Location Select */}
          <div className="relative inline-flex items-center">
            <MapPin className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-zinc-500" />
            <select
              aria-label="Filter analytics by location"
              value={locationFilter}
              onChange={(e) => setLocationFilter(e.target.value)}
              className="rounded-lg border border-zinc-800 bg-zinc-900 pl-7 pr-7 py-1.5 text-xs font-medium text-zinc-200 hover:border-zinc-700 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 cursor-pointer"
            >
              <option value="all" className="bg-zinc-950 text-zinc-100">
                All Locations
              </option>
              {locations.map((loc) => (
                <option key={loc.id} value={String(loc.id)} className="bg-zinc-950 text-zinc-100">
                  {loc.name}
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {/* Error State */}
      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Loading Skeletons */}
      {loading ? (
        <div className="space-y-5">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {[1, 2, 3, 4].map((n) => (
              <div
                key={n}
                className="h-28 rounded-2xl border border-zinc-800/80 bg-zinc-900/40 animate-pulse"
              />
            ))}
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            <div className="lg:col-span-5 h-72 rounded-2xl border border-zinc-800/80 bg-zinc-900/40 animate-pulse" />
            <div className="lg:col-span-7 h-72 rounded-2xl border border-zinc-800/80 bg-zinc-900/40 animate-pulse" />
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            <div className="lg:col-span-6 h-60 rounded-2xl border border-zinc-800/80 bg-zinc-900/40 animate-pulse" />
            <div className="lg:col-span-6 h-60 rounded-2xl border border-zinc-800/80 bg-zinc-900/40 animate-pulse" />
          </div>
        </div>
      ) : !error && totalJobs === 0 ? (
        /* Graceful Empty State */
        <div className="space-y-5">
          <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-zinc-800 bg-zinc-900/25 py-14 text-center px-6">
            <BarChart3 className="h-8 w-8 text-zinc-600 mb-2.5" />
            <p className="text-sm font-medium text-zinc-200">
              No tracked jobs for this scope yet
            </p>
            <p className="mt-1 text-xs text-zinc-500 max-w-md">
              Run a scrape or widen the time range and location filter to populate conversion rates, response timelines, and board metrics.
            </p>
            {totalScraped > 0 && (
              <span className="mt-4 inline-flex items-center gap-1.5 rounded-full border border-sky-500/35 bg-sky-500/10 px-3 py-1 text-xs font-medium text-sky-300 tabular-nums">
                {totalScraped.toLocaleString()} listings scraped in this window
              </span>
            )}
          </div>

          {filterReasons.length > 0 && (
            <FilterReasonsPanel reasons={filterReasons} />
          )}
        </div>
      ) : !error && data ? (
        <>
          {/* 4 KPI Stat Cards */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="rounded-2xl border border-zinc-800 bg-zinc-900/55 p-4 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">
                  Applied
                </span>
                <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-indigo-500/30 bg-indigo-500/15 text-indigo-300">
                  <Send className="h-3.5 w-3.5" />
                </div>
              </div>
              <div className="flex items-baseline gap-2.5 tabular-nums">
                <span className="text-2xl font-bold text-zinc-100">
                  {summary.applied_count ?? 0}
                </span>
                <span className="rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2 py-0.5 text-[11px] font-semibold text-indigo-300">
                  {summary.apply_rate_pct ?? 0}%
                </span>
              </div>
              <p className="text-[11px] text-zinc-500 tabular-nums">
                of {totalJobs} tracked job{totalJobs === 1 ? '' : 's'}
              </p>
            </div>

            <div className="rounded-2xl border border-zinc-800 bg-zinc-900/55 p-4 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">
                  Interviews
                </span>
                <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-violet-500/30 bg-violet-500/15 text-violet-300">
                  <Sparkles className="h-3.5 w-3.5" />
                </div>
              </div>
              <div className="flex items-baseline gap-2.5 tabular-nums">
                <span className="text-2xl font-bold text-zinc-100">
                  {summary.interview_count ?? 0}
                </span>
                <span className="rounded-full border border-violet-500/30 bg-violet-500/10 px-2 py-0.5 text-[11px] font-semibold text-violet-300">
                  {summary.interview_rate_pct ?? 0}%
                </span>
              </div>
              <p className="text-[11px] text-zinc-500 tabular-nums">
                interview rate from applied
              </p>
            </div>

            <div className="rounded-2xl border border-zinc-800 bg-zinc-900/55 p-4 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">
                  Median Response
                </span>
                <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-amber-500/30 bg-amber-500/15 text-amber-300">
                  <Clock className="h-3.5 w-3.5" />
                </div>
              </div>
              <div className="flex items-baseline gap-2.5 tabular-nums">
                <span className="text-2xl font-bold text-zinc-100">
                  {medianRespDisplay}
                </span>
              </div>
              <p className="text-[11px] text-zinc-500 tabular-nums">
                {respSample > 0
                  ? `${respSample} response sample${respSample === 1 ? '' : 's'}`
                  : 'No responses tracked yet'}
              </p>
            </div>

            <div className="rounded-2xl border border-zinc-800 bg-zinc-900/55 p-4 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">
                  Offers
                </span>
                <div className="flex h-7 w-7 items-center justify-center rounded-lg border border-emerald-500/30 bg-emerald-500/15 text-emerald-300">
                  <Trophy className="h-3.5 w-3.5" />
                </div>
              </div>
              <div className="flex items-baseline gap-2.5 tabular-nums">
                <span className="text-2xl font-bold text-zinc-100">
                  {summary.offer_count ?? 0}
                </span>
                <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-semibold text-emerald-300">
                  {summary.offer_rate_pct ?? 0}%
                </span>
              </div>
              <p className="text-[11px] text-zinc-500 tabular-nums">
                offer rate from applied
              </p>
            </div>
          </div>

          {/* Row 2: Conversion Funnel + Weekly Activity Chart */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch">
            {/* Conversion Funnel Panel */}
            <section className="lg:col-span-5 rounded-2xl border border-zinc-800 bg-zinc-900/50 p-5 flex flex-col justify-between gap-5">
              <div className="space-y-4">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <TrendingUp className="h-4 w-4 text-sky-400" />
                    <h3 className="text-sm font-semibold text-zinc-100">
                      Conversion Funnel
                    </h3>
                  </div>
                  <span className="text-[11px] text-zinc-500">Step conversion</span>
                </div>

                <div className="space-y-3.5">
                  {funnel.map((step) => {
                    const count = Number(step.count) || 0;
                    const widthPct =
                      maxFunnelCount > 0 && count > 0
                        ? Math.max(4, (count / maxFunnelCount) * 100)
                        : 0;
                    const style = FUNNEL_COLORS[step.stage] || {
                      bar: 'bg-sky-400',
                      text: 'text-sky-300',
                      hint: '',
                    };
                    return (
                      <div key={step.stage} className="space-y-1.5">
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <span className="font-medium text-zinc-200">
                            {step.stage}
                          </span>
                          <div className="flex items-center gap-2 tabular-nums">
                            <span className="font-semibold text-zinc-100">
                              {count.toLocaleString()}
                            </span>
                            <span
                              className={`text-[11px] font-medium ${style.text}`}
                              title={style.hint}
                            >
                              {step.conversion_pct ?? 0}%
                            </span>
                          </div>
                        </div>
                        <div className="h-2.5 w-full overflow-hidden rounded-full bg-zinc-800/80">
                          <div
                            className={`h-full rounded-full transition-all ${style.bar}`}
                            style={{ width: `${widthPct}%` }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Response Timeline Pills */}
              <div className="border-t border-zinc-800/80 pt-4 space-y-2">
                <div className="text-[11px] font-medium uppercase tracking-wider text-zinc-500">
                  Response Timelines
                </div>
                <div className="flex flex-wrap gap-2">
                  <div className="rounded-lg border border-zinc-800 bg-zinc-950/75 px-2.5 py-1.5 text-[11px]">
                    <span className="text-zinc-400">Inbox → Applied: </span>
                    <span className="font-medium text-zinc-200 tabular-nums">
                      {formatDaysPair(
                        rt.inbox_to_applied_avg_days,
                        rt.inbox_to_applied_median_days
                      )}
                    </span>
                  </div>
                  <div className="rounded-lg border border-zinc-800 bg-zinc-950/75 px-2.5 py-1.5 text-[11px]">
                    <span className="text-zinc-400">Applied → Response: </span>
                    <span className="font-medium text-amber-300 tabular-nums">
                      {formatDaysPair(
                        rt.applied_to_response_avg_days,
                        rt.applied_to_response_median_days
                      )}
                    </span>
                  </div>
                  <div className="rounded-lg border border-zinc-800 bg-zinc-950/75 px-2.5 py-1.5 text-[11px]">
                    <span className="text-zinc-400">Applied → Interview: </span>
                    <span className="font-medium text-violet-300 tabular-nums">
                      {formatDaysPair(
                        rt.applied_to_interview_avg_days,
                        rt.applied_to_interview_median_days
                      )}
                    </span>
                  </div>
                </div>
              </div>
            </section>

            {/* Weekly Activity Inline SVG Bar Chart */}
            <section className="lg:col-span-7 rounded-2xl border border-zinc-800 bg-zinc-900/50 p-5 space-y-4">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <BarChart3 className="h-4 w-4 text-indigo-400" />
                  <h3 className="text-sm font-semibold text-zinc-100">
                    Weekly Activity
                  </h3>
                </div>
                <span className="text-[11px] text-zinc-500">Last 8 UTC weeks</span>
              </div>

              <WeeklyActivityChart weeks={weeklyActivity} />
            </section>
          </div>

          {/* Row 3: Source Board Performance + Confidence Band Calibration */}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
            {/* Source Board Performance Table */}
            <section className="lg:col-span-7 rounded-2xl border border-zinc-800 bg-zinc-900/50 overflow-hidden">
              <div className="flex items-center justify-between gap-2 border-b border-zinc-800 px-5 py-4">
                <div className="flex items-center gap-2">
                  <Globe className="h-4 w-4 text-sky-400" />
                  <h3 className="text-sm font-semibold text-zinc-100">
                    Source Board Performance
                  </h3>
                </div>
                <span className="text-[11px] text-zinc-500 tabular-nums">
                  {bySourceBoard.length} board{bySourceBoard.length === 1 ? '' : 's'}
                </span>
              </div>

              {bySourceBoard.length === 0 ? (
                <p className="px-5 py-8 text-center text-xs text-zinc-500">
                  No board performance data available.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-zinc-800/80 bg-zinc-950/40 text-[11px] uppercase tracking-wider text-zinc-500">
                        <th className="px-5 py-2.5 font-medium">Board</th>
                        <th className="px-3 py-2.5 font-medium text-right">Total</th>
                        <th className="px-3 py-2.5 font-medium text-right">Applied</th>
                        <th className="px-3 py-2.5 font-medium text-right">Interviews</th>
                        <th className="px-3 py-2.5 font-medium text-right">Offers</th>
                        <th className="px-5 py-2.5 font-medium text-right">Avg Score</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-zinc-800/60 tabular-nums">
                      {bySourceBoard.map((row) => {
                        const avgScore = Number(row.avg_score) || 0;
                        const scoreStyle = getScoreStyle(avgScore);
                        return (
                          <tr
                            key={row.source_board}
                            className="hover:bg-zinc-800/30 transition-colors"
                          >
                            <td className="px-5 py-3">
                              <span className="inline-flex items-center rounded-md border border-zinc-700/80 bg-zinc-800/70 px-2 py-0.5 text-[11px] font-medium text-zinc-200">
                                {formatSourceBoard(row.source_board)}
                              </span>
                            </td>
                            <td className="px-3 py-3 text-right font-medium text-zinc-200">
                              {row.total ?? 0}
                            </td>
                            <td className="px-3 py-3 text-right text-indigo-300">
                              {row.applied ?? 0}
                            </td>
                            <td className="px-3 py-3 text-right text-violet-300">
                              {row.interviews ?? 0}
                            </td>
                            <td className="px-3 py-3 text-right text-emerald-300">
                              {row.offers ?? 0}
                            </td>
                            <td className="px-5 py-3 text-right">
                              <span
                                className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[11px] font-semibold ${scoreStyle.badge}`}
                              >
                                {avgScore.toFixed(1)}
                              </span>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* Confidence Band Calibration Panel */}
            <section className="lg:col-span-5 rounded-2xl border border-zinc-800 bg-zinc-900/50 p-5 space-y-4">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Target className="h-4 w-4 text-emerald-400" />
                  <h3 className="text-sm font-semibold text-zinc-100">
                    Confidence Band Calibration
                  </h3>
                </div>
                <span className="text-[11px] text-zinc-500">Interview rate</span>
              </div>

              <div className="space-y-3.5">
                {byScoreBand.map((band) => {
                  const rate = Math.max(0, Math.min(100, Number(band.interview_rate_pct) || 0));
                  const barColor = BAND_COLORS[band.band] || 'bg-sky-400';
                  return (
                    <div key={band.band} className="space-y-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <div className="flex items-center gap-2">
                          <span className="rounded border border-zinc-700/80 bg-zinc-950/70 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-zinc-200 tabular-nums">
                            {band.band}
                          </span>
                          <span className="text-[11px] text-zinc-500 tabular-nums">
                            {band.total ?? 0} total · {band.applied ?? 0} applied · {band.interviews ?? 0} int.
                          </span>
                        </div>
                        <span className="text-[11px] font-semibold text-zinc-200 tabular-nums">
                          {rate}%
                        </span>
                      </div>
                      <div className="h-2 w-full overflow-hidden rounded-full bg-zinc-800/80">
                        <div
                          className={`h-full rounded-full transition-all ${barColor}`}
                          style={{ width: `${rate > 0 ? Math.max(3, rate) : 0}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          </div>

          {/* Row 4: Filter Drop Reasons Panel */}
          <FilterReasonsPanel reasons={filterReasons} />
        </>
      ) : null}
    </div>
  );
}
