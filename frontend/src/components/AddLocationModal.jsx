import React, { useEffect, useState } from 'react';
import { MapPin, X } from 'lucide-react';
import TagChipInput from './TagChipInput';

export default function AddLocationModal({
  isOpen,
  initialLocation = null,
  onClose,
  onSave,
}) {
  const isEditing = Boolean(initialLocation);

  const [name, setName] = useState('');
  const [searchTerms, setSearchTerms] = useState([]);
  const [builtinSlug, setBuiltinSlug] = useState('');
  const [enabled, setEnabled] = useState(true);
  const [locationNotes, setLocationNotes] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!isOpen) return;
    if (initialLocation) {
      setName(initialLocation.name || '');
      setSearchTerms(Array.isArray(initialLocation.search_terms) ? initialLocation.search_terms : []);
      setBuiltinSlug(initialLocation.builtin_slug || '');
      setEnabled(Boolean(initialLocation.enabled));
      setLocationNotes(initialLocation.location_notes || '');
    } else {
      setName('');
      setSearchTerms([]);
      setBuiltinSlug('');
      setEnabled(true);
      setLocationNotes('');
    }
    setError('');
  }, [isOpen, initialLocation]);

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

    const trimmedName = name.trim();
    if (!trimmedName) {
      setError('Location name is required.');
      return;
    }

    const finalTerms =
      searchTerms.length > 0 ? searchTerms : [trimmedName];

    const payload = {
      name: trimmedName,
      search_terms: finalTerms,
      enabled,
      builtin_slug: builtinSlug.trim() || null,
      location_notes: locationNotes.trim(),
    };

    setSubmitting(true);
    try {
      await onSave(payload, initialLocation?.id ?? null);
      onClose();
    } catch (err) {
      setError(err?.message || 'Failed to save location.');
    } finally {
      setSubmitting(false);
    }
  };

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
        aria-labelledby="add-location-modal-title"
        className="w-full max-w-lg rounded-2xl border border-zinc-800 bg-zinc-900 shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-zinc-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-sky-500/15 border border-sky-500/30 text-sky-400">
              <MapPin className="h-4 w-4" />
            </div>
            <div>
              <h2 id="add-location-modal-title" className="text-sm font-semibold text-zinc-100">
                {isEditing ? `Edit Location: ${initialLocation.name}` : 'Add Location Sub-Sheet'}
              </h2>
              <p className="text-xs text-zinc-400">
                Configure search geography and AI scoring notes.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100 transition-colors cursor-pointer"
            aria-label="Close modal"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} className="space-y-4 px-5 py-4">
          {error && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
              {error}
            </div>
          )}

          {/* Location Name */}
          <div className="space-y-1.5">
            <label
              htmlFor="loc-name"
              className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
            >
              Name <span className="text-rose-400">*</span>
            </label>
            <input
              id="loc-name"
              type="text"
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Chicago, Austin, Remote (US)"
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30"
            />
          </div>

          {/* Search Terms */}
          <TagChipInput
            id="loc-search-terms"
            label="Search Terms"
            description='Press Enter after each search term (e.g. "Chicago, IL", "Austin, TX"). Semicolons also split pasted lists.'
            values={searchTerms}
            onChange={setSearchTerms}
            placeholder="e.g. Chicago, IL"
            splitOnComma={false}
            chipTone="sky"
          />

          {/* Optional BuiltIn Slug */}
          <div className="space-y-1.5">
            <label
              htmlFor="loc-builtin"
              className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
            >
              BuiltIn Slug <span className="text-zinc-400 normal-case">(optional)</span>
            </label>
            <input
              id="loc-builtin"
              type="text"
              value={builtinSlug}
              onChange={(e) => setBuiltinSlug(e.target.value)}
              placeholder="e.g. builtinchicago.org"
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm font-mono text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30"
            />
          </div>

          {/* Enabled Toggle */}
          <div className="flex items-center justify-between rounded-lg border border-zinc-800 bg-zinc-950/60 px-3.5 py-2.5">
            <div>
              <p className="text-xs font-medium text-zinc-200">
                Scraping Enabled
              </p>
              <p className="text-[11px] text-zinc-500">
                Paused locations are skipped when running a full scrape.
              </p>
            </div>
            <button
              type="button"
              role="switch"
              aria-label="Toggle scraping enabled"
              aria-checked={enabled}
              onClick={() => setEnabled((prev) => !prev)}
              className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors cursor-pointer ${
                enabled ? 'bg-emerald-500' : 'bg-zinc-700'
              }`}
            >
              <span
                className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
                  enabled ? 'translate-x-6' : 'translate-x-1'
                }`}
              />
            </button>
          </div>

          {/* Location Notes */}
          <div className="space-y-1.5">
            <label
              htmlFor="loc-notes"
              className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
            >
              Location Notes
            </label>
            <textarea
              id="loc-notes"
              rows={3}
              value={locationNotes}
              onChange={(e) => setLocationNotes(e.target.value)}
              placeholder="Guidance passed to the AI scorer (e.g., must be genuinely in Austin metro, reject relocation-bait)"
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-600 focus:border-sky-500/60 focus:outline-none focus:ring-1 focus:ring-sky-500/30 resize-y"
            />
          </div>

          {/* Footer Buttons */}
          <div className="flex items-center justify-end gap-2 pt-2 border-t border-zinc-800">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-zinc-800 bg-zinc-900 px-3.5 py-2 text-xs font-medium text-zinc-300 hover:bg-zinc-800 transition-colors cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="rounded-lg bg-sky-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-sky-400 disabled:opacity-50 transition-colors cursor-pointer"
            >
              {submitting
                ? 'Saving…'
                : isEditing
                  ? 'Save Changes'
                  : 'Create Location'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
