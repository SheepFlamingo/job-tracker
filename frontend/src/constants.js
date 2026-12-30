export const KANBAN_COLUMNS = [
  {
    id: 'Inbox',
    label: 'Inbox / To Apply',
    dotClass: 'bg-sky-400',
    ringClass: 'ring-sky-500/40 border-sky-500/50 bg-sky-500/[0.04]',
    badgeClass: 'bg-sky-500/15 text-sky-300 border-sky-500/25',
  },
  {
    id: 'Applied',
    label: 'Applied',
    dotClass: 'bg-indigo-400',
    ringClass: 'ring-indigo-500/40 border-indigo-500/50 bg-indigo-500/[0.04]',
    badgeClass: 'bg-indigo-500/15 text-indigo-300 border-indigo-500/25',
  },
  {
    id: 'Waiting',
    label: 'Waiting / Follow-Up',
    dotClass: 'bg-amber-400',
    ringClass: 'ring-amber-500/40 border-amber-500/50 bg-amber-500/[0.04]',
    badgeClass: 'bg-amber-500/15 text-amber-300 border-amber-500/25',
  },
  {
    id: 'Interview',
    label: 'Interview',
    dotClass: 'bg-violet-400',
    ringClass: 'ring-violet-500/40 border-violet-500/50 bg-violet-500/[0.04]',
    badgeClass: 'bg-violet-500/15 text-violet-300 border-violet-500/25',
  },
  {
    id: 'Offer',
    label: 'Offer',
    dotClass: 'bg-emerald-400',
    ringClass: 'ring-emerald-500/40 border-emerald-500/50 bg-emerald-500/[0.04]',
    badgeClass: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/25',
  },
  {
    id: 'Rejected',
    label: 'Rejected',
    dotClass: 'bg-rose-400',
    ringClass: 'ring-rose-500/40 border-rose-500/50 bg-rose-500/[0.04]',
    badgeClass: 'bg-rose-500/15 text-rose-300 border-rose-500/25',
  },
];

export const ACTIVE_STATUSES = KANBAN_COLUMNS.map((c) => c.id);

export const ALL_STATUSES = [
  'Inbox',
  'Applied',
  'Waiting',
  'Interview',
  'Offer',
  'Rejected',
  'Ignored',
  'Archived',
];

export const STATUS_LABELS = {
  Inbox: 'Inbox / To Apply',
  Applied: 'Applied',
  Waiting: 'Waiting / Follow-Up',
  Interview: 'Interview',
  Offer: 'Offer',
  Rejected: 'Rejected',
  Ignored: 'Ignored',
  Archived: 'Archived',
};

export const AGING_DAYS_THRESHOLD = 7;

export const DEFAULT_FOLLOWUP_DAYS = 7;

export const SCRAPE_SOURCES = [
  {
    id: 'jobspy',
    label: 'JobSpy',
    description: 'Indeed, Glassdoor, LinkedIn, ZipRecruiter',
  },
  {
    id: 'builtin',
    label: 'Built In',
    description: 'Regional Built In boards',
  },
  {
    id: 'watchlists',
    label: 'Watchlists',
    description: 'Greenhouse, Lever, Ashby & SmartRecruiters',
  },
  {
    id: 'remotive',
    label: 'Remotive',
    description: 'Free remote-only public JSON API',
  },
  {
    id: 'usajobs',
    label: 'USAJOBS',
    description: 'Opt-in federal API (requires .env keys)',
  },
];

export const CLEARANCE_OPTIONS = [
  'None',
  'Public Trust',
  'Secret',
  'Top Secret',
  'TS/SCI',
];

export const LOOKBACK_PRESETS = [
  { label: '24h', hours: 24 },
  { label: '48h', hours: 48 },
  { label: '72h', hours: 72 },
  { label: '7d', hours: 168 },
];
