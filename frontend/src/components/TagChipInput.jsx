import React, { useState } from 'react';
import { Plus, X } from 'lucide-react';

/**
 * Interactive tag-chip input.
 * - splitOnComma=true: pressing Enter or ',' commits chips (great for target_roles, blocked_titles, blocked_cohorts).
 * - splitOnComma=false: pressing Enter (or clicking Add) commits chips so values like "Chicago, IL" stay intact.
 */
export default function TagChipInput({
  id,
  label,
  description,
  values = [],
  onChange,
  placeholder = 'Type and press Enter…',
  splitOnComma = true,
  chipTone = 'default',
}) {
  const [draft, setDraft] = useState('');

  const toneClasses = {
    default: 'bg-zinc-800 text-zinc-200 border-zinc-700',
    sky: 'bg-sky-500/15 text-sky-200 border-sky-500/30',
    rose: 'bg-rose-500/15 text-rose-200 border-rose-500/30',
    amber: 'bg-amber-500/15 text-amber-200 border-amber-500/30',
  };

  const commitRaw = (raw) => {
    const parts = splitOnComma
      ? raw.split(/[,\n]+/)
      : raw.split(/[;\n]+/);

    const next = [...values];
    const existingLower = new Set(values.map((v) => v.toLowerCase()));
    let changed = false;

    for (const part of parts) {
      const cleaned = part.trim();
      if (!cleaned) continue;
      if (!existingLower.has(cleaned.toLowerCase())) {
        next.push(cleaned);
        existingLower.add(cleaned.toLowerCase());
        changed = true;
      }
    }

    if (changed) {
      onChange(next);
    }
    setDraft('');
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      if (draft.trim()) {
        commitRaw(draft);
      }
    } else if (splitOnComma && e.key === ',') {
      e.preventDefault();
      if (draft.trim()) {
        commitRaw(draft);
      }
    } else if (e.key === 'Backspace' && !draft && values.length > 0) {
      onChange(values.slice(0, -1));
    }
  };

  const handleBlur = () => {
    if (draft.trim()) {
      commitRaw(draft);
    }
  };

  const removeAt = (idx) => {
    onChange(values.filter((_, i) => i !== idx));
  };

  return (
    <div className="space-y-1.5">
      {label && (
        <label
          htmlFor={id}
          className="block text-xs font-medium uppercase tracking-wider text-zinc-400"
        >
          {label}
        </label>
      )}
      {description && (
        <p className="text-xs text-zinc-500">{description}</p>
      )}
      <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-zinc-800 bg-zinc-950/90 px-2.5 py-2 focus-within:border-sky-500/60 focus-within:ring-1 focus-within:ring-sky-500/30 transition-colors">
        {values.map((item, idx) => (
          <span
            key={`${item}-${idx}`}
            className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium ${
              toneClasses[chipTone] || toneClasses.default
            }`}
          >
            <span>{item}</span>
            <button
              type="button"
              onClick={() => removeAt(idx)}
              className="rounded p-0.5 text-current/60 hover:bg-white/10 hover:text-current transition-colors"
              aria-label={`Remove ${item}`}
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
        <div className="flex flex-1 items-center gap-1 min-w-[140px]">
          <input
            id={id}
            type="text"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={handleKeyDown}
            onBlur={handleBlur}
            placeholder={values.length === 0 ? placeholder : 'Add item…'}
            className="w-full bg-transparent text-sm text-zinc-100 placeholder:text-zinc-600 focus:outline-none py-0.5"
          />
          {draft.trim() && (
            <button
              type="button"
              onMouseDown={(e) => {
                e.preventDefault();
                commitRaw(draft);
              }}
              className="inline-flex items-center gap-0.5 rounded-md bg-zinc-800 px-2 py-0.5 text-xs font-medium text-zinc-200 hover:bg-zinc-700 transition-colors shrink-0"
            >
              <Plus className="h-3 w-3" />
              Add
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
