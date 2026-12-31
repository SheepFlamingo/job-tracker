import React, { useEffect, useMemo, useState } from 'react';
import {
  Archive,
  Building2,
  Calendar,
  DollarSign,
  EyeOff,
  MapPin,
  RotateCcw,
  Search,
  ShieldAlert,
  X,
} from 'lucide-react';
import { api } from '../api';
import {
  formatShortDate,
  formatSourceBoard,
  getScoreStyle,
  getWorkModeStyle,
} from '../utils/format';

export default function ArchiveView({
  refreshKey,
  onSelectJob,
  onRestoreJob,
  onCountChange,
}) {
  const [jobs, setJobs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('All'); // 'All' | 'Archived' | 'Ignored'
  const [search, setSearch] = useState('');
  const [restoringId, setRestoringId] = useState(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setError('');
      try {
        const [archived, ignored] = await Promise.all([
          api.getJobs({ status: 'Archived' }),
          api.getJobs({ status: 'Ignored' }),
        ]);
        if (cancelled) return;
        const hidden = [...archived, ...ignored].sort((a, b) => {
          if (b.confidence_score !== a.confidence_score) {
            return (b.confidence_score ?? 0) - (a.confidence_score ?? 0);
          }
          return Date.parse(b.created_at || '') - Date.parse(a.created_at || '');
        });
        setJobs(hidden);
        if (onCountChange) onCountChange(hidden.length);
      } catch (err) {
        if (!cancelled) {
          setError(err?.message || 'Failed to load archived & ignored jobs.');
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [refreshKey]);

  const counts = useMemo(() => {
    let archived = 0;
    let ignored = 0;
    for (const j of jobs) {
      if (j.status === 'Archived') archived += 1;
      else if (j.status === 'Ignored') ignored += 1;
    }
    return { all: jobs.length, archived, ignored };
  }, [jobs]);

  const visibleJobs = useMemo(() => {
    const q = search.trim().toLowerCase();
    return jobs.filter((j) => {
      if (filter !== 'All' && j.status !== filter) return false;
      if (q) {
        const hay = `${j.title} ${j.company} ${j.location_name || ''} ${j.source_board || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [jobs, filter, search]);

  const handleRestore = async (e, job) => {
    e.stopPropagation();
    setRestoringId(job.id);
    try {
      await onRestoreJob(job);
      setJobs((prev) => {
        const next = prev.filter((item) => item.id !== job.id);
        if (onCountChange) onCountChange(next.length);
        return next;
      });
    } finally {
      setRestoringId(null);
    }
  };

  return (
    <div className="mx-auto w-full max-w-6xl px-4 py-6 lg:px-6 space-y-5">
      {/* Header & Filter Controls */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-base font-semibold text-zinc-100 flex items-center gap-2">
            <Archive className="h-4 w-4 text-amber-400" />
            <span>Archive &amp; Ignored</span>
          </h2>
          <p className="mt-0.5 text-xs text-zinc-500">
            Jobs auto-archived after 14 days of Inbox inactivity or manually ignored. Restore any listing back to Inbox.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* Quick Filter Pills */}
          <div className="inline-flex items-center rounded-lg border border-zinc-800 bg-zinc-900/80 p-0.5">
            {[
              { id: 'All', label: 'All', count: counts.all },
              { id: 'Archived', label: 'Archived', count: counts.archived },
              { id: 'Ignored', label: 'Ignored', count: counts.ignored },
            ].map((pill) => (
              <button
                key={pill.id}
                type="button"
                onClick={() => setFilter(pill.id)}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer ${
                  filter === pill.id
                    ? 'bg-zinc-800 text-zinc-100 shadow-xs'
                    : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                <span>{pill.label}</span>
                <span className="rounded-full bg-zinc-950/70 px-1.5 text-[10px] tabular-nums text-zinc-400">
                  {pill.count}
                </span>
              </button>
            ))}
          </div>

          {/* Search */}
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-zinc-500" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              aria-label="Search archive"
              placeholder="Search archive…"
              className="w-52 rounded-lg border border-zinc-800 bg-zinc-900 pl-8 pr-7 py-1.5 text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-sky-500/60 focus:outline-none"
            />
            {search && (
              <button
                type="button"
                onClick={() => setSearch('')}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-zinc-500 hover:text-zinc-300 cursor-pointer"
                aria-label="Clear archive search"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Error State */}
      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* List */}
      {loading ? (
        <div className="space-y-2.5">
          {[1, 2, 3].map((n) => (
            <div
              key={n}
              className="h-20 rounded-xl border border-zinc-800/80 bg-zinc-900/40 animate-pulse"
            />
          ))}
        </div>
      ) : visibleJobs.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-zinc-800 bg-zinc-900/25 py-16 text-center px-6">
          <Archive className="h-8 w-8 text-zinc-600 mb-2.5" />
          <p className="text-sm font-medium text-zinc-300">
            No {filter === 'All' ? 'archived or ignored' : filter.toLowerCase()} jobs
          </p>
          <p className="mt-1 text-xs text-zinc-500 max-w-sm">
            Ignored listings and Inbox jobs untouched for 14+ days will appear here for review or restoration.
          </p>
        </div>
      ) : (
        <div className="space-y-2.5">
          {visibleJobs.map((job) => {
            const scoreStyle = getScoreStyle(job.confidence_score);
            const isRestoring = restoringId === job.id;
            const hasSalary = Boolean(job.extracted_salary && String(job.extracted_salary).trim());

            return (
              <div
                key={job.id}
                role="button"
                tabIndex={0}
                onClick={() => onSelectJob(job)}
                onKeyDown={(e) => {
                  if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
                    e.preventDefault();
                    onSelectJob(job);
                  }
                }}
                className="group flex flex-wrap sm:flex-nowrap items-center justify-between gap-4 rounded-xl border border-zinc-800/90 bg-zinc-900/60 px-4 py-3.5 hover:border-zinc-700 hover:bg-zinc-900 transition-all cursor-pointer"
              >
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] font-semibold ${
                        job.status === 'Archived'
                          ? 'border-amber-500/35 bg-amber-500/15 text-amber-300'
                          : 'border-zinc-700 bg-zinc-800 text-zinc-400'
                      }`}
                    >
                      {job.status === 'Archived' ? (
                        <Archive className="h-3 w-3" />
                      ) : (
                        <EyeOff className="h-3 w-3" />
                      )}
                      <span>{job.status}</span>
                    </span>

                    <span
                      className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[11px] font-bold tabular-nums ${scoreStyle.badge}`}
                    >
                      {job.confidence_score}
                    </span>

                    <h3 className="text-sm font-semibold text-zinc-100 group-hover:text-sky-300 transition-colors truncate">
                      {job.title}
                    </h3>
                  </div>

                  <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-400">
                    <span className="inline-flex items-center gap-1 font-medium text-zinc-300">
                      <Building2 className="h-3.5 w-3.5 text-zinc-500" />
                      {job.company}
                    </span>

                    {job.location_name && (
                      <span className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-950/70 px-1.5 py-0.5 text-[11px] text-zinc-300">
                        <MapPin className="h-3 w-3 text-zinc-500" />
                        {job.location_name}
                      </span>
                    )}

                    <span
                      className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] font-medium ${getWorkModeStyle(
                        job.work_mode
                      )}`}
                    >
                      {job.work_mode || 'Unknown'}
                    </span>

                    {job.clearance_mentioned === true && (
                      <span className="inline-flex items-center gap-1 rounded border border-amber-400/50 bg-amber-500/20 px-1.5 py-0.5 text-[11px] font-semibold text-amber-300">
                        <ShieldAlert className="h-3 w-3" />
                        <span>Clearance</span>
                      </span>
                    )}

                    {hasSalary && (
                      <span className="inline-flex items-center gap-0.5 text-[11px] font-medium text-emerald-300">
                        <DollarSign className="h-3 w-3 text-emerald-400" />
                        {job.extracted_salary}
                      </span>
                    )}

                    <span className="rounded bg-zinc-800/80 px-1.5 py-0.5 text-[11px] text-zinc-400">
                      {formatSourceBoard(job.source_board)}
                    </span>

                    {job.last_activity_at && (
                      <span className="inline-flex items-center gap-1 text-[11px] text-zinc-500">
                        <Calendar className="h-3 w-3" />
                        Last touched {formatShortDate(job.last_activity_at)}
                      </span>
                    )}
                  </div>
                </div>

                <div className="shrink-0">
                  <button
                    type="button"
                    disabled={isRestoring}
                    onClick={(e) => handleRestore(e, job)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-300 hover:bg-sky-500/25 disabled:opacity-50 transition-colors cursor-pointer"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    <span>{isRestoring ? 'Restoring…' : 'Restore to Inbox'}</span>
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
