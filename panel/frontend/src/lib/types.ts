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
  | 'history';

/** Backward-friendly short name used by UI code. */
export type Action = ProjectAction;

export type HistoryAction = 'deploy' | 'rollback';

export type JobState = 'queued' | 'running' | 'success' | 'failed' | 'canceled';
export type ActiveJobState = 'queued' | 'running';
export type FinalJobState = 'success' | 'failed' | 'canceled';

export type ProjectState = 'deployed' | 'missing' | 'unknown';
export type StatusFilter = 'all' | 'running' | 'deployed' | 'missing' | 'error';
export type ViewMode = 'masonry' | 'grid' | 'list';
export type PanelSection = 'projects' | 'history' | 'build' | 'keys';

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
