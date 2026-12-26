import React from 'react';
import { useDraggable } from '@dnd-kit/core';
import {
  Building2,
  Calendar,
  Clock,
  DollarSign,
  EyeOff,
  MapPin,
  ShieldAlert,
} from 'lucide-react';
import {
  formatShortDate,
  formatSourceBoard,
  getDaysElapsed,
  getScoreStyle,
  getWorkModeStyle,
  isJobAging,
} from '../utils/format';

export function JobCardContent({
  job,
  onSelect,
  onIgnore,
  isOverlay = false,
  isDragging = false,
  dragAttributes,
  dragListeners,
  setNodeRef,
}) {
  const aging = isJobAging(job);
  const daysOld = getDaysElapsed(job.last_activity_at);
  const scoreStyle = getScoreStyle(job.confidence_score);
  const postedLabel = formatShortDate(job.posted_at);
  const hasSalary = Boolean(job.extracted_salary && String(job.extracted_salary).trim());

  return (
    <article
      ref={setNodeRef}
      {...dragAttributes}
      {...dragListeners}
      onClick={() => {
        if (onSelect) onSelect(job);
      }}
      data-job-id={job.id}
      data-aging={aging ? 'true' : 'false'}
      className={`group relative rounded-xl border p-3.5 transition-all select-none ${
        isOverlay
          ? 'border-sky-500/60 bg-zinc-900 shadow-2xl shadow-black/60 ring-2 ring-sky-500/30 cursor-grabbing rotate-[1deg]'
          : isDragging
            ? 'border-zinc-700 bg-zinc-900/40 opacity-30'
            : aging
              ? 'border-zinc-800/70 bg-zinc-900/70 opacity-55 hover:opacity-85 hover:border-zinc-700 cursor-grab active:cursor-grabbing'
              : 'border-zinc-800/90 bg-zinc-900/95 hover:border-zinc-700 hover:bg-zinc-900 shadow-sm cursor-grab active:cursor-grabbing'
      }`}
    >
      {/* Top row: Title & Confidence Score */}
      <div className="flex items-start justify-between gap-2.5">
        <h3 className="text-[13px] font-semibold leading-snug text-zinc-100 line-clamp-2 group-hover:text-sky-200 transition-colors">
          {job.title}
        </h3>
        <span
          title={`AI Match Confidence Score: ${job.confidence_score}/100`}
          className={`shrink-0 inline-flex items-center rounded-md border px-1.5 py-0.5 text-[11px] font-bold tabular-nums ${scoreStyle.badge}`}
        >
          {job.confidence_score}
        </span>
      </div>

      {/* Company */}
      <div className="mt-1.5 flex items-center gap-1.5 text-xs text-zinc-400">
        <Building2 className="h-3.5 w-3.5 shrink-0 text-zinc-500" />
        <span className="truncate font-medium text-zinc-300">{job.company}</span>
      </div>

      {/* Badges row: Location, Work Mode, Clearance (ONLY when true), Aging */}
      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
        {job.location_name && (
          <span className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-950/80 px-1.5 py-0.5 text-[11px] text-zinc-300">
            <MapPin className="h-2.5 w-2.5 text-zinc-500" />
            <span className="truncate max-w-[120px]">{job.location_name}</span>
          </span>
        )}

        <span
          className={`inline-flex items-center rounded-md border px-1.5 py-0.5 text-[11px] font-medium ${getWorkModeStyle(
            job.work_mode
          )}`}
        >
          {job.work_mode || 'Unknown'}
        </span>

        {job.clearance_mentioned === true && (
          <span
            title="Security clearance mentioned in job listing"
            className="inline-flex items-center gap-1 rounded-md border border-amber-400/50 bg-amber-500/20 px-1.5 py-0.5 text-[11px] font-semibold text-amber-300 shadow-xs"
          >
            <ShieldAlert className="h-3 w-3 text-amber-300" />
            <span>Clearance</span>
          </span>
        )}

        {aging && (
          <span
            title={`Inactive in Inbox for ${daysOld} days — auto-archives at 14 days`}
            className="inline-flex items-center gap-1 rounded-md border border-zinc-700/80 bg-zinc-800/80 px-1.5 py-0.5 text-[10px] font-medium text-zinc-400"
          >
            <Clock className="h-2.5 w-2.5" />
            <span>Aging · {daysOld}d</span>
          </span>
        )}
      </div>

      {/* Extracted Salary (only when non-null / non-empty) */}
      {hasSalary && (
        <div className="mt-2 inline-flex items-center gap-1 text-[11px] font-medium text-emerald-300/95">
          <DollarSign className="h-3 w-3 text-emerald-400 shrink-0" />
          <span className="truncate">{job.extracted_salary}</span>
        </div>
      )}

      {/* Footer row: Source board, Posted date, Ignore button */}
      <div className="mt-3 flex items-center justify-between gap-2 border-t border-zinc-800/70 pt-2">
        <div className="flex items-center gap-2 min-w-0 text-[11px] text-zinc-500">
          <span className="rounded bg-zinc-800/80 px-1.5 py-0.5 font-medium text-zinc-400 truncate max-w-[100px]">
            {formatSourceBoard(job.source_board)}
          </span>
          {postedLabel && (
            <span
              className="inline-flex items-center gap-1 truncate"
              title={job.posted_at ? `Posted: ${job.posted_at}` : undefined}
            >
              <Calendar className="h-3 w-3 shrink-0" />
              <span>{postedLabel}</span>
            </span>
          )}
        </div>

        {!isOverlay && onIgnore && (
          <button
            type="button"
            onPointerDown={(e) => e.stopPropagation()}
            onClick={(e) => {
              e.stopPropagation();
              onIgnore(job);
            }}
            title="Ignore job (moves to Archive & Ignored and prevents re-scraping)"
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium text-zinc-500 hover:bg-rose-500/15 hover:text-rose-300 transition-colors cursor-pointer shrink-0"
          >
            <EyeOff className="h-3 w-3" />
            <span>Ignore</span>
          </button>
        )}
      </div>
    </article>
  );
}

export default function JobCard({ job, onSelect, onIgnore }) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: String(job.id),
    data: { job },
  });

  return (
    <JobCardContent
      job={job}
      onSelect={onSelect}
      onIgnore={onIgnore}
      isDragging={isDragging}
      dragAttributes={attributes}
      dragListeners={listeners}
      setNodeRef={setNodeRef}
    />
  );
}
