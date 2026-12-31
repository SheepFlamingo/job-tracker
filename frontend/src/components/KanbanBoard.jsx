import React, { useEffect, useMemo, useState } from 'react';
import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  closestCorners,
  pointerWithin,
  useDroppable,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import {
  Archive,
  ArrowUpDown,
  Bell,
  CheckSquare,
  Clock,
  DollarSign,
  EyeOff,
  Globe,
  Search,
  ShieldAlert,
  X,
} from 'lucide-react';
import {
  ACTIVE_STATUSES,
  DEFAULT_FOLLOWUP_DAYS,
  KANBAN_COLUMNS,
} from '../constants';
import {
  formatSourceBoard,
  isJobAging,
  needsFollowUp,
  sortColumnJobs,
} from '../utils/format';
import JobCard, { JobCardContent } from './JobCard';

function KanbanColumn({
  column,
  jobs,
  sortBy = 'score',
  followupDays = DEFAULT_FOLLOWUP_DAYS,
  onSelectJob,
  onIgnoreJob,
  selectable = false,
  selectedIds = null,
  onToggleSelect,
  onToggleSelectMode,
  showSelectToggle = false,
}) {
  const { isOver, setNodeRef } = useDroppable({
    id: column.id,
  });

  const { sortedJobs, firstAgingIndex, agingCount, followupCount } = useMemo(() => {
    const sorted = sortColumnJobs(column.id, jobs, sortBy);
    let firstAging = -1;
    let aging = 0;
    let followup = 0;
    if (column.id === 'Inbox') {
      for (let i = 0; i < sorted.length; i += 1) {
        if (isJobAging(sorted[i])) {
          if (firstAging === -1) firstAging = i;
          aging += 1;
        }
      }
    } else if (column.id === 'Applied' || column.id === 'Waiting') {
      for (let i = 0; i < sorted.length; i += 1) {
        if (needsFollowUp(sorted[i], followupDays)) followup += 1;
      }
    }
    return {
      sortedJobs: sorted,
      firstAgingIndex: firstAging,
      agingCount: aging,
      followupCount: followup,
    };
  }, [column.id, jobs, sortBy, followupDays]);

  return (
    <section
      ref={setNodeRef}
      data-column-id={column.id}
      className={`flex flex-col rounded-2xl border transition-all min-w-[290px] w-[305px] xl:flex-1 xl:min-w-[250px] xl:w-auto max-h-[calc(100vh-195px)] ${
        isOver
          ? `ring-2 ${column.ringClass}`
          : 'border-zinc-800/80 bg-zinc-900/40'
      }`}
    >
      {/* Column Header */}
      <div className="flex items-center justify-between gap-2 border-b border-zinc-800/80 px-3 py-3 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <span className={`h-2 w-2 rounded-full shrink-0 ${column.dotClass}`} />
          <h2
            title={column.label}
            className="text-xs font-semibold tracking-wide text-zinc-200 truncate"
          >
            {column.label}
          </h2>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {showSelectToggle && (
            <button
              type="button"
              onClick={onToggleSelectMode}
              className={`rounded-md border px-2 py-0.5 text-[10px] font-semibold transition-colors cursor-pointer ${
                selectable
                  ? 'border-sky-500/50 bg-sky-500/20 text-sky-200 hover:bg-sky-500/30'
                  : 'border-zinc-700/80 bg-zinc-800/70 text-zinc-300 hover:border-zinc-600 hover:text-zinc-100'
              }`}
            >
              {selectable ? 'Done' : 'Select'}
            </button>
          )}
          {followupCount > 0 && (
            <span
              title={`${followupCount} job(s) waiting ≥ ${followupDays}d — follow up`}
              className="inline-flex items-center gap-0.5 rounded-full border border-amber-500/45 bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold text-amber-300 tabular-nums"
            >
              <Bell className="h-2.5 w-2.5" />
              {followupCount}
            </span>
          )}
          {agingCount > 0 && (
            <span
              title={`${agingCount} aging job(s) (7–13 days inactive)`}
              className="inline-flex items-center gap-0.5 rounded-full border border-zinc-700/80 bg-zinc-800/80 px-1.5 py-0.5 text-[10px] text-zinc-400 tabular-nums"
            >
              <Clock className="h-2.5 w-2.5" />
              {agingCount}
            </span>
          )}
          <span
            className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold tabular-nums ${column.badgeClass}`}
          >
            {sortedJobs.length}
          </span>
        </div>
      </div>

      {/* Cards Container */}
      <div className="flex-1 overflow-y-auto p-2.5 space-y-2.5 min-h-[160px]">
        {sortedJobs.length === 0 ? (
          <div
            className={`flex h-28 flex-col items-center justify-center rounded-xl border border-dashed text-center px-4 transition-colors ${
              isOver
                ? 'border-sky-500/60 bg-sky-500/10 text-sky-300'
                : 'border-zinc-800/80 text-zinc-400'
            }`}
          >
            <p className="text-xs font-medium">
              {isOver ? `Drop to move to ${column.label}` : 'No jobs here'}
            </p>
            {!isOver && column.id === 'Inbox' && (
              <p className="mt-1 text-[11px] text-zinc-400">
                Click Run Scrape above to fetch matches
              </p>
            )}
          </div>
        ) : (
          sortedJobs.map((job, idx) => (
            <React.Fragment key={job.id}>
              {column.id === 'Inbox' &&
                firstAgingIndex !== -1 &&
                idx === firstAgingIndex && (
                  <div className="flex items-center gap-2 pt-2 pb-0.5 px-1">
                    <div className="h-px flex-1 bg-zinc-800" />
                    <span className="inline-flex items-center gap-1 text-[10px] font-medium uppercase tracking-wider text-zinc-500">
                      <Clock className="h-2.5 w-2.5" />
                      Aging (7–13d)
                    </span>
                    <div className="h-px flex-1 bg-zinc-800" />
                  </div>
                )}
              <JobCard
                job={job}
                followupDays={followupDays}
                onSelect={onSelectJob}
                onIgnore={onIgnoreJob}
                selectable={selectable}
                selected={Boolean(selectedIds?.has(job.id))}
                onToggleSelect={onToggleSelect}
              />
            </React.Fragment>
          ))
        )}
      </div>
    </section>
  );
}

function columnCollisionDetection(args) {
  const pointerCollisions = pointerWithin(args);
  if (pointerCollisions.length > 0) {
    return pointerCollisions;
  }
  return closestCorners(args);
}

function KanbanBoard({
  jobs = [],
  loading,
  followupDays = DEFAULT_FOLLOWUP_DAYS,
  onMoveJob,
  onSelectJob,
  onIgnoreJob,
  onBulkUpdateJobs,
}) {
  const [activeJob, setActiveJob] = useState(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [workModeFilter, setWorkModeFilter] = useState('All');
  const [clearanceOnly, setClearanceOnly] = useState(false);
  const [hasSalaryOnly, setHasSalaryOnly] = useState(false);
  const [boardFilter, setBoardFilter] = useState('All');
  const [sortBy, setSortBy] = useState('score');
  const [inboxSelectMode, setInboxSelectMode] = useState(false);
  const [selectedInboxIds, setSelectedInboxIds] = useState(() => new Set());
  const [bulkSubmitting, setBulkSubmitting] = useState(false);

  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: {
        distance: 6,
      },
    }),
    useSensor(KeyboardSensor)
  );

  const availableBoards = useMemo(() => {
    const set = new Set();
    for (const job of jobs) {
      const normalized = String(job.source_board || '').trim().toLowerCase();
      if (normalized) set.add(normalized);
    }
    if (boardFilter !== 'All' && !set.has(boardFilter)) {
      set.add(boardFilter);
    }
    return Array.from(set).sort((a, b) =>
      formatSourceBoard(a).localeCompare(formatSourceBoard(b))
    );
  }, [jobs, boardFilter]);

  const filteredJobs = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return jobs.filter((job) => {
      if (!ACTIVE_STATUSES.includes(job.status)) return false;
      if (workModeFilter !== 'All' && job.work_mode !== workModeFilter) {
        return false;
      }
      if (clearanceOnly && !job.clearance_mentioned) {
        return false;
      }
      if (hasSalaryOnly && !(job.extracted_salary && String(job.extracted_salary).trim())) {
        return false;
      }
      if (boardFilter !== 'All') {
        const board = String(job.source_board || '').trim().toLowerCase();
        if (board !== boardFilter) return false;
      }
      if (q) {
        const hay = `${job.title} ${job.company} ${job.location_name || ''} ${job.source_board || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [jobs, searchQuery, workModeFilter, clearanceOnly, hasSalaryOnly, boardFilter]);

  const jobsByColumn = useMemo(() => {
    const map = {};
    for (const col of KANBAN_COLUMNS) {
      map[col.id] = [];
    }
    for (const job of filteredJobs) {
      if (map[job.status]) {
        map[job.status].push(job);
      }
    }
    return map;
  }, [filteredJobs]);

  const visibleInboxJobs = jobsByColumn.Inbox || [];

  useEffect(() => {
    if (!inboxSelectMode) return;
    if (visibleInboxJobs.length === 0) {
      setInboxSelectMode(false);
      setSelectedInboxIds(new Set());
      return;
    }
    const validIds = new Set(visibleInboxJobs.map((j) => j.id));
    setSelectedInboxIds((prev) => {
      let changed = false;
      const next = new Set();
      for (const id of prev) {
        if (validIds.has(id)) {
          next.add(id);
        } else {
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [inboxSelectMode, visibleInboxJobs]);

  const selectedInboxJobs = useMemo(
    () => visibleInboxJobs.filter((j) => selectedInboxIds.has(j.id)),
    [visibleInboxJobs, selectedInboxIds]
  );

  const handleToggleSelectMode = () => {
    setInboxSelectMode((prev) => {
      if (prev) setSelectedInboxIds(new Set());
      return !prev;
    });
  };

  const handleToggleInboxJob = (job) => {
    setSelectedInboxIds((prev) => {
      const next = new Set(prev);
      if (next.has(job.id)) {
        next.delete(job.id);
      } else {
        next.add(job.id);
      }
      return next;
    });
  };

  const handleSelectAllInbox = () => {
    setSelectedInboxIds(new Set(visibleInboxJobs.map((j) => j.id)));
  };

  const handleClearInboxSelection = () => {
    setSelectedInboxIds(new Set());
  };

  const handleBulkAction = async (nextStatus) => {
    if (!onBulkUpdateJobs || selectedInboxJobs.length === 0 || bulkSubmitting) {
      return;
    }
    setBulkSubmitting(true);
    try {
      await onBulkUpdateJobs(selectedInboxJobs, nextStatus);
      setSelectedInboxIds(new Set());
      setInboxSelectMode(false);
    } catch {
      // Parent handles rollback & error toast; keep selection so user can retry
    } finally {
      setBulkSubmitting(false);
    }
  };

  const handleDragStart = (event) => {
    const dragged = event.active?.data?.current?.job || null;
    setActiveJob(dragged);
  };

  const handleDragEnd = (event) => {
    const { active, over } = event;
    setActiveJob(null);

    if (!over) return;
    const targetStatus = String(over.id);
    if (!ACTIVE_STATUSES.includes(targetStatus)) return;

    const draggedJob =
      active?.data?.current?.job ||
      jobs.find((j) => String(j.id) === String(active.id));

    if (!draggedJob || draggedJob.status === targetStatus) return;
    onMoveJob(draggedJob, targetStatus);
  };

  const hasActiveFilters =
    Boolean(searchQuery.trim()) ||
    workModeFilter !== 'All' ||
    clearanceOnly ||
    hasSalaryOnly ||
    boardFilter !== 'All' ||
    sortBy !== 'score';

  return (
    <div className="flex flex-1 flex-col min-h-0">
      {/* Compact Filter Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2.5 px-4 pt-3 pb-2 lg:px-6">
        <div className="flex flex-wrap items-center gap-2">
          {/* Search Input */}
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-zinc-500" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              aria-label="Filter jobs"
              placeholder="Filter title, company, board…"
              className="w-56 sm:w-64 rounded-lg border border-zinc-800 bg-zinc-900/90 pl-8 pr-7 py-1.5 text-xs text-zinc-100 placeholder:text-zinc-500 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-zinc-500 hover:text-zinc-300 cursor-pointer"
                aria-label="Clear search"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {/* Work Mode Filter Pills */}
          <div className="inline-flex items-center rounded-lg border border-zinc-800 bg-zinc-900/70 p-0.5">
            {['All', 'Remote', 'Hybrid', 'Onsite'].map((mode) => (
              <button
                key={mode}
                type="button"
                onClick={() => setWorkModeFilter(mode)}
                className={`rounded-md px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer ${
                  workModeFilter === mode
                    ? 'bg-zinc-800 text-zinc-100 shadow-xs'
                    : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                {mode}
              </button>
            ))}
          </div>

          {/* Clearance Filter Pill */}
          <button
            type="button"
            onClick={() => setClearanceOnly((prev) => !prev)}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] font-medium transition-colors cursor-pointer ${
              clearanceOnly
                ? 'border-amber-400/50 bg-amber-500/20 text-amber-300'
                : 'border-zinc-800 bg-zinc-900/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200'
            }`}
          >
            <ShieldAlert className="h-3.5 w-3.5" />
            <span>Clearance Only</span>
          </button>

          {/* Has Salary Toggle Pill */}
          <button
            type="button"
            onClick={() => setHasSalaryOnly((prev) => !prev)}
            className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[11px] font-medium transition-colors cursor-pointer ${
              hasSalaryOnly
                ? 'border-emerald-400/50 bg-emerald-500/20 text-emerald-300'
                : 'border-zinc-800 bg-zinc-900/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200'
            }`}
          >
            <DollarSign className="h-3.5 w-3.5" />
            <span>Has Salary</span>
          </button>

          {/* Board Filter Select */}
          <div className="relative inline-flex items-center">
            <Globe className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-zinc-500" />
            <select
              aria-label="Filter by source board"
              value={boardFilter}
              onChange={(e) => setBoardFilter(e.target.value)}
              className={`rounded-lg border pl-7 pr-6 py-1.5 text-[11px] font-medium transition-colors focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 cursor-pointer ${
                boardFilter !== 'All'
                  ? 'border-sky-500/45 bg-sky-500/15 text-sky-200'
                  : 'border-zinc-800 bg-zinc-900/70 text-zinc-300 hover:border-zinc-700'
              }`}
            >
              <option value="All" className="bg-zinc-950 text-zinc-100">
                All Boards
              </option>
              {availableBoards.map((board) => (
                <option key={board} value={board} className="bg-zinc-950 text-zinc-100">
                  {formatSourceBoard(board)}
                </option>
              ))}
            </select>
          </div>

          {/* Sort Select */}
          <div className="relative inline-flex items-center">
            <ArrowUpDown className="pointer-events-none absolute left-2.5 h-3.5 w-3.5 text-zinc-500" />
            <select
              aria-label="Sort cards"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
              className={`rounded-lg border pl-7 pr-6 py-1.5 text-[11px] font-medium transition-colors focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 cursor-pointer ${
                sortBy !== 'score'
                  ? 'border-sky-500/45 bg-sky-500/15 text-sky-200'
                  : 'border-zinc-800 bg-zinc-900/70 text-zinc-300 hover:border-zinc-700'
              }`}
            >
              <option value="score" className="bg-zinc-950 text-zinc-100">
                Sort: Score
              </option>
              <option value="posted" className="bg-zinc-950 text-zinc-100">
                Sort: Newest Posted
              </option>
              <option value="activity" className="bg-zinc-950 text-zinc-100">
                Sort: Recent Activity
              </option>
            </select>
          </div>

          {hasActiveFilters && (
            <button
              type="button"
              onClick={() => {
                setSearchQuery('');
                setWorkModeFilter('All');
                setClearanceOnly(false);
                setHasSalaryOnly(false);
                setBoardFilter('All');
                setSortBy('score');
              }}
              className="text-[11px] text-sky-400 hover:text-sky-300 cursor-pointer px-1"
            >
              Reset
            </button>
          )}
        </div>

        <div className="text-xs text-zinc-500 tabular-nums">
          Showing <span className="font-medium text-zinc-300">{filteredJobs.length}</span>{' '}
          active {filteredJobs.length === 1 ? 'job' : 'jobs'}
        </div>
      </div>

      {/* Bulk Inbox Selection Bar */}
      {inboxSelectMode && (
        <div className="sticky top-[57px] z-20 mx-4 mb-2 lg:mx-6 flex flex-wrap items-center justify-between gap-2.5 rounded-xl border border-sky-500/40 bg-zinc-900/95 px-3.5 py-2 shadow-lg backdrop-blur-md">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="inline-flex items-center gap-1.5 font-semibold text-sky-300 tabular-nums">
              <CheckSquare className="h-3.5 w-3.5" />
              <span>{selectedInboxJobs.length} selected</span>
            </span>
            <span className="text-zinc-700">|</span>
            <button
              type="button"
              disabled={bulkSubmitting || selectedInboxJobs.length === visibleInboxJobs.length}
              onClick={handleSelectAllInbox}
              className="text-xs font-medium text-zinc-300 hover:text-zinc-100 disabled:text-zinc-600 disabled:cursor-not-allowed cursor-pointer"
            >
              Select All
            </button>
            <button
              type="button"
              disabled={bulkSubmitting || selectedInboxJobs.length === 0}
              onClick={handleClearInboxSelection}
              className="text-xs font-medium text-zinc-400 hover:text-zinc-200 disabled:text-zinc-600 disabled:cursor-not-allowed cursor-pointer"
            >
              Clear
            </button>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={bulkSubmitting || selectedInboxJobs.length === 0}
              onClick={() => handleBulkAction('Archived')}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-800 px-2.5 py-1 text-xs font-medium text-zinc-200 hover:bg-zinc-700 disabled:opacity-45 disabled:cursor-not-allowed transition-colors cursor-pointer"
            >
              <Archive className="h-3.5 w-3.5" />
              <span>Archive ({selectedInboxJobs.length})</span>
            </button>
            <button
              type="button"
              disabled={bulkSubmitting || selectedInboxJobs.length === 0}
              onClick={() => handleBulkAction('Ignored')}
              className="inline-flex items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 px-2.5 py-1 text-xs font-medium text-rose-200 hover:bg-rose-500/25 disabled:opacity-45 disabled:cursor-not-allowed transition-colors cursor-pointer"
            >
              <EyeOff className="h-3.5 w-3.5" />
              <span>Ignore ({selectedInboxJobs.length})</span>
            </button>
            <button
              type="button"
              disabled={bulkSubmitting}
              onClick={handleToggleSelectMode}
              className="rounded-lg p-1 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100 disabled:opacity-45 cursor-pointer"
              aria-label="Exit select mode"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}

      {/* Kanban Columns */}
      {loading ? (
        <div className="flex flex-1 gap-3.5 overflow-x-auto px-4 pb-6 pt-2 lg:px-6">
          {KANBAN_COLUMNS.map((col) => (
            <div
              key={col.id}
              className="min-w-[290px] w-[305px] xl:flex-1 xl:min-w-[250px] xl:w-auto rounded-2xl border border-zinc-800/80 bg-zinc-900/30 p-3 space-y-3"
            >
              <div className="h-5 w-32 rounded bg-zinc-800 animate-pulse" />
              <div className="h-32 rounded-xl bg-zinc-900/80 border border-zinc-800/60 animate-pulse" />
              <div className="h-28 rounded-xl bg-zinc-900/60 border border-zinc-800/60 animate-pulse" />
            </div>
          ))}
        </div>
      ) : (
        <DndContext
          sensors={sensors}
          collisionDetection={columnCollisionDetection}
          onDragStart={handleDragStart}
          onDragEnd={handleDragEnd}
          onDragCancel={() => setActiveJob(null)}
        >
          <div className="flex flex-1 gap-3.5 overflow-x-auto px-4 pb-6 pt-2 lg:px-6 items-start">
            {KANBAN_COLUMNS.map((column) => {
              const isInbox = column.id === 'Inbox';
              return (
                <KanbanColumn
                  key={column.id}
                  column={column}
                  jobs={jobsByColumn[column.id] || []}
                  sortBy={sortBy}
                  followupDays={followupDays}
                  onSelectJob={onSelectJob}
                  onIgnoreJob={onIgnoreJob}
                  selectable={isInbox && inboxSelectMode}
                  selectedIds={isInbox ? selectedInboxIds : null}
                  onToggleSelect={isInbox ? handleToggleInboxJob : undefined}
                  showSelectToggle={
                    isInbox &&
                    Boolean(onBulkUpdateJobs) &&
                    (visibleInboxJobs.length > 0 || inboxSelectMode)
                  }
                  onToggleSelectMode={isInbox ? handleToggleSelectMode : undefined}
                />
              );
            })}
          </div>

          <DragOverlay dropAnimation={{ duration: 180, easing: 'ease' }}>
            {activeJob ? (
              <div className="w-[290px]">
                <JobCardContent
                  job={activeJob}
                  followupDays={followupDays}
                  isOverlay
                />
              </div>
            ) : null}
          </DragOverlay>
        </DndContext>
      )}
    </div>
  );
}

export default React.memo(KanbanBoard);
