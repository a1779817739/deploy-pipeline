/**
 * Typed client for panel/panel.py.
 *
 * EventSource cannot send custom headers, so SSE URLs carry the same panel
 * token as a query parameter. Normal requests use X-Panel-Token.
 */

import { STORAGE_KEYS } from './constants';
import type {
  ActionRequest,
  ActionResponse,
  ApiErrorBody,
  BuildProbe,
  BuildSettingsInput,
  DiagnoseRequest,
  DiagnosticsAiPreview,
  DiagnosticsAiResponse,
  DiagnosticsCompareResponse,
  DiagnosticsListResponse,
  DiagnosticsReport,
  GenerateKeyInput,
  LlmSettings,
  LlmSettingsInput,
  GenerateKeyResponse,
  HistoryQuery,
  HistoryResponse,
  JobBrief,
  JobDoneEvent,
  JobLog,
  JobsResponse,
  JobSnapshot,
  JobStreamHandlers,
  KeysResponse,
  LogReadResponse,
  LogSearchResponse,
  LogSourcesResponse,
  LogStreamEnd,
  LogStreamErrorEvent,
  LogStreamHandlers,
  LogStreamHello,
  LogStreamLine,
  LogStreamNotice,
  LogsResponse,
  OkResponse,
  PanelConfig,
  ProjectAction,
  ProjectHealth,
  ProjectInput,
  ProjectStatus,
  PruneResponse,
  RetentionSettings,
  SaveBuildResponse,
  SaveKeyResponse,
  SaveProjectResponse,
  SaveRetentionResponse,
  SSHKeyInput,
  TestKeyResponse,
} from './types';

export type ApiRequestOptions = Omit<RequestInit, 'body'> & {
  body?: unknown;
};

export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;
  readonly details?: unknown;

  constructor(
    message: string,
    status: number,
    code?: string,
    details?: unknown,
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export const PANEL_TOKEN_STORAGE_KEY = STORAGE_KEYS.token;

let panelToken = '';
let tokenInitialized = false;

function persistToken(value: string): void {
  if (typeof window === 'undefined') return;
  try {
    if (value) window.localStorage.setItem(PANEL_TOKEN_STORAGE_KEY, value);
    else window.localStorage.removeItem(PANEL_TOKEN_STORAGE_KEY);
  } catch {
    // Storage can be disabled; the in-memory token still works for this tab.
  }
}

/** Read ?token= once, persist it, then remove only that query parameter. */
function initializeToken(): void {
  if (tokenInitialized) return;
  tokenInitialized = true;
  if (typeof window === 'undefined') return;

  try {
    panelToken = window.localStorage.getItem(PANEL_TOKEN_STORAGE_KEY) ?? '';
  } catch {
    panelToken = '';
  }

  try {
    const url = new URL(window.location.href);
    const urlToken = url.searchParams.get('token');
    if (urlToken !== null) {
      panelToken = urlToken;
      persistToken(panelToken);
      url.searchParams.delete('token');
      window.history.replaceState(
        null,
        '',
        `${url.pathname}${url.search}${url.hash}`,
      );
    }
  } catch {
    // A blocked history API must not prevent authentication from working.
  }
}

export function getToken(): string {
  initializeToken();
  return panelToken;
}

export function setToken(value: string): void {
  initializeToken();
  panelToken = value.trim();
  persistToken(panelToken);
}

export function clearToken(): void {
  initializeToken();
  panelToken = '';
  persistToken(panelToken);
}

// Initialize eagerly so a shared ?token=... link is cleaned before React reads
// the remaining view/filter/theme query parameters.
initializeToken();

function withToken(path: string): string {
  const token = getToken();
  if (!token) return path;
  return `${path}${path.includes('?') ? '&' : '?'}token=${encodeURIComponent(token)}`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function errorFromResponse(payload: unknown, status: number): ApiError {
  const body = isRecord(payload) ? (payload as ApiErrorBody) : undefined;
  const message =
    status === 401
      ? '需要访问令牌'
      : body?.error || (typeof payload === 'string' ? payload : '') || `HTTP ${status}`;
  const code = isRecord(payload) && typeof payload.error === 'string'
    ? payload.error
    : undefined;
  return new ApiError(message, status, code, payload);
}

async function request<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const { body, headers, ...rest } = options;
  const requestHeaders = new Headers(headers);
  requestHeaders.set('Accept', 'application/json');

  const token = getToken();
  if (token) requestHeaders.set('X-Panel-Token', token);

  let requestBody: BodyInit | undefined;
  if (body !== undefined) {
    requestHeaders.set('Content-Type', 'application/json');
    requestBody = JSON.stringify(body);
  }

  const response = await fetch(path, {
    ...rest,
    headers: requestHeaders,
    body: requestBody,
  });

  const text = await response.text();
  let payload: unknown;
  if (text) {
    try {
      payload = JSON.parse(text) as unknown;
    } catch {
      payload = text;
    }
  }

  if (!response.ok) throw errorFromResponse(payload, response.status);
  return payload as T;
}

function withQuery(path: string, params: URLSearchParams): string {
  const query = params.toString();
  return query ? `${path}?${query}` : path;
}

export async function loadConfig(signal?: AbortSignal): Promise<PanelConfig> {
  return request<PanelConfig>('/api/config', { signal });
}

export function loadHistory(options?: HistoryQuery): Promise<HistoryResponse>;
export function loadHistory(project?: string, limit?: number): Promise<HistoryResponse>;
export async function loadHistory(
  optionsOrProject?: HistoryQuery | string,
  limit?: number,
): Promise<HistoryResponse> {
  const options: HistoryQuery = typeof optionsOrProject === 'string'
    ? { project: optionsOrProject, limit }
    : optionsOrProject ?? (limit !== undefined ? { limit } : {});
  const params = new URLSearchParams();
  if (options.project) params.set('project', options.project);
  if (options.limit !== undefined) params.set('limit', String(options.limit));
  return request<HistoryResponse>(withQuery('/api/history', params));
}

export async function loadKeys(signal?: AbortSignal): Promise<KeysResponse> {
  return request<KeysResponse>('/api/keys', { signal });
}

export async function saveProject(
  project: ProjectInput,
  signal?: AbortSignal,
): Promise<SaveProjectResponse> {
  return request<SaveProjectResponse>('/api/projects', {
    method: 'POST',
    body: project,
    signal,
  });
}

export async function deleteProject(
  projectId: string,
  signal?: AbortSignal,
): Promise<OkResponse> {
  return request<OkResponse>(`/api/projects/${encodeURIComponent(projectId)}`, {
    method: 'DELETE',
    signal,
  });
}

export async function refreshStatus(
  projectId: string,
  host?: string,
  signal?: AbortSignal,
): Promise<ProjectStatus> {
  const params = new URLSearchParams();
  if (host) params.set('host', host);
  return request<ProjectStatus>(
    withQuery(`/api/projects/${encodeURIComponent(projectId)}/status`, params),
    { signal },
  );
}

/**
 * Probe one project's health on its server.
 *
 * The backend caches results for a few seconds; `fresh` forces a new probe and is
 * what the refresh button and post-deploy refresh use.
 */
export async function checkHealth(
  projectId: string,
  options: { host?: string; fresh?: boolean; attempts?: number } = {},
  signal?: AbortSignal,
): Promise<ProjectHealth> {
  const params = new URLSearchParams();
  if (options.host) params.set('host', options.host);
  if (options.fresh) params.set('fresh', '1');
  if (options.attempts && options.attempts > 1) params.set('attempts', String(options.attempts));
  return request<ProjectHealth>(
    withQuery(`/api/projects/${encodeURIComponent(projectId)}/health`, params),
    { signal },
  );
}

export async function runAction(
  projectId: string,
  action: ProjectAction,
  body: ActionRequest = {},
  signal?: AbortSignal,
): Promise<ActionResponse> {
  return request<ActionResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/action/${encodeURIComponent(action)}`,
    { method: 'POST', body, signal },
  );
}

export async function loadBuild(signal?: AbortSignal): Promise<BuildProbe> {
  return request<BuildProbe>('/api/build', { signal });
}

export async function saveBuild(
  settings: BuildSettingsInput,
  signal?: AbortSignal,
): Promise<SaveBuildResponse> {
  return request<SaveBuildResponse>('/api/build', {
    method: 'POST',
    body: settings,
    signal,
  });
}

/** Save optional settings first, then run the backend Java/Maven probe. */
export async function probeBuild(
  settings?: BuildSettingsInput,
  signal?: AbortSignal,
): Promise<BuildProbe> {
  if (settings !== undefined) await saveBuild(settings, signal);
  return loadBuild(signal);
}

/**
 * 保存保留策略（作业日志 / 历史记录 / 构建包）。
 * 只传要改的字段，后端其余保持不动；未配置的字段由后端回落到默认值。
 */
export async function saveRetention(
  settings: Partial<RetentionSettings>,
  signal?: AbortSignal,
): Promise<SaveRetentionResponse> {
  return request<SaveRetentionResponse>('/api/retention', {
    method: 'POST',
    body: settings,
    signal,
  });
}

/** 立即清理一次过期记录。 */
export async function pruneNow(signal?: AbortSignal): Promise<PruneResponse> {
  return request<PruneResponse>('/api/maintenance/prune', {
    method: 'POST',
    body: {},
    signal,
  });
}

export async function saveKey(
  key: SSHKeyInput,
  signal?: AbortSignal,
): Promise<SaveKeyResponse> {
  return request<SaveKeyResponse>('/api/keys', {
    method: 'POST',
    body: key,
    signal,
  });
}

export async function deleteKey(
  keyId: string,
  signal?: AbortSignal,
): Promise<OkResponse> {
  return request<OkResponse>(`/api/keys/${encodeURIComponent(keyId)}`, {
    method: 'DELETE',
    signal,
  });
}

/** An omitted/empty host makes the backend use the key's saved test_host. */
export async function testKey(
  keyId: string,
  host?: string,
  signal?: AbortSignal,
): Promise<TestKeyResponse> {
  return request<TestKeyResponse>(
    `/api/keys/${encodeURIComponent(keyId)}/test`,
    { method: 'POST', body: host ? { host } : {}, signal },
  );
}

export async function generateKey(
  input: GenerateKeyInput,
  signal?: AbortSignal,
): Promise<GenerateKeyResponse> {
  return request<GenerateKeyResponse>('/api/keys/generate', {
    method: 'POST',
    body: input,
    signal,
  });
}

export async function loadJobs(signal?: AbortSignal): Promise<JobsResponse> {
  return request<JobsResponse>('/api/jobs', { signal });
}

/** Persisted job output (data/logs/<job-id>.log); survives a panel restart. */
export async function loadJobLog(jobId: string, signal?: AbortSignal): Promise<JobLog> {
  return request<JobLog>(`/api/logs/${encodeURIComponent(jobId)}`, { signal });
}

/** Recent job logs; `project` filters by project id. */
export async function loadLogs(
  options: { project?: string; limit?: number } = {},
  signal?: AbortSignal,
): Promise<LogsResponse> {
  const params = new URLSearchParams();
  if (options.project) params.set('project', options.project);
  if (options.limit !== undefined) params.set('limit', String(options.limit));
  return request<LogsResponse>(withQuery('/api/logs', params), { signal });
}

/* ------------------------------------------------------------------ */
/* 实时日志（项目配置的当前日志 + 轮转历史）                            */
/* ------------------------------------------------------------------ */

/** 列项目配置的日志源 + 各源历史文件；页面进入/刷新时调用。 */
export async function loadLogSources(
  projectId: string,
  options: { host?: string; fresh?: boolean } = {},
  signal?: AbortSignal,
): Promise<LogSourcesResponse> {
  const params = new URLSearchParams();
  if (options.host) params.set('host', options.host);
  if (options.fresh) params.set('fresh', '1');
  return request<LogSourcesResponse>(
    withQuery(`/api/projects/${encodeURIComponent(projectId)}/log/sources`, params),
    { signal },
  );
}

/** 读某个日志文件末尾 N 行（历史文件主要用它）。 */
export async function readProjectLog(
  projectId: string,
  options: { source: string; host?: string; tail?: number },
  signal?: AbortSignal,
): Promise<LogReadResponse> {
  const params = new URLSearchParams({ source: options.source });
  if (options.host) params.set('host', options.host);
  if (options.tail !== undefined) params.set('tail', String(options.tail));
  return request<LogReadResponse>(
    withQuery(`/api/projects/${encodeURIComponent(projectId)}/log/read`, params),
    { signal },
  );
}

/** 在服务器上对选中的日志文件做全文检索（当前/历史都行）。 */
export async function searchProjectLog(
  projectId: string,
  options: {
    source?: string;
    host?: string;
    q: string;
    mode?: 'fixed' | 'regex';
    ignoreCase?: boolean;
    before?: number;
    after?: number;
    limit?: number;
  },
  signal?: AbortSignal,
): Promise<LogSearchResponse> {
  const params = new URLSearchParams({ q: options.q });
  if (options.source) params.set('source', options.source);
  if (options.host) params.set('host', options.host);
  if (options.mode) params.set('mode', options.mode);
  if (options.ignoreCase === false) params.set('ignore_case', '0');
  if (options.before !== undefined) params.set('before', String(options.before));
  if (options.after !== undefined) params.set('after', String(options.after));
  if (options.limit !== undefined) params.set('limit', String(options.limit));
  return request<LogSearchResponse>(
    withQuery(`/api/projects/${encodeURIComponent(projectId)}/log/search`, params),
    { signal },
  );
}

function parseSsePayload<T>(event: Event): T | null {
  try {
    return JSON.parse((event as MessageEvent<string>).data) as T;
  } catch {
    return null;
  }
}

/**
 * 打开项目实时日志流（SSE）。
 *
 * 事件：hello / notice / stream_error / end；普通行走默认消息。
 * 返回的 EventSource 由调用方负责 close（切换项目、停止、卸载时）。
 */
export function openLogStream(
  projectId: string,
  options: { source?: string; host?: string; tail?: number } = {},
  handlers: LogStreamHandlers = {},
): EventSource {
  if (typeof EventSource === 'undefined') {
    throw new Error('当前浏览器不支持 EventSource');
  }
  const params = new URLSearchParams();
  if (options.source) params.set('source', options.source);
  if (options.host) params.set('host', options.host);
  if (options.tail !== undefined) params.set('tail', String(options.tail));

  const source = new EventSource(
    withToken(`/api/projects/${encodeURIComponent(projectId)}/log/stream?${params.toString()}`),
  );

  source.onopen = () => handlers.onOpen?.();
  source.onmessage = (event: MessageEvent<string>) => {
    try {
      const payload = JSON.parse(event.data) as LogStreamLine;
      if (typeof payload.line === 'string') handlers.onLine?.(payload);
    } catch {
      // 忽略无法识别的帧，不中断整条流
    }
  };
  source.addEventListener('hello', (event) => {
    const payload = parseSsePayload<LogStreamHello>(event);
    if (payload) handlers.onHello?.(payload);
  });
  source.addEventListener('notice', (event) => {
    const payload = parseSsePayload<LogStreamNotice>(event);
    if (payload) handlers.onNotice?.(payload);
  });
  source.addEventListener('stream_error', (event) => {
    const payload = parseSsePayload<LogStreamErrorEvent>(event);
    handlers.onError?.(payload ?? new Error('日志流异常'));
  });
  source.addEventListener('end', (event) => {
    const payload = parseSsePayload<LogStreamEnd>(event);
    if (payload) handlers.onEnd?.(payload);
  });
  source.onerror = (event: Event) => handlers.onError?.(event);
  return source;
}

/* ------------------------------------------------------------------ */
/* 运行时诊断                                                          */
/* ------------------------------------------------------------------ */

export async function startDiagnose(
  projectId: string,
  options: DiagnoseRequest,
  signal?: AbortSignal,
): Promise<ActionResponse> {
  return request<ActionResponse>(
    `/api/projects/${encodeURIComponent(projectId)}/action/diag`,
    { method: 'POST', body: options, signal },
  );
}

export async function loadDiagnostics(
  jobId: string,
  signal?: AbortSignal,
): Promise<DiagnosticsReport> {
  return request<DiagnosticsReport>(
    `/api/diagnostics/${encodeURIComponent(jobId)}`,
    { signal },
  );
}

export interface DiagnosticsListOptions {
  limit?: number;
  offset?: number;
  /** 逗号分隔的严重级别：critical / warning / info */
  severity?: string;
  host?: string;
  q?: string;
}

export async function loadDiagnosticsList(
  projectId: string,
  options: DiagnosticsListOptions | number = {},
  signal?: AbortSignal,
): Promise<DiagnosticsListResponse> {
  const opts = typeof options === 'number' ? { limit: options } : options;
  const params = new URLSearchParams();
  if (opts.limit !== undefined) params.set('limit', String(opts.limit));
  if (opts.offset !== undefined) params.set('offset', String(opts.offset));
  if (opts.severity) params.set('severity', opts.severity);
  if (opts.host) params.set('host', opts.host);
  if (opts.q) params.set('q', opts.q);
  return request<DiagnosticsListResponse>(
    withQuery(`/api/projects/${encodeURIComponent(projectId)}/diagnostics`, params),
    { signal },
  );
}

/** 与历史报告对比；base 省略时后端自动取同项目同主机的上一次。 */
export async function compareDiagnostics(
  jobId: string,
  baseId?: string,
  signal?: AbortSignal,
): Promise<DiagnosticsCompareResponse> {
  const params = new URLSearchParams();
  if (baseId) params.set('base', baseId);
  return request<DiagnosticsCompareResponse>(
    withQuery(`/api/diagnostics/${encodeURIComponent(jobId)}/compare`, params),
    { signal },
  );
}

export async function loadDiagnosticsRaw(
  jobId: string,
  kind: 'stack' | 'jstat' | 'histo',
  signal?: AbortSignal,
): Promise<string> {
  return request<string>(
    withQuery(`/api/diagnostics/${encodeURIComponent(jobId)}/raw`, new URLSearchParams({ kind })),
    { signal },
  );
}

export async function previewDiagnosticsAi(
  jobId: string,
  signal?: AbortSignal,
): Promise<DiagnosticsAiPreview> {
  return request<DiagnosticsAiPreview>(
    `/api/diagnostics/${encodeURIComponent(jobId)}/ai/preview`,
    { signal },
  );
}

export async function runDiagnosticsAi(
  jobId: string,
  force = false,
): Promise<DiagnosticsAiResponse> {
  return request<DiagnosticsAiResponse>(
    `/api/diagnostics/${encodeURIComponent(jobId)}/ai`,
    { method: 'POST', body: { confirm: true, force } },
  );
}

export async function loadLlmSettings(signal?: AbortSignal): Promise<LlmSettings> {
  return request<LlmSettings>('/api/diagnostics/settings', { signal });
}

export async function saveLlmSettings(
  settings: LlmSettingsInput,
  signal?: AbortSignal,
): Promise<LlmSettings> {
  return request<LlmSettings>('/api/diagnostics/settings', {
    method: 'POST',
    body: settings,
    signal,
  });
}

export async function loadJob(
  jobId: string,
  after = 0,
  signal?: AbortSignal,
): Promise<JobSnapshot> {
  const params = new URLSearchParams();
  if (after > 0) params.set('after', String(after));
  return request<JobSnapshot>(
    withQuery(`/api/jobs/${encodeURIComponent(jobId)}`, params),
    { signal },
  );
}

export async function cancelJob(
  jobId: string,
  signal?: AbortSignal,
): Promise<OkResponse> {
  return request<OkResponse>(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: 'POST',
    body: {},
    signal,
  });
}

function parseSseData(data: string): unknown {
  return JSON.parse(data) as unknown;
}

function isJobLineEvent(value: unknown): value is { line: string } {
  return isRecord(value) && typeof value.line === 'string';
}

function isJobDoneEvent(value: unknown): value is JobDoneEvent {
  if (!isRecord(value)) return false;
  return (
    (value.state === 'success' || value.state === 'failed' || value.state === 'canceled') &&
    typeof value.exit_code === 'number'
  );
}

/**
 * Open GET /api/jobs/:id/sse. The returned EventSource is owned by the caller;
 * close it when the log drawer unmounts. The stream also closes itself on done.
 */
export function openJobStream(
  jobId: string,
  handlers: JobStreamHandlers = {},
): EventSource {
  if (typeof EventSource === 'undefined') {
    throw new Error('当前浏览器不支持 EventSource');
  }

  const source = new EventSource(
    withToken(`/api/jobs/${encodeURIComponent(jobId)}/sse`),
  );

  source.onopen = () => handlers.onOpen?.();

  source.onmessage = (event: MessageEvent<string>) => {
    try {
      const payload = parseSseData(event.data);
      if (isJobLineEvent(payload)) handlers.onLine?.(payload.line);
      else handlers.onError?.(new Error('无法识别的作业日志消息'));
    } catch (error) {
      handlers.onError?.(
        error instanceof Error ? error : new Error('无法解析作业日志消息'),
      );
    }
  };

  source.addEventListener('done', (event: Event) => {
    try {
      const payload = parseSseData((event as MessageEvent<string>).data);
      if (!isJobDoneEvent(payload)) {
        handlers.onError?.(new Error('无法识别的作业完成消息'));
        return;
      }
      handlers.onDone?.(payload);
    } catch (error) {
      handlers.onError?.(
        error instanceof Error ? error : new Error('无法解析作业完成消息'),
      );
    } finally {
      source.close();
    }
  });

  source.onerror = (event: Event) => handlers.onError?.(event);
  return source;
}

// Useful when a page needs a plain list type without the response wrapper.
export type JobListItem = JobBrief;
