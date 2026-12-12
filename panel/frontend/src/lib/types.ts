/**
 * Shared API types for the deploy panel.
 *
 * These types mirror panel/panel.py and the normalized objects returned by
 * /api/config. Keep transport/status unions in sync with the backend ACTIONS
 * and Job.state definitions.
 */

export type ProjectAction =
  | 'deploy'
  | 'dryrun'
  | 'package'
  | 'rollback'
  | 'restart'
  | 'history'
  | 'diag';

/** Backward-friendly short name used by UI code. */
export type Action = ProjectAction;

export type HistoryAction = 'deploy' | 'rollback';

export type JobState = 'queued' | 'running' | 'success' | 'failed' | 'canceled';
export type ActiveJobState = 'queued' | 'running';
export type FinalJobState = 'success' | 'failed' | 'canceled';

export type ProjectState = 'deployed' | 'missing' | 'unknown';
export type StatusFilter = 'all' | 'running' | 'deployed' | 'missing' | 'error';
export type ViewMode = 'masonry' | 'grid' | 'list';
export type PanelSection = 'projects' | 'history' | 'build' | 'ai' | 'keys';

export type Transport = 'ssh' | 'local';
export type DeployMode = 'service' | 'tomcat';
export type ShellMode = 'auto' | 'bash' | 'cmd' | 'none' | 'sh';

/**
 * How the panel decides a deployment is actually alive.
 * http only fits real web services; worker/jar/binary projects use the rest.
 */
export type HealthMethod = 'http' | 'cmd' | 'port' | 'process';

export type HealthState = 'healthy' | 'unhealthy' | 'unconfigured' | 'error' | 'disabled';

export interface ProjectHealth {
  ok: boolean;
  state: HealthState;
  method: HealthMethod;
  method_label?: string;
  host?: string;
  detail?: string;
  attempt?: number | null;
  attempts?: number;
  latency_ms?: number;
  checked_at?: string;
}

export interface PanelDefaults {
  ssh_user: string;
  ssh_port: number;
  ssh_key: string;
  remote_base: string;
  deploy_user: string;
  keep_releases: number;
  health_retries: number;
  health_interval: number;
}

export interface BuildSettings {
  java_home: string;
  maven_home: string;
  mvn_cmd: string;
  default_build_cmd: string;
}

/** The POST /api/build endpoint accepts a partial settings object. */
export type BuildSettingsInput = Partial<BuildSettings>;

export interface DeploymentRecord {
  time: string;
  project: string;
  action: HistoryAction;
  version?: string | null;
  commit?: string | null;
  sha256?: string | null;
  content_sha?: string | null;
  target?: string;
  hosts?: string[];
  job?: string;
  duration?: number | null;
  pkg?: string;
  pkg_size?: number;
  pkg_exists?: boolean;
  version_inferred?: boolean;
}

/** A history item after enrich_history(): older records are filled in. */
export interface HistoryRecord extends DeploymentRecord {
  target: string;
  hosts: string[];
  job: string;
  duration: number | null;
  pkg: string;
  pkg_size: number;
  pkg_exists: boolean;
  version_inferred: boolean;
  /** 这次作业的输出还留在 data/logs/ 里（否则「查看日志」禁用） */
  log_exists?: boolean;
}

/** A persisted job log: data/logs/<job-id>.log + meta. */
export interface JobLogMeta {
  id: string;
  project: string;
  action?: ProjectAction | string;
  title?: string;
  state?: JobState | string;
  exit_code?: number;
  started?: string;
  ended?: string;
  duration?: number | null;
  lines?: number;
  size?: number;
}

export interface JobLog extends JobLogMeta {
  text: string;
  truncated: boolean;
  live?: boolean;
}

export interface LogsResponse {
  items: JobLogMeta[];
}

export type HistoryItem = HistoryRecord;

/** 项目里保存的日志源配置（面板「实时日志」小节编辑这份数据）。 */
export interface LogSourceConfig {
  id: string;
  name?: string;
  /** 当前日志文件的绝对路径，支持 {root}/{id} 占位 */
  path: string;
  /** 历史文件所在目录 */
  history_dir?: string;
  /** 历史文件名通配（basename） */
  history_glob?: string;
  encoding?: string;
  max_history_files?: number;
}

export type LogSourceKind = 'current' | 'history';

/** 后端 /log/sources 返回的当前/历史日志项。 */
export interface LogSource {
  id: string;
  name: string;
  /** current = 当前日志（可实时）；history = 轮转归档（只读） */
  kind: LogSourceKind;
  /** 所属配置源 id：历史项指向它的父源 */
  source: string;
  /** 已做 {root}/{id} 替换后的绝对路径 */
  path: string;
  encoding?: string;
  size?: number;
  mtime?: number;
}

export interface LogSourcesResponse {
  current: LogSource[];
  history: LogSource[];
  errors?: Array<{ source: string; message: string }>;
}

export interface LogReadResponse {
  source: string;
  host: string;
  path: string;
  lines: string[];
  size: number;
  truncated: boolean;
}

export interface LogStreamHello {
  stream_id: string;
  project: string;
  source: string;
  name?: string;
  host: string;
  path: string;
  started: string;
}

export interface LogStreamNotice {
  code: string;
  text: string;
}

export interface LogStreamLine {
  seq: number;
  line: string;
}

export interface LogStreamEnd {
  reason: string;
  stream_id?: string;
}

export interface LogStreamErrorEvent {
  code?: string;
  message: string;
}

export interface LogStreamHandlers {
  onHello?: (payload: LogStreamHello) => void;
  onNotice?: (payload: LogStreamNotice) => void;
  onLine?: (payload: LogStreamLine) => void;
  onEnd?: (payload: LogStreamEnd) => void;
  onError?: (error: unknown) => void;
  onOpen?: () => void;
}

export interface LogSearchItem {
  line: number;
  text: string;
  before: string[];
  after: string[];
}

export interface LogSearchResponse {
  project: string;
  source: string;
  host: string;
  path: string;
  query: string;
  mode: 'fixed' | 'regex';
  ignore_case: boolean;
  matched: number;
  truncated: boolean;
  scanned_bytes: number;
  duration_ms: number;
  items: LogSearchItem[];
}

export interface Project {
  id: string;
  name: string;
  transport: Transport;
  workdir: string;
  build_cmd: string;
  shell: ShellMode;
  artifact: string;
  exec: string[];
  exec_start: string;
  service_script: string;
  service_start: string;
  service_stop: string;
  java_home: string;
  maven_home: string;
  mvn_cmd: string;
  exec_cwd: string;
  env: Record<string, string>;
  port: number;
  /** false = 健康检查总开关关掉：不探测、不做发布门禁 */
  health_enabled: boolean;
  health_url: string;
  health_method: HealthMethod | string;
  health_cmd: string;
  health_port: number;
  health_process: string;
  /** true = 发布后健康检查不通过就自动回滚 */
  health_gate: boolean;
  last_health?: ProjectHealth | null;
  deploy_mode: DeployMode;
  tomcat_webapps: string;
  tomcat_home: string;
  war_name: string;
  context_path: string;
  deploy_as: string;
  hosts: string[];
  ssh_user: string;
  ssh_port: number;
  ssh_key: string;
  ssh_key_ref: string;
  bootstrap_user: string;
  remote_root: string;
  deploy_user: string;
  service_name: string;
  keep_releases: number;
  health_retries: number;
  health_interval: number;
  /** 每个服务自己的日志源；不配置时后端按项目 id 自动推导 info/error 两行 */
  log_sources?: LogSourceConfig[] | null;
  last_deploy: DeploymentRecord | null;
}

/**
 * Project forms do not need to send every normalized field. The backend
 * fills defaults and returns the complete Project.
 */
export type ProjectInput = Partial<Project> &
  Pick<Project, 'id' | 'workdir' | 'artifact'>;

export interface PanelConfig {
  defaults: PanelDefaults;
  build: BuildSettings;
  projects: Project[];
  actions: Record<ProjectAction, string>;
  /** 作业日志 / 历史记录 / 构建包的保留策略（未配置时用面板默认值） */
  retention?: RetentionSettings;
}

/**
 * 保留策略：
 * - days             作业日志与历史记录留几天（0 = 不清理）
 * - keep_pkg_days    构建包留几天（0 = 不按天数删）
 * - keep_pkg_copies  每个项目至少保留最近几个构建包（0 = 不保底）
 */
export interface RetentionSettings {
  days: number;
  keep_pkg_days: number;
  keep_pkg_copies: number;
}

/** 一次过期记录清理的结果。 */
export interface PruneResult {
  days: number;
  logs: number;
  history: number;
  history_kept: number;
  pkg: number;
}

export interface SaveRetentionResponse {
  ok: true;
  retention: RetentionSettings;
}

export interface PruneResponse {
  ok: true;
  pruned: PruneResult;
}

export interface ProjectStatus {
  ok: boolean;
  host?: string;
  raw?: string;
  current?: string;
  state?: ProjectState;
  root?: string;
  version?: string;
  versions?: string[];
  mtime?: string;
  error?: string;
}

export interface HistoryQuery {
  project?: string;
  limit?: number;
}

export interface HistoryResponse {
  items: HistoryRecord[];
  total: number;
  counts: Record<string, number>;
}

export interface KeyStatus {
  exists: boolean;
  has_pub: boolean;
  used_by: string[];
  usage: number;
  fingerprint: string;
}

export interface SSHKey extends KeyStatus {
  id: string;
  name: string;
  path: string;
  user: string;
  port: number;
  note: string;
  test_host: string;
  /** Present in list/generate responses; omitted by the save response. */
  pubkey?: string;
}

export interface SSHKeyInput {
  id: string;
  name?: string;
  path: string;
  user?: string;
  port?: number;
  note?: string;
  test_host?: string;
}

export interface GenerateKeyInput {
  id: string;
  filename?: string;
  name?: string;
  user?: string;
  port?: number;
  note?: string;
}

export interface KeysResponse {
  items: SSHKey[];
  ssh_dir: string;
}

export interface ProbeResult {
  ok: boolean;
  out: string;
  via?: string;
}

export interface BuildProbe {
  settings: BuildSettings;
  java: ProbeResult | null;
  mvn: ProbeResult | null;
  platform: 'win' | 'posix';
}

export interface OkResponse {
  ok: true;
}

export interface SaveProjectResponse extends OkResponse {
  project: Project;
}

export interface SaveBuildResponse extends OkResponse {
  build: BuildSettings;
}

export interface SaveKeyResponse extends OkResponse {
  key: SSHKey;
}

export interface GenerateKeyResponse extends OkResponse {
  key: SSHKey & { pubkey: string };
}

export interface TestKeyResponse {
  ok: boolean;
  code?: number;
  output?: string;
  error?: string;
}

export interface ActionRequest {
  /** Rollback target timestamp; empty means the previous release. */
  target?: string;
}

export interface ActionResponse {
  job: string;
  state: JobState;
}

export interface JobBrief {
  id: string;
  project: string;
  action: ProjectAction;
  title: string;
  state: JobState;
  started: string;
  ended: string | null;
  exit_code: number;
}

export type JobSummary = JobBrief;

export interface JobsResponse {
  items: JobBrief[];
}

/** Response from GET /api/jobs/:id?after=N. */
export interface JobSnapshot {
  id: string;
  state: JobState;
  action: ProjectAction;
  project: string;
  exit_code: number;
  lines: string[];
  next: number;
}

/** Unnamed SSE message: data: {"line":"..."}. */
export interface JobLineEvent {
  line: string;
}

/** Named SSE event: event: done. */
export interface JobDoneEvent {
  state: FinalJobState;
  exit_code: number;
}

export interface JobStreamHandlers {
  onOpen?: () => void;
  onLine?: (line: string) => void;
  onDone?: (event: JobDoneEvent) => void;
  onError?: (error: Event | Error) => void;
}

export interface ApiErrorBody {
  error?: string;
}

/* ------------------------------------------------------------------ */
/* 运行时诊断（panel/diagnostics.py）                                   */
/* ------------------------------------------------------------------ */

export type DiagnosticsHistoMode = 'off' | 'quick' | 'live';
export type FindingSeverity = 'info' | 'warning' | 'critical';

export interface DiagnoseRequest {
  seconds?: number;
  interval_ms?: number;
  dumps?: number;
  histo?: DiagnosticsHistoMode;
  host?: string;
}

export interface DiagnosticsSource {
  primary?: string;
  pid?: number | null;
  pid_source?: string;
  jdk?: string;
  jdk_major?: number | null;
  jdk_home?: string;
  gc?: string;
  attach?: string;
  actuator?: string | null;
  gc_log?: string | null;
}

export interface DiagnosticsWindow {
  seconds?: number;
  interval_ms?: number;
  ticks?: number;
  dumps?: number;
  histo?: string;
}

export interface DiagnosticsHeap {
  used_mb?: number | null;
  committed_mb?: number | null;
  max_mb?: number | null;
  pct?: number | null;
}

export interface DiagnosticsRegions {
  eden_mb?: number | null;
  eden_capacity_mb?: number | null;
  old_mb?: number | null;
  old_capacity_mb?: number | null;
  survivor_mb?: number | null;
  survivor_capacity_mb?: number | null;
}

export interface DiagnosticsNonHeap {
  metaspace_mb?: number | null;
  metaspace_capacity_mb?: number | null;
  metaspace_max_mb?: number | null;
  metaspace_pct?: number | null;
  ccs_mb?: number | null;
  codecache_mb?: number | null;
}

export interface DiagnosticsGc {
  ygc?: number | null;
  ygct_ms?: number | null;
  fgc?: number | null;
  fgct_ms?: number | null;
  gc_time_pct?: number | null;
  last_cause?: string | null;
  metaspace_pct?: number | null;
}

export interface DiagnosticsGcDelta {
  ygc?: number | null;
  ygct_ms?: number | null;
  fgc?: number | null;
  fgct_ms?: number | null;
}

export interface DiagnosticsProcess {
  rss_mb?: number | null;
  vsz_mb?: number | null;
  cpu_pct?: number | null;
  threads?: number | null;
  fds?: number | null;
  fd_limit?: number | null;
  uptime_s?: number | null;
}

export interface DiagnosticsDisk {
  path?: string;
  total_gb?: number | null;
  used_pct?: number | null;
}

export interface DiagnosticsSystem {
  cores?: number | null;
  load1?: number | null;
  load5?: number | null;
  load15?: number | null;
  mem_total_mb?: number | null;
  mem_available_mb?: number | null;
  swap_used_mb?: number | null;
  disk?: DiagnosticsDisk;
  cgroup_limit_mb?: number | null;
}

export interface DiagnosticsThreadInfo {
  live?: number | null;
  daemon?: number | null;
  peak?: number | null;
  states?: Record<string, number>;
}

export interface DiagnosticsJvm {
  version?: string;
  max_heap_mb?: number | null;
  heap?: DiagnosticsHeap;
  regions?: DiagnosticsRegions;
  nonheap?: DiagnosticsNonHeap;
  gc?: DiagnosticsGc;
  gc_delta?: DiagnosticsGcDelta;
  threads?: DiagnosticsThreadInfo;
  flags?: { xmx?: string; xms?: string; gc?: string; nmt?: boolean };
  virtual_threads?: { supported?: boolean; count?: number | null };
}

export interface DiagnosticsSeriesPoint {
  t: number;
  ts?: number | null;
  rss_mb?: number | null;
  threads?: number | null;
  fds?: number | null;
  cpu_pct?: number | null;
  heap_used_mb?: number | null;
  old_used_mb?: number | null;
  metaspace_mb?: number | null;
  gc_ms?: number | null;
}

export interface DiagnosticsHotMethod {
  frame: string;
  samples: number;
  pct?: number | null;
  state?: string;
  app?: boolean;
}

export interface DiagnosticsHotStack {
  count: number;
  pct?: number | null;
  frames: string[];
}

export interface DiagnosticsLock {
  lock: string;
  class?: string;
  waiters: number;
  blocked?: number;
  parked?: number;
  owner?: string;
  owners?: string[];
  threads?: string[];
}

export interface DiagnosticsDeadlock {
  threads: string[];
  locks?: string[];
  reported?: boolean;
}

export interface DiagnosticsPool {
  prefix: string;
  count: number;
  blocked?: number;
  waiting?: number;
}

export interface DiagnosticsThreadRun {
  name: string;
  nid?: string;
  state?: string;
  daemon?: boolean;
  cpu_pct?: number | null;
  top_frame?: string;
}

export interface DiagnosticsThreads {
  pools?: DiagnosticsPool[];
  top_cpu?: DiagnosticsThreadRun[];
  hot_methods?: DiagnosticsHotMethod[];
  hot_stacks?: DiagnosticsHotStack[];
  locks?: DiagnosticsLock[];
  deadlocks?: DiagnosticsDeadlock[];
  sample_count?: number;
  states?: Record<string, number>;
  threads?: DiagnosticsThreadRun[];
  threads_total?: number;
}

export interface DiagnosticsHistoClass {
  class: string;
  display?: string;
  instances: number;
  bytes: number;
  pct?: number | null;
}

export interface DiagnosticsGrowingClass {
  class: string;
  display?: string;
  instances_delta: number;
  bytes_delta: number;
  since?: string;
}

export interface DiagnosticsMemory {
  histo_mode?: string | null;
  histo_pause_ms?: number | null;
  top_classes?: DiagnosticsHistoClass[];
  growing?: DiagnosticsGrowingClass[];
  signals?: DiagnosticsFinding[];
}

export interface DiagnosticsFinding {
  rule: string;
  severity: FindingSeverity;
  title: string;
  detail?: string;
  evidence?: string[];
  suggestion?: string;
}

export interface DiagnosticsAi {
  enabled?: boolean;
  model?: string | null;
  generated_at?: string | null;
  prompt_version?: string;
  summary?: string | null;
  hypotheses?: Array<{ cause: string; confidence?: number; evidence?: string[]; verify?: string }>;
  next_steps?: string[];
  unknowns?: string[];
  usage?: Record<string, number>;
  error?: string;
}

export interface DiagnosticsAiPreview {
  enabled: boolean;
  model?: string;
  bytes: number;
  evidence: unknown;
  reason?: string;
  cached?: DiagnosticsAi | null;
}

export interface DiagnosticsAiResponse {
  ai: DiagnosticsAi;
  cached?: boolean;
}

export interface LlmSettings {
  enabled: boolean;
  base_url: string;
  model: string;
  api_key_env: string;
  api_key_file: string;
  timeout: number;
  max_tokens: number;
  max_evidence_kb: number;
  allow_hostnames: boolean;
  has_key: boolean;
  key_source?: string;
  key_file_path?: string;
}

export interface LlmSettingsInput {
  enabled?: boolean;
  base_url?: string;
  model?: string;
  api_key_env?: string;
  api_key_file?: string;
  timeout?: number;
  max_tokens?: number;
  max_evidence_kb?: number;
  allow_hostnames?: boolean;
  /** 只用于写入 Key，不会回传。 */
  api_key?: string;
  clear_key?: boolean;
}

export interface DiagnosticsReport {
  report_version?: number;
  job: string;
  project: string;
  host?: string;
  started?: string;
  ended?: string;
  duration?: number | null;
  partial?: boolean;
  state?: JobState | string;
  source?: DiagnosticsSource;
  window?: DiagnosticsWindow;
  process?: DiagnosticsProcess;
  system?: DiagnosticsSystem;
  jvm?: DiagnosticsJvm;
  series?: DiagnosticsSeriesPoint[];
  threads?: DiagnosticsThreads;
  memory?: DiagnosticsMemory;
  findings?: DiagnosticsFinding[];
  ai?: DiagnosticsAi;
  raw?: { stack_available?: boolean; histo_available?: boolean; truncated?: boolean };
  error?: string;
}

export interface DiagnosticsMeta {
  id: string;
  job: string;
  project: string;
  project_name?: string;
  host?: string;
  state?: string;
  started?: string;
  ended?: string;
  duration?: number | null;
  summary?: string;
  severity?: FindingSeverity | '';
  findings?: number;
  source?: DiagnosticsSource;
  window?: DiagnosticsWindow;
  error?: string;
}

export interface DiagnosticsListResponse {
  items: DiagnosticsMeta[];
  total?: number;
  limit?: number;
  offset?: number;
}

export interface DiagnosticsCompareRow {
  key: string;
  label: string;
  unit: string;
  base: number | null;
  current: number | null;
  delta: number | null;
  pct: number | null;
}

export interface DiagnosticsCompareResponse {
  job: string;
  base: string;
  current_meta?: { started?: string; host?: string; duration?: number | null };
  base_meta?: { started?: string; host?: string; duration?: number | null };
  rows: DiagnosticsCompareRow[];
  findings: {
    new: DiagnosticsFinding[];
    resolved: DiagnosticsFinding[];
    persisted: DiagnosticsFinding[];
  };
}
