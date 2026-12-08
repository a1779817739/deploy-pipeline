/** Display formatters used by the panel UI. No browser-only work happens on import. */

import {
  ACTION_LABELS,
  JOB_STATE_LABELS,
  PROJECT_STATE_LABELS,
} from './constants';

export { ACTION_LABELS, JOB_STATE_LABELS, PROJECT_STATE_LABELS } from './constants';

export type TimeInput = string | number | Date | null | undefined;

/**
 * Parse the backend's local "YYYY-MM-DD HH:MM:SS" timestamps as browser-local
 * time. ISO timestamps with Z/offset keep their normal Date semantics.
 */
export function parsePanelTime(value: TimeInput): Date | null {
  if (value === null || value === undefined || value === '') return null;
  if (value instanceof Date) {
    return Number.isNaN(value.getTime()) ? null : new Date(value.getTime());
  }
  if (typeof value === 'number') {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  const text = value.trim();
  if (!text) return null;

  const localDateTime = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})$/.exec(text);
  if (localDateTime) {
    const [, year, month, day, hour, minute, second] = localDateTime;
    const date = new Date(
      Number(year),
      Number(month) - 1,
      Number(day),
      Number(hour),
      Number(minute),
      Number(second),
    );
    return Number.isNaN(date.getTime()) ? null : date;
  }

  const localDate = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text);
  if (localDate) {
    const [, year, month, day] = localDate;
    const date = new Date(Number(year), Number(month) - 1, Number(day));
    return Number.isNaN(date.getTime()) ? null : date;
  }

  const date = new Date(text.replace(' ', 'T'));
  return Number.isNaN(date.getTime()) ? null : date;
}

function pad(value: number): string {
  return String(value).padStart(2, '0');
}

/** Relative time such as “刚刚”, “5 分钟前”, or a date for older records. */
export function formatRelativeTime(value: TimeInput, now: number = Date.now()): string {
  const date = parsePanelTime(value);
  if (!date) return '—';

  const diff = (now - date.getTime()) / 1000;
  if (diff < 45) return '刚刚';
  if (diff < 3600) return `${Math.round(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.round(diff / 3600)} 小时前`;
  if (diff < 86400 * 30) return `${Math.round(diff / 86400)} 天前`;
  return date.toLocaleDateString('zh-CN');
}

/** Deterministic local date/time: YYYY-MM-DD HH:mm:ss. */
export function formatDateTime(value: TimeInput): string {
  const date = parsePanelTime(value);
  if (!date) return '—';
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  );
}

export function formatDate(value: TimeInput): string {
  const date = parsePanelTime(value);
  if (!date) return '—';
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

/** Human-readable binary file size (B, KB, MB, GB, TB). */
export function formatFileSize(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) {
    return '—';
  }
  if (bytes === 0) return '0 B';

  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  const exponent = Math.min(
    Math.floor(Math.log(bytes) / Math.log(1024)),
    units.length - 1,
  );
  if (exponent <= 0) return `${Math.round(bytes)} B`;
  return `${(bytes / 1024 ** exponent).toFixed(1)} ${units[exponent]}`;
}

/** Keep normal panel versions intact, shortening only unusually long values. */
export function shortVersion(
  version: string | null | undefined,
  maxLength: number = 28,
): string {
  const value = (version ?? '').trim();
  if (!value || value === '-') return '';
  if (value.length <= maxLength) return value;

  const suffixLength = Math.max(4, Math.min(8, Math.floor(maxLength / 2)));
  const prefixLength = Math.max(1, maxLength - suffixLength - 1);
  return `${value.slice(0, prefixLength)}…${value.slice(-suffixLength)}`;
}

export function shortCommit(
  commit: string | null | undefined,
  maxLength: number = 8,
): string {
  const value = (commit ?? '').trim();
  if (!value || value === '-') return '';
  return value.length > maxLength ? value.slice(0, maxLength) : value;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) {
    return '—';
  }
  return `${seconds.toFixed(1)} 秒`;
}

export function actionLabel(action: string | null | undefined): string {
  if (!action) return '—';
  return ACTION_LABELS[action as keyof typeof ACTION_LABELS] ?? action;
}

export function projectStatusLabel(state: string | null | undefined): string {
  if (!state) return '未知';
  return PROJECT_STATE_LABELS[state as keyof typeof PROJECT_STATE_LABELS] ?? state;
}

export function jobStateLabel(state: string | null | undefined): string {
  if (!state) return '未知';
  return JOB_STATE_LABELS[state as keyof typeof JOB_STATE_LABELS] ?? state;
}

/** Accepts both project states and job states for badges that share one formatter. */
export function statusLabel(status: string | null | undefined): string {
  if (!status) return '未知';
  return (
    PROJECT_STATE_LABELS[status as keyof typeof PROJECT_STATE_LABELS] ??
    JOB_STATE_LABELS[status as keyof typeof JOB_STATE_LABELS] ??
    (status === 'error' ? '查询失败' : status)
  );
}

// Concise aliases for call sites that prefer the older naming style.
export const relTime = formatRelativeTime;
export const dateTime = formatDateTime;
export const formatBytes = formatFileSize;
export const formatVersionShort = shortVersion;
