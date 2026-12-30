async function request(path, options = {}) {
  const { body, headers = {}, ...rest } = options;
  const isFormData = body instanceof FormData;

  const res = await fetch(path, {
    ...rest,
    headers: isFormData
      ? headers
      : {
          'Content-Type': 'application/json',
          ...headers,
        },
    body: body === undefined ? undefined : isFormData ? body : JSON.stringify(body),
  });

  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const errData = await res.json();
      if (typeof errData?.detail === 'string') {
        message = errData.detail;
      } else if (Array.isArray(errData?.detail)) {
        message = errData.detail
          .map((item) => item?.msg || JSON.stringify(item))
          .join('; ');
      } else if (errData?.message) {
        message = errData.message;
      }
    } catch {
      const text = await res.text().catch(() => '');
      if (text) message = text;
    }
    const err = new Error(message);
    err.status = res.status;
    throw err;
  }

  if (res.status === 204) return null;
  return res.json();
}

export const api = {
  // Health
  getHealth: () => request('/api/health'),

  // Locations
  getLocations: (enabled) => {
    const params = new URLSearchParams();
    if (enabled !== undefined && enabled !== null) {
      params.set('enabled', String(Boolean(enabled)));
    }
    const qs = params.toString();
    return request(`/api/locations${qs ? `?${qs}` : ''}`);
  },
  createLocation: (payload) =>
    request('/api/locations', { method: 'POST', body: payload }),
  updateLocation: (id, payload) =>
    request(`/api/locations/${id}`, { method: 'PATCH', body: payload }),
  deleteLocation: (id) =>
    request(`/api/locations/${id}`, { method: 'DELETE' }),

  // Jobs
  getJobs: ({ location_id, include_archived, status } = {}) => {
    const params = new URLSearchParams();
    if (location_id !== undefined && location_id !== null) {
      params.set('location_id', String(location_id));
    }
    if (include_archived !== undefined) {
      params.set('include_archived', String(Boolean(include_archived)));
    }
    if (status) {
      params.set('status', status);
    }
    const qs = params.toString();
    return request(`/api/jobs${qs ? `?${qs}` : ''}`);
  },
  updateJob: (id, payload) =>
    request(`/api/jobs/${id}`, { method: 'PATCH', body: payload }),
  createManualJob: (payload) =>
    request('/api/jobs/manual', { method: 'POST', body: payload }),
  bulkUpdateJobStatus: (job_ids, status) =>
    request('/api/jobs/bulk-status', {
      method: 'POST',
      body: { job_ids, status },
    }),

  // Config
  getConfig: () => request('/api/config'),
  updateConfig: (payload) =>
    request('/api/config', { method: 'PUT', body: payload }),

  // Resume
  getResume: () => request('/api/resume'),
  updateResume: (payload) =>
    request('/api/resume', { method: 'PUT', body: payload }),
  uploadResume: (file) => {
    const formData = new FormData();
    formData.append('file', file);
    return request('/api/resume/upload', { method: 'POST', body: formData });
  },

  // Scrape Runs & In-UI Scrape Trigger
  getRuns: (limit = 20) => request(`/api/runs?limit=${encodeURIComponent(limit)}`),
  startScrape: (payload = {}) =>
    request('/api/scrape/start', { method: 'POST', body: payload }),
  stopScrape: () => request('/api/scrape/stop', { method: 'POST' }),
  getScrapeStatus: () => request('/api/scrape/status'),
  testWebhook: (webhook_url = null) =>
    request('/api/webhook/test', { method: 'POST', body: { webhook_url } }),

  // Analytics
  getAnalytics: ({ location_id, days } = {}) => {
    const params = new URLSearchParams();
    if (location_id !== undefined && location_id !== null) {
      params.set('location_id', String(location_id));
    }
    if (days !== undefined && days !== null) {
      params.set('days', String(days));
    }
    const qs = params.toString();
    return request(`/api/analytics${qs ? `?${qs}` : ''}`);
  },

  // Export
  getExportUrl: ({ format = 'csv', location_id, include_archived = false } = {}) => {
    const params = new URLSearchParams();
    params.set('format', format || 'csv');
    if (location_id !== undefined && location_id !== null) {
      params.set('location_id', String(location_id));
    }
    if (include_archived) {
      params.set('include_archived', 'true');
    }
    return `/api/jobs/export?${params.toString()}`;
  },
};
