import React, { useEffect, useState } from 'react';
import {
  AlertCircle,
  Briefcase,
  Building2,
  Calendar,
  Check,
  CheckCircle2,
  Clock,
  DollarSign,
  ExternalLink,
  FileText,
  MapPin,
  Save,
  ShieldAlert,
  Sparkles,
  StickyNote,
  X,
} from 'lucide-react';
import { ALL_STATUSES, STATUS_LABELS } from '../constants';
import {
  formatFullDateTime,
  formatShortDate,
  formatSourceBoard,
  getScoreStyle,
  getWorkModeStyle,
  isSafeHttpUrl,
} from '../utils/format';

export default function JobDrawer({
  job,
  onClose,
  onUpdateStatus,
  onSaveNotes,
}) {
  const [notes, setNotes] = useState('');
  const [savingNotes, setSavingNotes] = useState(false);
  const [notesFeedback, setNotesFeedback] = useState(null); // { type: 'ok'|'err', text }
  const [updatingStatus, setUpdatingStatus] = useState(false);

  useEffect(() => {
    if (!job) return;
    setNotes(job.user_notes || '');
    setNotesFeedback(null);
  }, [job?.id, job?.user_notes]);

  useEffect(() => {
    if (!job) return;
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [job, onClose]);

  if (!job) return null;

  const scoreStyle = getScoreStyle(job.confidence_score);
  const isNotesDirty = notes !== (job.user_notes || '');
  const hasSalary = Boolean(job.extracted_salary && String(job.extracted_salary).trim());
  const hasYoe = Boolean(job.extracted_yoe && String(job.extracted_yoe).trim());
  const strengths = Array.isArray(job.strengths) ? job.strengths : [];
  const gaps = Array.isArray(job.gaps) ? job.gaps : [];

  const handleStatusChange = async (e) => {
    const nextStatus = e.target.value;
    if (nextStatus === job.status) return;
    setUpdatingStatus(true);
    try {
      await onUpdateStatus(job, nextStatus);
    } finally {
      setUpdatingStatus(false);
    }
  };

  const handleNotesSubmit = async () => {
    setSavingNotes(true);
    setNotesFeedback(null);
    try {
      await onSaveNotes(job, notes);
      setNotesFeedback({ type: 'ok', text: 'Notes saved' });
      window.setTimeout(() => {
        setNotesFeedback((curr) => (curr?.type === 'ok' ? null : curr));
      }, 2500);
    } catch (err) {
      setNotesFeedback({
        type: 'err',
        text: err?.message || 'Failed to save notes',
      });
    } finally {
      setSavingNotes(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/65 backdrop-blur-xs"
      onClick={onClose}
    >
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={`${job.title} at ${job.company}`}
        className="flex h-full w-full max-w-2xl flex-col border-l border-zinc-800 bg-zinc-950 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Top Sticky Header */}
        <div className="border-b border-zinc-800 bg-zinc-900/70 px-6 py-4 shrink-0">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-bold tabular-nums ${scoreStyle.badge}`}
                >
                  Score: {job.confidence_score}/100
                </span>

                {job.clearance_mentioned === true && (
                  <span className="inline-flex items-center gap-1 rounded-md border border-amber-400/50 bg-amber-500/20 px-2 py-0.5 text-xs font-semibold text-amber-300">
                    <ShieldAlert className="h-3.5 w-3.5" />
                    <span>Clearance</span>
                  </span>
                )}

                <span
                  className={`inline-flex items-center rounded-md border px-2 py-0.5 text-xs font-medium ${getWorkModeStyle(
                    job.work_mode
                  )}`}
                >
                  {job.work_mode || 'Unknown'}
                </span>
              </div>

              <h2 className="text-lg font-semibold leading-snug text-zinc-100">
                {job.title}
              </h2>

              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-zinc-400">
                <span className="inline-flex items-center gap-1.5 font-medium text-zinc-200">
                  <Building2 className="h-3.5 w-3.5 text-zinc-500" />
                  {job.company}
                </span>

                {job.location_name && (
                  <span className="inline-flex items-center gap-1">
                    <MapPin className="h-3.5 w-3.5 text-zinc-500" />
                    {job.location_name}
                  </span>
                )}

                <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[11px] text-zinc-300">
                  {formatSourceBoard(job.source_board)}
                </span>
              </div>
            </div>

            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100 transition-colors cursor-pointer shrink-0"
              aria-label="Close job detail drawer"
            >
              <X className="h-5 w-5" />
            </button>
          </div>

          {/* Metadata Pills Row */}
          <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
            {hasYoe && (
              <span className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1 text-zinc-300">
                <Briefcase className="h-3.5 w-3.5 text-sky-400" />
                <span className="text-zinc-500">YoE:</span>
                <span className="font-medium">{job.extracted_yoe}</span>
              </span>
            )}

            {hasSalary && (
              <span className="inline-flex items-center gap-1 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-emerald-300 font-medium">
                <DollarSign className="h-3.5 w-3.5 text-emerald-400" />
                <span>{job.extracted_salary}</span>
              </span>
            )}

            {job.posted_at && (
              <span
                title={formatFullDateTime(job.posted_at)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1 text-zinc-400"
              >
                <Calendar className="h-3.5 w-3.5 text-zinc-500" />
                <span>Posted {formatShortDate(job.posted_at)}</span>
              </span>
            )}

            <span
              title={formatFullDateTime(job.last_activity_at)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1 text-zinc-400"
            >
              <Clock className="h-3.5 w-3.5 text-zinc-500" />
              <span>Activity {formatShortDate(job.last_activity_at) || '—'}</span>
            </span>
          </div>

          {/* Action Bar: Status Dropdown + External Apply Link */}
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 pt-3 border-t border-zinc-800/80">
            <div className="flex items-center gap-2">
              <label
                htmlFor="drawer-status-select"
                className="text-xs font-medium text-zinc-400"
              >
                Status
              </label>
              <select
                id="drawer-status-select"
                value={job.status}
                disabled={updatingStatus}
                onChange={handleStatusChange}
                className="rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-xs font-medium text-zinc-100 focus:border-sky-500 focus:outline-none focus:ring-1 focus:ring-sky-500/30 disabled:opacity-50 cursor-pointer"
              >
                {ALL_STATUSES.map((st) => (
                  <option key={st} value={st}>
                    {STATUS_LABELS[st] || st}
                  </option>
                ))}
              </select>
            </div>

            {isSafeHttpUrl(job.url) && (
              <a
                href={job.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-4 py-1.5 text-xs font-semibold text-zinc-950 hover:bg-sky-400 transition-colors shadow-sm"
              >
                <span>Apply on {formatSourceBoard(job.source_board)}</span>
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            )}
          </div>
        </div>

        {/* Scrollable Content */}
        <div className="flex-1 overflow-y-auto px-6 py-5 space-y-5">
          {/* AI Summary */}
          <section className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-2">
            <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-sky-400">
              <Sparkles className="h-3.5 w-3.5" />
              <span>AI Summary</span>
            </div>
            <p className="text-sm leading-relaxed text-zinc-200">
              {job.summary || 'No AI summary available.'}
            </p>
          </section>

          {/* Strengths & Gaps */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5">
            <section className="rounded-xl border border-emerald-500/20 bg-emerald-500/[0.04] p-4 space-y-2.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-emerald-400">
                <CheckCircle2 className="h-3.5 w-3.5" />
                <span>Strengths</span>
              </div>
              {strengths.length > 0 ? (
                <ul className="space-y-1.5 text-xs text-zinc-200 leading-relaxed">
                  {strengths.map((item, idx) => (
                    <li key={idx} className="flex items-start gap-2">
                      <span className="mt-1.5 h-1.5 w-1.5 rounded-full bg-emerald-400 shrink-0" />
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-zinc-500">None highlighted.</p>
              )}
            </section>

            <section className="rounded-xl border border-amber-500/20 bg-amber-500/[0.04] p-4 space-y-2.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-amber-400">
                <AlertCircle className="h-3.5 w-3.5" />
                <span>Gaps</span>
              </div>
              {gaps.length > 0 ? (
                <ul className="space-y-1.5 text-xs text-zinc-200 leading-relaxed">
                  {gaps.map((item, idx) => (
                    <li key={idx} className="flex items-start gap-2">
                      <span className="mt-1.5 h-1.5 w-1.5 rounded-full bg-amber-400 shrink-0" />
                      <span>{item}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-zinc-500">No notable gaps flagged.</p>
              )}
            </section>
          </div>

          {/* Editable Personal Notes */}
          <section className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <label
                htmlFor="drawer-personal-notes"
                className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-zinc-300"
              >
                <StickyNote className="h-3.5 w-3.5 text-indigo-400" />
                <span>Personal Notes</span>
              </label>

              <div className="flex items-center gap-2">
                {notesFeedback && (
                  <span
                    className={`inline-flex items-center gap-1 text-xs font-medium ${
                      notesFeedback.type === 'ok'
                        ? 'text-emerald-400'
                        : 'text-rose-400'
                    }`}
                  >
                    {notesFeedback.type === 'ok' && <Check className="h-3.5 w-3.5" />}
                    {notesFeedback.text}
                  </span>
                )}
                {isNotesDirty && !savingNotes && (
                  <span className="text-[11px] text-amber-400">Unsaved</span>
                )}
              </div>
            </div>

            <textarea
              id="drawer-personal-notes"
              rows={4}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Track recruiter contacts, referral details, interview prep notes, or follow-up dates…"
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 resize-y"
            />

            <div className="flex justify-end">
              <button
                type="button"
                disabled={savingNotes || !isNotesDirty}
                onClick={handleNotesSubmit}
                className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-100 px-3.5 py-1.5 text-xs font-semibold text-zinc-950 hover:bg-white disabled:opacity-40 disabled:cursor-not-allowed transition-colors cursor-pointer"
              >
                <Save className="h-3.5 w-3.5" />
                <span>{savingNotes ? 'Saving…' : 'Save Notes'}</span>
              </button>
            </div>
          </section>

          {/* Full Job Description */}
          <section className="rounded-xl border border-zinc-800 bg-zinc-900/35 p-4 space-y-2.5">
            <div className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-zinc-400">
              <FileText className="h-3.5 w-3.5" />
              <span>Full Job Description</span>
            </div>
            <div className="whitespace-pre-wrap break-words text-sm leading-relaxed text-zinc-300 font-normal">
              {job.description || 'No full job description stored.'}
            </div>
          </section>
        </div>
      </aside>
    </div>
  );
}
