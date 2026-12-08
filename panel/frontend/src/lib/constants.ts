/**
 * Small, dependency-free constants shared by pages, forms and filters.
 */

import type {
  Action,
  DeployMode,
  JobState,
  PanelSection,
  ProjectState,
  ShellMode,
  StatusFilter,
  Transport,
  ViewMode,
} from './types';

export const ACTIONS = [
  'deploy',
  'dryrun',
  'package',
  'rollback',
  'restart',
  'history',
] as const satisfies readonly Action[];

export const ACTION_LABELS: Record<Action, string> = {
  deploy: '发布',
  dryrun: '演练',
  package: '仅打包',
  rollback: '回滚',
  restart: '执行脚本',
  history: '服务器备份',
};

export const ACTION_OPTIONS = ACTIONS.map((value) => ({
  value,
  label: ACTION_LABELS[value],
}));

export const PROJECT_STATE_LABELS: Record<ProjectState, string> = {
  deployed: '已部署',
  missing: '未部署',
  unknown: '未知',
};

export const JOB_STATES = [
  'queued',
  'running',
  'success',
  'failed',
  'canceled',
] as const satisfies readonly JobState[];

export const ACTIVE_JOB_STATES = ['queued', 'running'] as const;
export const FINAL_JOB_STATES = ['success', 'failed', 'canceled'] as const;

export const JOB_STATE_LABELS: Record<JobState, string> = {
  queued: '排队中',
  running: '运行中',
  success: '成功',
  failed: '失败',
  canceled: '已取消',
};

export const STATUS_FILTERS = [
  'all',
  'running',
  'deployed',
  'missing',
  'error',
] as const satisfies readonly StatusFilter[];

export const STATUS_FILTER_OPTIONS = [
  { value: 'all', label: '全部' },
  { value: 'running', label: '运行中' },
  { value: 'deployed', label: '已部署' },
  { value: 'missing', label: '未部署' },
  { value: 'error', label: '查询失败' },
] as const satisfies ReadonlyArray<{ value: StatusFilter; label: string }>;

export const VIEW_MODES = ['masonry', 'grid', 'list'] as const satisfies readonly ViewMode[];

export const DEPLOY_MODES = [
  { value: 'service', label: '服务 / 产物目录' },
  { value: 'tomcat', label: 'Tomcat / WAR' },
] as const satisfies ReadonlyArray<{ value: DeployMode; label: string }>;

export const TRANSPORT_MODES = [
  { value: 'ssh', label: 'SSH 远程' },
  { value: 'local', label: '本机' },
] as const satisfies ReadonlyArray<{ value: Transport; label: string }>;

export const SHELL_MODES = [
  { value: 'auto', label: '自动' },
  { value: 'bash', label: 'Bash' },
  { value: 'cmd', label: 'Windows CMD' },
  { value: 'sh', label: 'POSIX sh' },
  { value: 'none', label: '不通过 Shell' },
] as const satisfies ReadonlyArray<{ value: ShellMode; label: string }>;

/**
 * Health check methods. Only `http` needs a URL — worker / jar / binary
 * projects use cmd, port or process, which is why "非 web 项目" works at all.
 */
export const HEALTH_METHOD_OPTIONS = [
  { value: 'http', label: 'HTTP 轮询 URL', hint: '真的有 /health 接口的 web 服务才用这个' },
  { value: 'cmd', label: '执行命令（退出码 0）', hint: '在服务器上执行一条命令，退出码 0 算健康' },
  { value: 'port', label: 'TCP 端口可连', hint: '能连上端口就算健康，不关心应用层' },
  { value: 'process', label: '进程存活（pgrep）', hint: '命令行里包含关键字就算活着' },
] as const satisfies ReadonlyArray<{ value: string; label: string; hint: string }>;

export const HEALTH_STATE_LABELS = {
  healthy: '健康',
  unhealthy: '不健康',
  unconfigured: '未配置',
  error: '检查失败',
} as const;

/** Section ids are intentionally route-agnostic; the shell decides how to open them. */
export const NAV_ITEMS = [
  { id: 'projects', label: '项目概览' },
  { id: 'history', label: '历史版本' },
  { id: 'build', label: '构建环境' },
  { id: 'keys', label: 'SSH 密钥库' },
] as const satisfies ReadonlyArray<{ id: PanelSection; label: string }>;

export const STORAGE_KEYS = {
  token: 'panel_token',
  view: 'panel-view',
  theme: 'panel-theme',
  cardOrder: 'panel-card-order',
} as const;

export const REFRESH_INTERVAL_MS = 30_000;
/** How long a health probe result is reused before another ssh round trip. */
export const HEALTH_REFRESH_MS = 60_000;
export const HISTORY_PAGE_SIZE = 100;
export const PROJECT_HISTORY_PAGE_SIZE = 200;
export const MAX_HISTORY_PAGE_SIZE = 2_000;
export const JOB_LIST_SIZE = 40;

export const DEFAULT_BUILD_SETTINGS = {
  java_home: '',
  maven_home: '',
  mvn_cmd: 'mvn',
  default_build_cmd: '',
} as const;
