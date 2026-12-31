import React from 'react';
import { useDraggable } from '@dnd-kit/core';
import {
  Bell,
  Building2,
  Calendar,
  Clock,
  DollarSign,
  EyeOff,
  MapPin,
  ShieldAlert,
} from 'lucide-react';
import { DEFAULT_FOLLOWUP_DAYS } from '../constants';
import {
  formatShortDate,
  formatSourceBoard,
  getDaysElapsed,
  getScoreStyle,
  getWorkModeStyle,
  isJobAging,
  needsFollowUp,
} from '../utils/format';

export function JobCardContent({
  job,
  onSelect,
  onIgnore,
  followupDays = DEFAULT_FOLLOWUP_DAYS,
  selectable = false,
  selected = false,
  onToggleSelect,
  isOverlay = false,
  isDragging = false,
  dragAttributes,
  dragListeners,
  setNodeRef,
}) {
  const aging = isJobAging(job);
  const followup = needsFollowUp(job, followupDays);
  const daysOld = getDaysElapsed(job.last_activity_at);
  const scoreStyle = getScoreStyle(job.confidence_score);
  const postedLabel = formatShortDate(job.posted_at);
  const hasSalary = Boolean(job.extracted_salary && String(job.extracted_salary).trim());

  const handleCardClick = () => {
    if (selectable) {
      onToggleSelect?.(job);
      return;
    }
    if (onSelect) onSelect(job);
  };

  return (
    <article
      ref={setNodeRef}
      {...(selectable ? { role: 'checkbox', tabIndex: 0, 'aria-checked': selected } : dragAttributes)}
      {...(selectable ? {} : dragListeners)}
      onClick={handleCardClick}
      onKeyDown={(e) => {
        if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
          e.preventDefault();
          handleCardClick();
        }
      }}
      data-job-id={job.id}
      data-aging={aging ? 'true' : 'false'}
      data-followup={followup ? 'true' : 'false'}
      className={`group relative rounded-xl border p-3.5 transition-all select-none ${
        isOverlay
          ? 'border-sky-500/60 bg-zinc-900 shadow-2xl shadow-black/60 ring-2 ring-sky-500/30 cursor-grabbing rotate-[1deg]'
          : isDragging
            ? 'border-zinc-700 bg-zinc-900/40 opacity-30'
            : selectable && selected
              ? 'border-sky-500/60 bg-sky-500/[0.08] ring-1 ring-sky-500/30 cursor-pointer'
              : selectable
                ? aging
                  ? 'border-zinc-800/70 bg-zinc-900/70 opacity-75 hover:opacity-95 hover:border-zinc-700 cursor-pointer'
                  : 'border-zinc-800/90 bg-zinc-900/95 hover:border-sky-500/40 hover:bg-zinc-900 shadow-sm cursor-pointer'
                : followup
                  ? 'border-amber-500/40 bg-amber-500/[0.04] hover:border-amber-400/60 shadow-sm cursor-grab active:cursor-grabbing'
                  : aging
                    ? 'border-zinc-800/70 bg-zinc-900/70 opacity-55 hover:opacity-85 hover:border-zinc-700 cursor-grab active:cursor-grabbing'
                    : 'border-zinc-800/90 bg-zinc-900/95 hover:border-zinc-700 hover:bg-zinc-900 shadow-sm cursor-grab active:cursor-grabbing'
      }`}
    >
      {/* Top row: Optional Select Checkbox, Title & Confidence Score */}
      <div className="flex items-start justify-between gap-2.5">
        <div className="flex items-start gap-2 min-w-0">
          {selectable && !isOverlay && (
            <input
              type="checkbox"
              checked={selected}
              aria-label={`Select ${job.title}`}
              onPointerDown={(e) => e.stopPropagation()}
              onClick={(e) => {
                e.stopPropagation();
              }}
              onChange={() => onToggleSelect?.(job)}
              className="mt-0.5 h-3.5 w-3.5 shrink-0 rounded border-zinc-600 bg-zinc-950 accent-sky-500 cursor-pointer"
            />
          )}
          <h3 className="text-[13px] font-semibold leading-snug text-zinc-100 line-clamp-2 group-hover:text-sky-200 transition-colors">
            {job.title}
          </h3>
        </div>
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

      {/* Badges row: Location, Work Mode, Clearance (ONLY when true), Follow-Up, Aging */}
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

        {followup && (
          <span
            title={`Waiting ${daysOld}d — follow-up threshold is ${followupDays}d`}
            className="inline-flex items-center gap-1 rounded-md border border-amber-500/45 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300"
          >
            <Bell className="h-2.5 w-2.5" />
            <span>Follow up · {daysOld}d</span>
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

        {!isOverlay && !selectable && onIgnore && (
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

function JobCard({
  job,
  onSelect,
  onIgnore,
  followupDays = DEFAULT_FOLLOWUP_DAYS,
  selectable = false,
  selected = false,
  onToggleSelect,
}) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: String(job.id),
    data: { job },
    disabled: selectable,
  });

  return (
    <JobCardContent
      job={job}
      onSelect={onSelect}
      onIgnore={onIgnore}
      followupDays={followupDays}
      selectable={selectable}
      selected={selected}
      onToggleSelect={onToggleSelect}
      isDragging={isDragging}
      dragAttributes={attributes}
      dragListeners={listeners}
      setNodeRef={setNodeRef}
    />
  );
}

export default React.memo(JobCard);
