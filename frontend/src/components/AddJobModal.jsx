import React, { useEffect, useState } from 'react';
import { AlertTriangle, Loader2, PlusCircle, X } from 'lucide-react';
import { api } from '../api';

const WORK_MODE_OPTIONS = ['Auto', 'Remote', 'Hybrid', 'Onsite'];

export default function AddJobModal({
  isOpen,
  locations = [],
  defaultLocationId = null,
  onClose,
  onCreated,
}) {
  const [locationId, setLocationId] = useState('');
  const [url, setUrl] = useState('');
  const [description, setDescription] = useState('');
  const [title, setTitle] = useState('');
  const [company, setCompany] = useState('');
  const [workMode, setWorkMode] = useState('Auto');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [errorStatus, setErrorStatus] = useState(null);

  useEffect(() => {
    if (!isOpen) return;
    const validDefault =
      typeof defaultLocationId === 'number' &&
      locations.some((loc) => loc.id === defaultLocationId);
    if (validDefault) {
      setLocationId(String(defaultLocationId));
    } else if (locations.length > 0) {
      setLocationId(String(locations[0].id));
    } else {
      setLocationId('');
    }
    setUrl('');
    setDescription('');
    setTitle('');
    setCompany('');
    setWorkMode('Auto');
    setSubmitting(false);
    setError('');
    setErrorStatus(null);
  }, [isOpen, defaultLocationId, locations]);

  useEffect(() => {
    if (!isOpen) return;
    const handleKey = (e) => {
      if (e.key === 'Escape' && !submitting) onClose();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [isOpen, submitting, onClose]);

  if (!isOpen) return null;

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setErrorStatus(null);

    if (!locationId) {
      setError('Please select a target location (add one first if none exist).');
      return;
    }

    const trimmedUrl = url.trim();
    const trimmedDescription = description.trim();
    if (!trimmedUrl && !trimmedDescription) {
      setError('Provide a job URL, paste a job description, or both.');
      return;
    }

    if (trimmedUrl && !/^https?:\/\//i.test(trimmedUrl)) {
      setError('Job URL must start with http:// or https://.');
      return;
    }

    const payload = {
      location_id: Number(locationId),
      url: trimmedUrl,
      description: trimmedDescription,
      title: title.trim(),
      company: company.trim(),
      work_mode: workMode === 'Auto' ? null : workMode,
    };

    setSubmitting(true);
    try {
      const createdJob = await api.createManualJob(payload);
      onCreated?.(createdJob);
      onClose();
    } catch (err) {
      setErrorStatus(err?.status ?? null);
      setError(err?.message || 'Failed to add and score job.');
    } finally {
      setSubmitting(false);
    }
  };

  const isFetchBlockedError =
    errorStatus === 422 ||
    /block|fetch|captcha|forbidden|403|characters/i.test(error);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4"
      onClick={() => {
        if (!submitting) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="add-job-modal-title"
        className="w-full max-w-xl rounded-2xl border border-zinc-800 bg-zinc-900 shadow-2xl overflow-hidden max-h-[90vh] flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-zinc-800 px-5 py-4 shrink-0">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-emerald-400">
              <PlusCircle className="h-4 w-4" />
            </div>
            <div>
              <h2 id="add-job-modal-title" className="text-sm font-semibold text-zinc-100">
                Add Job Manually
              </h2>
              <p className="text-xs text-zinc-400">
                Paste a link or description to score with AI and add to Inbox.
              </p>
            </div>
          </div>
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100 disabled:opacity-40 transition-colors cursor-pointer"
            aria-label="Close modal"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="space-y-4 px-5 py-4 overflow-y-auto">
          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2.5 text-xs text-rose-200">
              <AlertTriangle className="h-4 w-4 shrink-0 text-rose-400 mt-0.5" />
              <div className="space-y-1">
                <p className="font-medium text-rose-300">{error}</p>
                {errorStatus === 422 && isFetchBlockedError && (
                  <p className="text-[11px] text-rose-200/85">
                    This site appears to block automated fetching. Copy the job
                    description from your browser and paste it into the Job
                    Description field below, then submit again.
                  </p>
                )}
              </div>
            </div>
          )}

          {/* Location */}
          <div className="space-y-1.5">
            <label
              htmlFor="manual-job-location"
              className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
            >
              Location <span className="text-rose-400">*</span>
            </label>
            <select
              id="manual-job-location"
              required
              disabled={submitting || locations.length === 0}
              value={locationId}
              onChange={(e) => setLocationId(e.target.value)}
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 disabled:opacity-50 cursor-pointer"
            >
              {locations.length === 0 ? (
                <option value="">No locations configured</option>
              ) : (
                locations.map((loc) => (
                  <option
                    key={loc.id}
                    value={String(loc.id)}
                    className="bg-zinc-950 text-zinc-100"
                  >
                    {loc.name}
                  </option>
                ))
              )}
            </select>
          </div>

          {/* Job URL */}
          <div className="space-y-1.5">
            <label
              htmlFor="manual-job-url"
              className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
            >
              Job URL{' '}
              <span className="text-zinc-600 normal-case">
                (optional if description provided)
              </span>
            </label>
            <input
              id="manual-job-url"
              type="url"
              disabled={submitting}
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://company.com/careers/job-123"
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 disabled:opacity-50"
            />
          </div>

          {/* Job Description */}
          <div className="space-y-1.5">
            <label
              htmlFor="manual-job-description"
              className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
            >
              Job Description{' '}
              <span className="text-zinc-600 normal-case">
                (optional if URL provided)
              </span>
            </label>
            <textarea
              id="manual-job-description"
              rows={6}
              disabled={submitting}
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Paste the full job description here…"
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 resize-y disabled:opacity-50"
            />
            <p className="text-[11px] text-zinc-500">
              Paste description if a site blocks automated fetching.
            </p>
          </div>

          {/* Optional Metadata Row */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="space-y-1.5">
              <label
                htmlFor="manual-job-title"
                className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
              >
                Title <span className="text-zinc-600 normal-case">(opt.)</span>
              </label>
              <input
                id="manual-job-title"
                type="text"
                disabled={submitting}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="Auto-detected"
                className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 disabled:opacity-50"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="manual-job-company"
                className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
              >
                Company <span className="text-zinc-600 normal-case">(opt.)</span>
              </label>
              <input
                id="manual-job-company"
                type="text"
                disabled={submitting}
                value={company}
                onChange={(e) => setCompany(e.target.value)}
                placeholder="Auto-detected"
                className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 disabled:opacity-50"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="manual-job-work-mode"
                className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
              >
                Work Mode
              </label>
              <select
                id="manual-job-work-mode"
                disabled={submitting}
                value={workMode}
                onChange={(e) => setWorkMode(e.target.value)}
                className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-2 text-xs text-zinc-100 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 disabled:opacity-50 cursor-pointer"
              >
                {WORK_MODE_OPTIONS.map((opt) => (
                  <option
                    key={opt}
                    value={opt}
                    className="bg-zinc-950 text-zinc-100"
                  >
                    {opt}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Footer Buttons */}
          <div className="flex items-center justify-end gap-2 pt-2 border-t border-zinc-800">
            <button
              type="button"
              disabled={submitting}
              onClick={onClose}
              className="rounded-lg border border-zinc-800 bg-zinc-900 px-3.5 py-2 text-xs font-medium text-zinc-300 hover:bg-zinc-800 disabled:opacity-50 transition-colors cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting || locations.length === 0}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-60 transition-colors cursor-pointer"
            >
              {submitting ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>Scoring with AI…</span>
                </>
              ) : (
                <>
                  <PlusCircle className="h-3.5 w-3.5" />
                  <span>Add &amp; Score Job</span>
                </>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
