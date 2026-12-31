import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Info,
  Sparkles,
  X,
} from 'lucide-react';
import { api } from './api';
import {
  ACTIVE_STATUSES,
  DEFAULT_FOLLOWUP_DAYS,
  LOOKBACK_PRESETS,
  SCRAPE_SOURCES,
} from './constants';
import StatusBar from './components/StatusBar';
import LocationTabs from './components/LocationTabs';
import KanbanBoard from './components/KanbanBoard';

const JobDrawer = lazy(() => import('./components/JobDrawer'));
const ArchiveView = lazy(() => import('./components/ArchiveView'));
const AnalyticsView = lazy(() => import('./components/AnalyticsView'));
const SettingsView = lazy(() => import('./components/SettingsView'));
const AddLocationModal = lazy(() => import('./components/AddLocationModal'));
const AddJobModal = lazy(() => import('./components/AddJobModal'));

const PRESET_HOURS = LOOKBACK_PRESETS.map((p) => p.hours);
const ALL_SOURCE_IDS = SCRAPE_SOURCES.map((s) => s.id);

export default function App() {
  const [locations, setLocations] = useState([]);
  const [runs, setRuns] = useState([]);
  const [jobs, setJobs] = useState([]);
  const [activeTab, setActiveTab] = useState('all'); // 'all' | locationId(number) | 'analytics' | 'archive' | 'settings'

  const [config, setConfig] = useState(null);
  const [resume, setResume] = useState(null);
  const [onboardingDismissed, setOnboardingDismissed] = useState(false);

  const [scrapeStatus, setScrapeStatus] = useState(null);
  const [isStartingScrape, setIsStartingScrape] = useState(false);
  const [isStoppingScrape, setIsStoppingScrape] = useState(false);
  const [lookbackHours, setLookbackHours] = useState(48);
  const [selectedSources, setSelectedSources] = useState(null); // null = use config defaults
  const [showFailedScrapeBanner, setShowFailedScrapeBanner] = useState(false);

  const [jobsLoading, setJobsLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [togglingLocationId, setTogglingLocationId] = useState(null);

  const [selectedJob, setSelectedJob] = useState(null);
  const [locationModalOpen, setLocationModalOpen] = useState(false);
  const [editingLocation, setEditingLocation] = useState(null);
  const [addJobModalOpen, setAddJobModalOpen] = useState(false);

  const [analyticsRefreshKey, setAnalyticsRefreshKey] = useState(0);
  const [archiveRefreshKey, setArchiveRefreshKey] = useState(0);
  const [archivedCount, setArchivedCount] = useState(null);

  const [toast, setToast] = useState(null); // { type: 'ok'|'err'|'info', message: string }

  const activeTabRef = useRef(activeTab);
  const wasRunningRef = useRef(false);
  const userChangedLookbackRef = useRef(false);

  useEffect(() => {
    activeTabRef.current = activeTab;
  }, [activeTab]);

  const showToast = useCallback((type, message) => {
    setToast({ type, message });
  }, []);

  useEffect(() => {
    if (!toast) return;
    const duration = toast.type === 'err' ? 5500 : 3500;
    const timer = window.setTimeout(() => setToast(null), duration);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const activeLocation = useMemo(() => {
    if (typeof activeTab !== 'number') return null;
    return locations.find((l) => l.id === activeTab) || null;
  }, [activeTab, locations]);

  const defaultSources = useMemo(() => {
    const raw = config?.enabled_sources;
    if (!raw || typeof raw !== 'object') return ALL_SOURCE_IDS;
    return ALL_SOURCE_IDS.filter((id) => raw[id] !== false);
  }, [config?.enabled_sources]);

  const handleToggleSource = useCallback(
    (sourceId) => {
      setSelectedSources((prev) => {
        const base = Array.isArray(prev) ? prev : defaultSources;
        const nextSet = new Set(base);
        if (nextSet.has(sourceId)) {
          nextSet.delete(sourceId);
        } else {
          nextSet.add(sourceId);
        }
        const nextOrdered = ALL_SOURCE_IDS.filter((id) => nextSet.has(id));
        const matchesDefault =
          nextOrdered.length === defaultSources.length &&
          nextOrdered.every((id, idx) => id === defaultSources[idx]);
        return matchesDefault ? null : nextOrdered;
      });
    },
    [defaultSources]
  );

  const handleResetSources = useCallback(() => {
    setSelectedSources(null);
  }, []);

  const handleMoveJobCb = useCallback(
    (job, status) => {
      handleUpdateJobStatus(job, status).catch(() => {});
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  );

  const handleIgnoreJobCb = useCallback(
    (job) => {
      handleUpdateJobStatus(job, 'Ignored').catch(() => {});
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  );

  const fetchLocationsAndRuns = useCallback(async () => {
    const [locs, latestRuns] = await Promise.all([
      api.getLocations(),
      api.getRuns(20),
    ]);
    setLocations(locs);
    setRuns(latestRuns);
    return locs;
  }, []);

  const fetchBoardJobs = useCallback(async (tab) => {
    if (tab === 'analytics' || tab === 'archive' || tab === 'settings') return;
    setJobsLoading(true);
    try {
      const params =
        typeof tab === 'number' ? { location_id: tab } : {};
      const data = await api.getJobs(params);
      setJobs(data);
    } catch (err) {
      showToast('err', err?.message || 'Failed to load jobs.');
    } finally {
      setJobsLoading(false);
    }
  }, [showToast]);

  const handleScrapeFinished = useCallback(
    async (status) => {
      try {
        await fetchLocationsAndRuns();
        setAnalyticsRefreshKey((k) => k + 1);
        const currentTab = activeTabRef.current;
        if (currentTab === 'all' || typeof currentTab === 'number') {
          await fetchBoardJobs(currentTab);
        } else if (currentTab === 'archive') {
          setArchiveRefreshKey((k) => k + 1);
        }
      } catch {
        // Still display completion toast even if refresh hits a transient error
      }

      if (status?.cancelled) {
        setShowFailedScrapeBanner(false);
        showToast('info', 'Scrape cancelled');
      } else if (status?.exit_code === 0) {
        setShowFailedScrapeBanner(false);
        const lastLine = String(status?.last_line || '');
        if (/no target roles|no enabled locations/i.test(lastLine)) {
          showToast('err', lastLine);
        } else {
          showToast('ok', 'Scrape finished');
        }
      } else {
        setShowFailedScrapeBanner(true);
        const codeLabel =
          status?.exit_code !== null && status?.exit_code !== undefined
            ? `exit code ${status.exit_code}`
            : 'unexpected error';
        showToast('err', `Scrape failed (${codeLabel})`);
      }
    },
    [fetchLocationsAndRuns, fetchBoardJobs, showToast]
  );

  // Initial load: locations, runs, config, resume, and active scrape status
  useEffect(() => {
    let cancelled = false;

    fetchLocationsAndRuns().catch((err) => {
      if (!cancelled) {
        showToast('err', err?.message || 'Unable to reach backend API.');
      }
    });

    Promise.all([api.getConfig(), api.getResume()])
      .then(([cfg, res]) => {
        if (cancelled) return;
        setConfig(cfg);
        setResume(res);
        if (
          !userChangedLookbackRef.current &&
          PRESET_HOURS.includes(Number(cfg?.lookback_hours))
        ) {
          setLookbackHours(Number(cfg.lookback_hours));
        }
      })
      .catch(() => {
        // Non-blocking startup metadata load
      });

    api
      .getScrapeStatus()
      .then((status) => {
        if (cancelled) return;
        setScrapeStatus(status);
        if (status?.running) {
          wasRunningRef.current = true;
        }
      })
      .catch(() => {
        // Non-blocking initial scrape status check
      });

    return () => {
      cancelled = true;
    };
  }, [fetchLocationsAndRuns, showToast]);

  // Poll GET /api/scrape/status every 2.5s while a scrape is running
  const isScraping = Boolean(scrapeStatus?.running);

  useEffect(() => {
    if (!isScraping) return;

    let cancelled = false;
    let pollInFlight = false;

    const poll = async () => {
      if (cancelled || pollInFlight || document.hidden) return;
      pollInFlight = true;
      try {
        const status = await api.getScrapeStatus();
        if (cancelled) return;
        setScrapeStatus((prev) => {
          if (
            prev &&
            prev.running === status?.running &&
            prev.cancelled === status?.cancelled &&
            prev.exit_code === status?.exit_code &&
            prev.last_line === status?.last_line &&
            (prev.logs?.length ?? 0) === (status?.logs?.length ?? 0)
          ) {
            return prev;
          }
          return status;
        });
        if (!status?.running && wasRunningRef.current) {
          wasRunningRef.current = false;
          await handleScrapeFinished(status);
        }
      } catch {
        // Ignore transient polling errors and retry next interval
      } finally {
        pollInFlight = false;
      }
    };

    const handleVisibility = () => {
      if (!document.hidden) poll();
    };
    const intervalId = window.setInterval(poll, 2500);
    document.addEventListener('visibilitychange', handleVisibility);
    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
      document.removeEventListener('visibilitychange', handleVisibility);
    };
  }, [isScraping, handleScrapeFinished]);

  // Load jobs when switching active location tab
  useEffect(() => {
    if (activeTab === 'all' || typeof activeTab === 'number') {
      fetchBoardJobs(activeTab);
    }
  }, [activeTab, fetchBoardJobs]);

  // In-UI Run Scrape trigger
  const handleStartScrape = async () => {
    if (
      config &&
      (!Array.isArray(config.target_roles) || config.target_roles.length === 0)
    ) {
      setActiveTab('settings');
      showToast(
        'err',
        'Add at least one Target Role in Settings & Resume before running a scrape.'
      );
      return;
    }

    const activeSources = Array.isArray(selectedSources)
      ? selectedSources
      : defaultSources;
    if (activeSources.length === 0) {
      showToast('err', 'Select at least one job board source before running a scrape.');
      return;
    }

    setIsStartingScrape(true);
    setShowFailedScrapeBanner(false);
    try {
      const payload = {
        hours: lookbackHours,
        location: activeLocation?.name ?? null,
      };
      if (Array.isArray(selectedSources)) {
        payload.sources = selectedSources;
      }
      const status = await api.startScrape(payload);
      setScrapeStatus(status);
      if (status?.running) {
        wasRunningRef.current = true;
      } else if (
        status &&
        (status.cancelled ||
          (status.exit_code !== null && status.exit_code !== undefined))
      ) {
        await handleScrapeFinished(status);
      }
    } catch (err) {
      if (err?.status === 409) {
        showToast('err', 'A scrape is already running.');
        try {
          const current = await api.getScrapeStatus();
          setScrapeStatus(current);
          if (current?.running) {
            wasRunningRef.current = true;
          }
        } catch {
          // Ignore follow-up status fetch failure
        }
      } else {
        showToast('err', err?.message || 'Failed to start scrape.');
      }
    } finally {
      setIsStartingScrape(false);
    }
  };

  // In-UI Cancel Scrape trigger
  const handleStopScrape = async () => {
    setIsStoppingScrape(true);
    try {
      const status = await api.stopScrape();
      setScrapeStatus(status);
      wasRunningRef.current = false;
      setShowFailedScrapeBanner(false);
      await handleScrapeFinished({ ...status, cancelled: true });
    } catch (err) {
      if (err?.status === 409) {
        try {
          const current = await api.getScrapeStatus();
          setScrapeStatus(current);
          if (!current?.running) {
            wasRunningRef.current = false;
          }
        } catch {
          // Ignore status refresh failure
        }
        showToast('info', 'No active scrape is running.');
      } else {
        showToast('err', err?.message || 'Failed to cancel scrape.');
      }
    } finally {
      setIsStoppingScrape(false);
    }
  };

  const handleLookbackHoursChange = (hours) => {
    userChangedLookbackRef.current = true;
    setLookbackHours(hours);
  };

  // Global manual refresh
  const handleRefresh = async () => {
    setIsRefreshing(true);
    try {
      await fetchLocationsAndRuns();
      setAnalyticsRefreshKey((k) => k + 1);
      if (activeTab === 'all' || typeof activeTab === 'number') {
        await fetchBoardJobs(activeTab);
      } else if (activeTab === 'archive') {
        setArchiveRefreshKey((k) => k + 1);
      }
      showToast('ok', 'Data refreshed');
    } catch (err) {
      showToast('err', err?.message || 'Refresh failed.');
    } finally {
      setIsRefreshing(false);
    }
  };

  // Sync config/resume updates from SettingsView (immediately updates onboarding banner)
  const handleConfigOrResumeUpdated = useCallback(
    ({ config: nextConfig, resume: nextResume } = {}) => {
      if (nextConfig) {
        setConfig(nextConfig);
        if (
          !userChangedLookbackRef.current &&
          PRESET_HOURS.includes(Number(nextConfig.lookback_hours))
        ) {
          setLookbackHours(Number(nextConfig.lookback_hours));
        }
      }
      if (nextResume) {
        setResume(nextResume);
      }
    },
    []
  );

  const needsOnboarding = useMemo(() => {
    const templateResume = resume?.filename === 'resume_template.md';
    const emptyRoles = Boolean(
      config &&
        (!Array.isArray(config.target_roles) || config.target_roles.length === 0)
    );
    return templateResume || emptyRoles;
  }, [config, resume]);

  const showOnboardingBanner =
    !onboardingDismissed && activeTab !== 'settings' && needsOnboarding;

  // Helper to optimistically adjust a location's inbox_count
  const adjustLocationInboxCount = (locs, locationId, prevStatus, nextStatus) => {
    const wasInbox = prevStatus === 'Inbox';
    const isInbox = nextStatus === 'Inbox';
    if (wasInbox === isInbox) return locs;
    const delta = isInbox ? 1 : -1;
    return locs.map((loc) =>
      loc.id === locationId
        ? { ...loc, inbox_count: Math.max(0, (Number(loc.inbox_count) || 0) + delta) }
        : loc
    );
  };

  // Toggle location enabled/paused
  const handleToggleLocationEnabled = async (loc) => {
    const prevLocations = locations;
    const nextEnabled = !loc.enabled;
    setTogglingLocationId(loc.id);

    setLocations((prev) =>
      prev.map((item) =>
        item.id === loc.id ? { ...item, enabled: nextEnabled } : item
      )
    );

    try {
      const updated = await api.updateLocation(loc.id, { enabled: nextEnabled });
      setLocations((prev) =>
        prev.map((item) => (item.id === loc.id ? updated : item))
      );
      showToast(
        'ok',
        `${updated.name} ${updated.enabled ? 'activated' : 'paused'}`
      );
    } catch (err) {
      setLocations(prevLocations);
      showToast('err', err?.message || 'Failed to toggle location.');
    } finally {
      setTogglingLocationId(null);
    }
  };

  // Add or Edit Location
  const handleSaveLocation = async (payload, editId) => {
    if (editId) {
      const updated = await api.updateLocation(editId, payload);
      setLocations((prev) =>
        prev.map((item) => (item.id === editId ? updated : item))
      );
      showToast('ok', `Updated ${updated.name}`);
    } else {
      const created = await api.createLocation(payload);
      setLocations((prev) => [...prev, created]);
      setActiveTab(created.id);
      showToast('ok', `Created location "${created.name}"`);
    }
  };

  // Delete Location
  const handleDeleteLocation = async (locId) => {
    const target = locations.find((l) => l.id === locId);
    try {
      await api.deleteLocation(locId);
      setLocations((prev) => prev.filter((l) => l.id !== locId));
      if (activeTab === locId) {
        setActiveTab('all');
      }
      if (selectedJob?.location_id === locId) {
        setSelectedJob(null);
      }
      setAnalyticsRefreshKey((k) => k + 1);
      showToast('ok', `Deleted location "${target?.name || locId}"`);
    } catch (err) {
      showToast('err', err?.message || 'Failed to delete location.');
      throw err;
    }
  };

  // Update Job Status (Drag & Drop, Ignore, Restore, or Drawer Dropdown)
  const handleUpdateJobStatus = async (job, nextStatus) => {
    if (!job || job.status === nextStatus) return;

    const prevJobs = jobs;
    const prevLocations = locations;
    const prevSelected = selectedJob;
    const nowIso = new Date().toISOString();
    const isNowActive = ACTIVE_STATUSES.includes(nextStatus);
    const belongsInCurrentTab =
      activeTab === 'all' ||
      (typeof activeTab === 'number' && job.location_id === activeTab);

    // Optimistic update
    setLocations((prev) =>
      adjustLocationInboxCount(prev, job.location_id, job.status, nextStatus)
    );

    if (isNowActive) {
      if (belongsInCurrentTab) {
        setJobs((prev) => {
          const exists = prev.some((j) => j.id === job.id);
          if (exists) {
            return prev.map((j) =>
              j.id === job.id
                ? { ...j, status: nextStatus, last_activity_at: nowIso }
                : j
            );
          }
          return [{ ...job, status: nextStatus, last_activity_at: nowIso }, ...prev];
        });
      }
    } else {
      // Moved to Ignored or Archived -> remove from active board
      setJobs((prev) => prev.filter((j) => j.id !== job.id));
    }

    if (selectedJob?.id === job.id) {
      setSelectedJob((prev) =>
        prev ? { ...prev, status: nextStatus, last_activity_at: nowIso } : null
      );
    }

    try {
      const updated = await api.updateJob(job.id, { status: nextStatus });

      // Reconcile authoritative job data
      if (isNowActive && belongsInCurrentTab) {
        setJobs((prev) =>
          prev.map((j) => (j.id === updated.id ? updated : j))
        );
      }
      setSelectedJob((curr) => (curr?.id === updated.id ? updated : curr));
      setAnalyticsRefreshKey((k) => k + 1);

      if (
        nextStatus === 'Ignored' ||
        nextStatus === 'Archived' ||
        job.status === 'Ignored' ||
        job.status === 'Archived'
      ) {
        setArchiveRefreshKey((k) => k + 1);
      }

      if (nextStatus === 'Ignored') {
        showToast('ok', `Ignored "${job.title}"`);
      } else if (
        nextStatus === 'Inbox' &&
        (job.status === 'Archived' || job.status === 'Ignored')
      ) {
        showToast('ok', `Restored "${job.title}" to Inbox`);
      }
    } catch (err) {
      // Roll back optimistic state on error
      setJobs(prevJobs);
      setLocations(prevLocations);
      setSelectedJob(prevSelected);
      showToast('err', err?.message || 'Failed to update job status.');
      throw err;
    }
  };

  // Manual Add Job callback
  const handleJobCreated = useCallback(
    (createdJob) => {
      if (!createdJob) return;
      if (activeTab === 'all' || activeTab === createdJob.location_id) {
        setJobs((prev) => {
          if (prev.some((j) => j.id === createdJob.id)) return prev;
          return [createdJob, ...prev];
        });
      }
      setLocations((prev) =>
        prev.map((loc) =>
          loc.id === createdJob.location_id
            ? { ...loc, inbox_count: (Number(loc.inbox_count) || 0) + 1 }
            : loc
        )
      );
      setAnalyticsRefreshKey((k) => k + 1);
      showToast(
        'ok',
        `Added "${createdJob.title}" (AI score ${createdJob.confidence_score}%)`
      );
    },
    [activeTab, showToast]
  );

  // Bulk Update Job Status (Inbox multi-select)
  const handleBulkUpdateJobs = async (targetJobs, nextStatus) => {
    if (!Array.isArray(targetJobs) || targetJobs.length === 0) return;

    const ids = targetJobs.map((j) => j.id);
    const idSet = new Set(ids);
    const prevJobs = jobs;
    const prevLocations = locations;
    const prevSelected = selectedJob;
    const nowIso = new Date().toISOString();
    const isNowActive = ACTIVE_STATUSES.includes(nextStatus);

    // Optimistic update
    setLocations((prev) => {
      let next = prev;
      for (const job of targetJobs) {
        next = adjustLocationInboxCount(next, job.location_id, job.status, nextStatus);
      }
      return next;
    });

    if (isNowActive) {
      setJobs((prev) =>
        prev.map((j) =>
          idSet.has(j.id)
            ? { ...j, status: nextStatus, last_activity_at: nowIso }
            : j
        )
      );
    } else {
      setJobs((prev) => prev.filter((j) => !idSet.has(j.id)));
    }

    if (selectedJob && idSet.has(selectedJob.id)) {
      setSelectedJob((prev) =>
        prev ? { ...prev, status: nextStatus, last_activity_at: nowIso } : null
      );
    }

    try {
      const res = await api.bulkUpdateJobStatus(ids, nextStatus);
      const count = res?.updated_count ?? ids.length;
      setAnalyticsRefreshKey((k) => k + 1);
      if (
        nextStatus === 'Ignored' ||
        nextStatus === 'Archived' ||
        targetJobs.some((j) => j.status === 'Ignored' || j.status === 'Archived')
      ) {
        setArchiveRefreshKey((k) => k + 1);
      }
      const verb =
        nextStatus === 'Archived'
          ? 'Archived'
          : nextStatus === 'Ignored'
            ? 'Ignored'
            : `Updated`;
      showToast('ok', `${verb} ${count} ${count === 1 ? 'job' : 'jobs'}`);
    } catch (err) {
      setJobs(prevJobs);
      setLocations(prevLocations);
      setSelectedJob(prevSelected);
      showToast('err', err?.message || 'Failed to update selected jobs.');
      throw err;
    }
  };

  // Save Job Personal Notes
  const handleSaveJobNotes = async (job, userNotes) => {
    const updated = await api.updateJob(job.id, { user_notes: userNotes });
    setJobs((prev) => prev.map((j) => (j.id === updated.id ? updated : j)));
    setSelectedJob((curr) => (curr?.id === updated.id ? updated : curr));
    if (activeTab === 'archive') {
      setArchiveRefreshKey((k) => k + 1);
    }
    return updated;
  };

  return (
    <div className="min-h-screen flex flex-col bg-zinc-950 text-zinc-100">
      {/* Top Status Bar */}
      <StatusBar
        runs={runs}
        activeTab={activeTab}
        activeLocation={activeLocation}
        isRefreshing={isRefreshing}
        onRefresh={handleRefresh}
        scrapeStatus={scrapeStatus}
        isStartingScrape={isStartingScrape}
        isStoppingScrape={isStoppingScrape}
        lookbackHours={lookbackHours}
        onLookbackHoursChange={handleLookbackHoursChange}
        onStartScrape={handleStartScrape}
        onStopScrape={handleStopScrape}
        selectedSources={selectedSources}
        defaultSources={defaultSources}
        onToggleSource={handleToggleSource}
        onResetSources={handleResetSources}
        onOpenAddJob={() => setAddJobModalOpen(true)}
        showFailedScrapeBanner={showFailedScrapeBanner}
        onDismissFailedScrapeBanner={() => setShowFailedScrapeBanner(false)}
      />

      {/* Location Sub-Sheet Bar */}
      <LocationTabs
        locations={locations}
        activeTab={activeTab}
        onSelectTab={setActiveTab}
        onToggleEnabled={handleToggleLocationEnabled}
        onOpenAddModal={() => {
          setEditingLocation(null);
          setLocationModalOpen(true);
        }}
        onEditLocation={(loc) => {
          setEditingLocation(loc);
          setLocationModalOpen(true);
        }}
        onDeleteLocation={handleDeleteLocation}
        togglingLocationId={togglingLocationId}
        archivedCount={archivedCount}
      />

      {/* First-Run Onboarding Banner */}
      {showOnboardingBanner && (
        <div className="border-b border-sky-500/25 bg-gradient-to-r from-sky-500/[0.09] via-indigo-500/[0.07] to-sky-500/[0.09] px-4 py-2.5 lg:px-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2.5 min-w-0">
              <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-sky-500/35 bg-sky-500/15 text-sky-300">
                <Sparkles className="h-3.5 w-3.5" />
              </div>
              <p className="text-xs sm:text-[13px] text-zinc-200 leading-snug">
                Finish setup in 30 seconds: upload your resume and add your target roles in Settings &amp; Resume, then click Run Scrape.
              </p>
            </div>

            <div className="flex items-center gap-2 shrink-0">
              <button
                type="button"
                onClick={() => setActiveTab('settings')}
                className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-3 py-1.5 text-xs font-semibold text-zinc-950 hover:bg-sky-400 transition-colors cursor-pointer"
              >
                <span>Open Settings &amp; Resume</span>
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
              <button
                type="button"
                onClick={() => setOnboardingDismissed(true)}
                className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-800/80 hover:text-zinc-100 transition-colors cursor-pointer"
                aria-label="Dismiss setup banner"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Main Content Area */}
      <main className="flex-1 flex flex-col min-h-0">
        <Suspense
          fallback={
            <div className="flex-1 flex items-center justify-center py-16 text-xs text-zinc-400">
              Loading view…
            </div>
          }
        >
          {activeTab === 'analytics' ? (
            <AnalyticsView
              locations={locations}
              refreshKey={analyticsRefreshKey}
            />
          ) : activeTab === 'archive' ? (
            <ArchiveView
              refreshKey={archiveRefreshKey}
              onSelectJob={setSelectedJob}
              onRestoreJob={(job) => handleUpdateJobStatus(job, 'Inbox')}
              onCountChange={setArchivedCount}
            />
          ) : activeTab === 'settings' ? (
            <SettingsView
              onConfigOrResumeUpdated={handleConfigOrResumeUpdated}
            />
          ) : (
            <KanbanBoard
              jobs={jobs}
              loading={jobsLoading}
              followupDays={config?.followup_days ?? DEFAULT_FOLLOWUP_DAYS}
              onMoveJob={handleMoveJobCb}
              onSelectJob={setSelectedJob}
              onIgnoreJob={handleIgnoreJobCb}
              onBulkUpdateJobs={handleBulkUpdateJobs}
            />
          )}
        </Suspense>
      </main>

      {/* Slide-Over Job Detail Drawer */}
      {selectedJob && (
        <Suspense fallback={null}>
          <JobDrawer
            job={selectedJob}
            onClose={() => setSelectedJob(null)}
            onUpdateStatus={(job, status) => handleUpdateJobStatus(job, status)}
            onSaveNotes={handleSaveJobNotes}
          />
        </Suspense>
      )}

      {/* Add / Edit Location Modal */}
      {locationModalOpen && (
        <Suspense fallback={null}>
          <AddLocationModal
            isOpen={locationModalOpen}
            initialLocation={editingLocation}
            onClose={() => {
              setLocationModalOpen(false);
              setEditingLocation(null);
            }}
            onSave={handleSaveLocation}
          />
        </Suspense>
      )}

      {/* Manual Add Job Modal */}
      {addJobModalOpen && (
        <Suspense fallback={null}>
          <AddJobModal
            isOpen={addJobModalOpen}
            locations={locations}
            defaultLocationId={typeof activeTab === 'number' ? activeTab : null}
            onClose={() => setAddJobModalOpen(false)}
            onCreated={handleJobCreated}
          />
        </Suspense>
      )}

      {/* Toast Notification */}
      {toast && (
        <div
          className="fixed bottom-4 right-4 z-50 max-w-sm"
          role={toast.type === 'err' ? 'alert' : 'status'}
          aria-live={toast.type === 'err' ? 'assertive' : 'polite'}
        >
          <div
            className={`flex items-center gap-2.5 rounded-xl border px-3.5 py-2.5 text-xs font-medium shadow-xl backdrop-blur-md ${
              toast.type === 'ok'
                ? 'border-emerald-500/40 bg-zinc-900/95 text-emerald-300'
                : toast.type === 'info'
                  ? 'border-zinc-700 bg-zinc-900/95 text-zinc-200'
                  : 'border-rose-500/40 bg-zinc-900/95 text-rose-300'
            }`}
          >
            {toast.type === 'ok' ? (
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
            ) : toast.type === 'info' ? (
              <Info className="h-4 w-4 shrink-0 text-zinc-400" />
            ) : (
              <AlertCircle className="h-4 w-4 shrink-0 text-rose-400" />
            )}
            <span className="truncate">{toast.message}</span>
            <button
              type="button"
              onClick={() => setToast(null)}
              className="ml-1 rounded p-0.5 text-current/60 hover:text-current cursor-pointer"
              aria-label="Dismiss notification"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
