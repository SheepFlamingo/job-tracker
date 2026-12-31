import React, { useState } from 'react';
import {
  Archive,
  BarChart3,
  Globe,
  Layers,
  MapPin,
  Pencil,
  Plus,
  Settings,
  Trash2,
} from 'lucide-react';

export default function LocationTabs({
  locations = [],
  activeTab,
  onSelectTab,
  onToggleEnabled,
  onOpenAddModal,
  onEditLocation,
  onDeleteLocation,
  togglingLocationId,
  archivedCount,
}) {
  const [confirmDeleteId, setConfirmDeleteId] = useState(null);
  const [isDeleting, setIsDeleting] = useState(false);

  const totalInboxCount = locations.reduce(
    (sum, loc) => sum + (Number(loc.inbox_count) || 0),
    0
  );

  const selectedLocation =
    typeof activeTab === 'number'
      ? locations.find((l) => l.id === activeTab) || null
      : null;

  const handleConfirmDelete = async (locId) => {
    setIsDeleting(true);
    try {
      await onDeleteLocation(locId);
      setConfirmDeleteId(null);
    } finally {
      setIsDeleting(false);
    }
  };

  return (
    <div className="border-b border-zinc-800/80 bg-zinc-950">
      {/* Main Sub-Sheet Tab Strip */}
      <div className="flex items-center justify-between gap-3 px-4 lg:px-6 overflow-x-auto">
        <div className="flex items-center gap-1 py-2 min-w-max" role="tablist" aria-label="Job tracker views">
          {/* All Locations Tab */}
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'all'}
            onClick={() => onSelectTab('all')}
            className={`inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-medium transition-all cursor-pointer ${
              activeTab === 'all'
                ? 'bg-zinc-800/95 text-zinc-100 shadow-sm ring-1 ring-zinc-700'
                : 'text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200'
            }`}
          >
            <Layers className="h-3.5 w-3.5 text-sky-400" />
            <span>All Locations</span>
            <span
              className={`rounded-full px-1.5 py-0.5 text-[11px] font-semibold tabular-nums ${
                activeTab === 'all'
                  ? 'bg-sky-500/20 text-sky-300'
                  : 'bg-zinc-800 text-zinc-400'
              }`}
            >
              {totalInboxCount}
            </span>
          </button>

          {/* Per-Location Sub-Sheet Tabs */}
          {locations.map((loc) => {
            const isSelected = activeTab === loc.id;
            const isToggling = togglingLocationId === loc.id;
            return (
              <div
                key={loc.id}
                className={`group inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-medium transition-all select-none ${
                  isSelected
                    ? 'bg-zinc-800/95 text-zinc-100 shadow-sm ring-1 ring-zinc-700'
                    : 'text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200'
                } ${!loc.enabled ? 'opacity-70' : ''}`}
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={isSelected}
                  onClick={() => {
                    setConfirmDeleteId(null);
                    onSelectTab(loc.id);
                  }}
                  className="inline-flex items-center gap-2 py-0.5 cursor-pointer"
                >
                  <MapPin
                    className={`h-3.5 w-3.5 shrink-0 ${
                      loc.enabled ? 'text-sky-400' : 'text-zinc-400'
                    }`}
                  />
                  <span className={!loc.enabled ? 'line-through decoration-zinc-500' : ''}>
                    {loc.name}
                  </span>

                  {/* Inbox count badge */}
                  <span
                    title={`${loc.inbox_count} Inbox job(s)`}
                    className={`rounded-full px-1.5 py-0.5 text-[11px] font-semibold tabular-nums ${
                      isSelected
                        ? 'bg-sky-500/20 text-sky-300'
                        : 'bg-zinc-800/90 text-zinc-400'
                    }`}
                  >
                    {loc.inbox_count ?? 0}
                  </span>
                </button>

                {/* One-click Active / Paused toggle (sibling button, not nested inside role="tab") */}
                <button
                  type="button"
                  disabled={isToggling}
                  aria-label={`${loc.enabled ? 'Pause' : 'Enable'} scraping for ${loc.name}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    onToggleEnabled(loc);
                  }}
                  title={
                    loc.enabled
                      ? 'Active — click to pause scraping for this location'
                      : 'Paused — click to enable scraping for this location'
                  }
                  className={`inline-flex items-center gap-1 rounded-full border px-1.5 py-0.5 text-[10px] font-semibold tracking-wide transition-colors cursor-pointer ${
                    loc.enabled
                      ? 'border-emerald-500/35 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25'
                      : 'border-zinc-700 bg-zinc-900 text-zinc-400 hover:border-zinc-600 hover:text-zinc-200'
                  } ${isToggling ? 'opacity-50' : ''}`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${
                      loc.enabled ? 'bg-emerald-400' : 'bg-zinc-400'
                    }`}
                  />
                  <span>{loc.enabled ? 'Active' : 'Paused'}</span>
                </button>
              </div>
            );
          })}

          {/* + Add Location */}
          <button
            type="button"
            onClick={onOpenAddModal}
            className="inline-flex items-center gap-1 rounded-lg border border-dashed border-zinc-700/80 px-2.5 py-1.5 text-xs font-medium text-zinc-400 hover:border-sky-500/60 hover:bg-sky-500/10 hover:text-sky-300 transition-colors cursor-pointer ml-1"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>Add Location</span>
          </button>
        </div>

        {/* Utility Views: Analytics, Archive & Ignored, Settings & Resume */}
        <div className="flex items-center gap-1 py-2 pl-3 border-l border-zinc-800/80 shrink-0">
          <button
            type="button"
            onClick={() => onSelectTab('analytics')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-all cursor-pointer ${
              activeTab === 'analytics'
                ? 'bg-zinc-800/95 text-zinc-100 shadow-sm ring-1 ring-zinc-700'
                : 'text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200'
            }`}
          >
            <BarChart3 className="h-3.5 w-3.5 text-sky-400/90" />
            <span>Analytics</span>
          </button>

          <button
            type="button"
            onClick={() => onSelectTab('archive')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-all cursor-pointer ${
              activeTab === 'archive'
                ? 'bg-zinc-800/95 text-zinc-100 shadow-sm ring-1 ring-zinc-700'
                : 'text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200'
            }`}
          >
            <Archive className="h-3.5 w-3.5 text-amber-400/90" />
            <span>Archive &amp; Ignored</span>
            {typeof archivedCount === 'number' && archivedCount > 0 && (
              <span className="rounded-full bg-zinc-800 px-1.5 text-[11px] font-semibold text-zinc-400 tabular-nums">
                {archivedCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => onSelectTab('settings')}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-all cursor-pointer ${
              activeTab === 'settings'
                ? 'bg-zinc-800/95 text-zinc-100 shadow-sm ring-1 ring-zinc-700'
                : 'text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200'
            }`}
          >
            <Settings className="h-3.5 w-3.5 text-zinc-400" />
            <span>Settings &amp; Resume</span>
          </button>
        </div>
      </div>

      {/* Compact Selected Location Details Sub-Header */}
      {selectedLocation && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-zinc-800/60 bg-zinc-900/40 px-4 py-2 text-xs lg:px-6">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <span className="font-medium text-zinc-300">Search Terms:</span>
            <div className="flex flex-wrap items-center gap-1">
              {(selectedLocation.search_terms || []).map((term, idx) => (
                <span
                  key={`${term}-${idx}`}
                  className="rounded border border-zinc-800 bg-zinc-900 px-1.5 py-0.5 text-[11px] text-zinc-300"
                >
                  {term}
                </span>
              ))}
            </div>

            {selectedLocation.builtin_slug && (
              <span className="inline-flex items-center gap-1 rounded border border-zinc-800 bg-zinc-900 px-2 py-0.5 text-[11px] text-sky-300">
                <Globe className="h-3 w-3 text-sky-400" />
                {selectedLocation.builtin_slug}
              </span>
            )}

            {selectedLocation.location_notes && (
              <span
                className="text-zinc-400 truncate max-w-md lg:max-w-xl"
                title={selectedLocation.location_notes}
              >
                <span className="text-zinc-600 mx-1">·</span>
                {selectedLocation.location_notes}
              </span>
            )}
          </div>

          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={() => onEditLocation(selectedLocation)}
              className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] font-medium text-zinc-300 hover:border-zinc-700 hover:bg-zinc-800 transition-colors cursor-pointer"
            >
              <Pencil className="h-3 w-3" />
              <span>Edit Location</span>
            </button>

            {confirmDeleteId === selectedLocation.id ? (
              <div className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/10 px-2 py-0.5">
                <span className="text-[11px] text-rose-300">Delete &amp; its jobs?</span>
                <button
                  type="button"
                  disabled={isDeleting}
                  onClick={() => handleConfirmDelete(selectedLocation.id)}
                  className="rounded bg-rose-600 px-1.5 py-0.5 text-[11px] font-semibold text-white hover:bg-rose-500 disabled:opacity-50 cursor-pointer"
                >
                  {isDeleting ? '…' : 'Confirm'}
                </button>
                <button
                  type="button"
                  disabled={isDeleting}
                  onClick={() => setConfirmDeleteId(null)}
                  className="rounded px-1 py-0.5 text-[11px] text-zinc-400 hover:text-zinc-200 cursor-pointer"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmDeleteId(selectedLocation.id)}
                className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] font-medium text-zinc-400 hover:border-rose-500/40 hover:bg-rose-500/10 hover:text-rose-300 transition-colors cursor-pointer"
              >
                <Trash2 className="h-3 w-3" />
                <span>Delete</span>
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
