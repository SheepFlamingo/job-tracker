import { AGING_DAYS_THRESHOLD, DEFAULT_FOLLOWUP_DAYS } from '../constants';

const MS_PER_DAY = 1000 * 60 * 60 * 24;

export function getDaysElapsed(isoString) {
  if (!isoString) return 0;
  const ts = Date.parse(isoString);
  if (Number.isNaN(ts)) return 0;
  const diff = Date.now() - ts;
  return Math.max(0, Math.floor(diff / MS_PER_DAY));
}

export function isJobAging(job) {
  if (!job || job.status !== 'Inbox') return false;
  return getDaysElapsed(job.last_activity_at) >= AGING_DAYS_THRESHOLD;
}

export function needsFollowUp(job, followupDays = DEFAULT_FOLLOWUP_DAYS) {
  if (!job || (job.status !== 'Applied' && job.status !== 'Waiting')) {
    return false;
  }
  const threshold = Math.max(1, Number(followupDays) || DEFAULT_FOLLOWUP_DAYS);
  return getDaysElapsed(job.last_activity_at) >= threshold;
}

function parseTimestamp(value) {
  if (!value) return 0;
  const ts = Date.parse(value);
  return Number.isNaN(ts) ? 0 : ts;
}

export function sortColumnJobs(columnId, jobs, sortBy = 'score') {
  const list = [...jobs];
  return list.sort((a, b) => {
    if (columnId === 'Inbox') {
      const aAging = isJobAging(a) ? 1 : 0;
      const bAging = isJobAging(b) ? 1 : 0;
      if (aAging !== bAging) return aAging - bAging; // Fresh first, Aging at bottom
    }

    if (sortBy === 'posted') {
      const postedA = parseTimestamp(a.posted_at) || parseTimestamp(a.created_at);
      const postedB = parseTimestamp(b.posted_at) || parseTimestamp(b.created_at);
      if (postedB !== postedA) return postedB - postedA;
      const createdDiff = parseTimestamp(b.created_at) - parseTimestamp(a.created_at);
      if (createdDiff !== 0) return createdDiff;
      return (b.confidence_score ?? 0) - (a.confidence_score ?? 0);
    }

    if (sortBy === 'activity') {
      const actA = parseTimestamp(a.last_activity_at || a.created_at);
      const actB = parseTimestamp(b.last_activity_at || b.created_at);
      if (actB !== actA) return actB - actA;
      return (b.confidence_score ?? 0) - (a.confidence_score ?? 0);
    }

    // Default: 'score'
    if (b.confidence_score !== a.confidence_score) {
      return (b.confidence_score ?? 0) - (a.confidence_score ?? 0);
    }
    if (columnId === 'Inbox') {
      return parseTimestamp(b.created_at) - parseTimestamp(a.created_at);
    }
    return (
      parseTimestamp(b.last_activity_at || b.created_at) -
      parseTimestamp(a.last_activity_at || a.created_at)
    );
  });
}

export function formatRelativeTime(isoString) {
  if (!isoString) return '—';
  const ts = Date.parse(isoString);
  if (Number.isNaN(ts)) return isoString;
  const diffSec = Math.floor((Date.now() - ts) / 1000);
  if (diffSec < 60) return 'just now';
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.floor(diffHr / 24);
  if (diffDay < 30) return `${diffDay}d ago`;
  return new Date(ts).toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
  });
}

export function formatShortDate(isoString) {
  if (!isoString) return null;
  const ts = Date.parse(isoString);
  if (Number.isNaN(ts)) return isoString;
  const diffDays = Math.floor((Date.now() - ts) / MS_PER_DAY);
  if (diffDays === 0) return 'Today';
  if (diffDays === 1) return '1d ago';
  if (diffDays > 1 && diffDays < 14) return `${diffDays}d ago`;
  return new Date(ts).toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
  });
}

export function formatFullDateTime(isoString) {
  if (!isoString) return '—';
  const ts = Date.parse(isoString);
  if (Number.isNaN(ts)) return isoString;
  return new Date(ts).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

export function isSafeHttpUrl(url) {
  if (!url || typeof url !== 'string') return false;
  try {
    const parsed = new URL(url.trim());
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

export function getScoreStyle(score) {
  if (score >= 90) {
    return { badge: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35' };
  }
  if (score >= 82) {
    return { badge: 'bg-sky-500/15 text-sky-300 border-sky-500/35' };
  }
  if (score >= 70) {
    return { badge: 'bg-amber-500/15 text-amber-300 border-amber-500/35' };
  }
  return { badge: 'bg-rose-500/15 text-rose-300 border-rose-500/35' };
}

export function getWorkModeStyle(mode) {
  switch (mode) {
    case 'Remote':
      return 'bg-teal-500/15 text-teal-300 border-teal-500/30';
    case 'Hybrid':
      return 'bg-violet-500/15 text-violet-300 border-violet-500/30';
    case 'Onsite':
      return 'bg-orange-500/15 text-orange-300 border-orange-500/30';
    default:
      return 'bg-zinc-800/80 text-zinc-400 border-zinc-700/70';
  }
}

export function formatSourceBoard(board) {
  if (!board) return 'Unknown';
  const lower = board.toLowerCase().trim();
  const map = {
    linkedin: 'LinkedIn',
    indeed: 'Indeed',
    glassdoor: 'Glassdoor',
    zip_recruiter: 'ZipRecruiter',
    ziprecruiter: 'ZipRecruiter',
    builtin: 'BuiltIn',
    google: 'Google Jobs',
    dice: 'Dice',
    wellfound: 'Wellfound',
    clearancejobs: 'ClearanceJobs',
    greenhouse: 'Greenhouse',
    lever: 'Lever',
    ashby: 'Ashby',
    smartrecruiters: 'SmartRecruiters',
    remotive: 'Remotive',
    usajobs: 'USAJOBS',
    manual: 'Manual',
  };
  if (map[lower]) return map[lower];
  if (lower.includes('builtin')) return 'BuiltIn';
  return board.charAt(0).toUpperCase() + board.slice(1);
}
