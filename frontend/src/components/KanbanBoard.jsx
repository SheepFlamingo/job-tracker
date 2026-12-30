import React, { useMemo, useState } from 'react';
import {
  DndContext,
  DragOverlay,
  PointerSensor,
  closestCorners,
  pointerWithin,
  useDroppable,
  useSensor,
  useSensors,
} from '@dnd-kit/core';
import { ArrowUpDown, Clock, DollarSign, Globe, Search, ShieldAlert, X } from 'lucide-react';
import { ACTIVE_STATUSES, KANBAN_COLUMNS } from '../constants';
import { formatSourceBoard, isJobAging, sortColumnJobs } from '../utils/format';
import JobCard, { JobCardContent } from './JobCard';

function KanbanColumn({ column, jobs, sortBy = 'score', onSelectJob, onIgnoreJob }) {
  const { isOver, setNodeRef } = useDroppable({
    id: column.id,
  });

  const sortedJobs = useMemo(
    () => sortColumnJobs(column.id, jobs, sortBy),
    [column.id, jobs, sortBy]
  );

  const firstAgingIndex =
    column.id === 'Inbox'
      ? sortedJobs.findIndex((j) => isJobAging(j))
      : -1;

  const agingCount =
    column.id === 'Inbox'
      ? sortedJobs.filter((j) => isJobAging(j)).length
      : 0;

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
      <div className="flex items-center justify-between gap-2 border-b border-zinc-800/80 px-3.5 py-3 shrink-0">
        <div className="flex items-center gap-2 min-w-0">
          <span className={`h-2 w-2 rounded-full shrink-0 ${column.dotClass}`} />
          <h2 className="text-xs font-semibold tracking-wide text-zinc-200 truncate">
            {column.label}
          </h2>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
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
                : 'border-zinc-800/80 text-zinc-600'
            }`}
          >
            <p className="text-xs font-medium">
              {isOver ? `Drop to move to ${column.label}` : 'No jobs here'}
            </p>
            {!isOver && column.id === 'Inbox' && (
              <p className="mt-1 text-[11px] text-zinc-600">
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
                onSelect={onSelectJob}
                onIgnore={onIgnoreJob}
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

export default function KanbanBoard({
  jobs = [],
  loading,
  onMoveJob,
  onSelectJob,
  onIgnoreJob,
}) {
  const [activeJob, setActiveJob] = useState(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [workModeFilter, setWorkModeFilter] = useState('All');
  const [clearanceOnly, setClearanceOnly] = useState(false);
  const [hasSalaryOnly, setHasSalaryOnly] = useState(false);
  const [boardFilter, setBoardFilter] = useState('All');
  const [sortBy, setSortBy] = useState('score');

  const sensors = useSensors(
    useSensor(PointerSensor, {
      activationConstraint: {
        distance: 6,
      },
    })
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
            {KANBAN_COLUMNS.map((column) => (
              <KanbanColumn
                key={column.id}
                column={column}
                jobs={jobsByColumn[column.id] || []}
                sortBy={sortBy}
                onSelectJob={onSelectJob}
                onIgnoreJob={onIgnoreJob}
              />
            ))}
          </div>

          <DragOverlay dropAnimation={{ duration: 180, easing: 'ease' }}>
            {activeJob ? (
              <div className="w-[290px]">
                <JobCardContent job={activeJob} isOverlay />
              </div>
            ) : null}
          </DragOverlay>
        </DndContext>
      )}
    </div>
  );
}
