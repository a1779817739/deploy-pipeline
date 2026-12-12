import { useCallback, useEffect, useMemo, useState, type DragEvent } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Boxes,
  CircleAlert,
  CircleCheck,
  CircleDashed,
  Clock3,
  Copy,
  GripVertical,
  HeartPulse,
  History,
  LayoutGrid,
  List,
  Loader2,
  MoreHorizontal,
  Package,
  Play,
  Plus,
  PowerOff,
  ScrollText,
  Search,
  Server,
  Settings2,
  Trash2,
  type LucideIcon,
} from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui';
import { Button } from '@/components/ui';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui';
import { Input } from '@/components/ui';
import { usePanel } from '@/components/panel-provider';
import { useAppUI } from '@/components/app-ui';
import { STATUS_FILTERS, STORAGE_KEYS } from '@/lib/constants';
import { formatRelativeTime } from '@/lib/format';
import type { HealthState, Project, ProjectHealth, ProjectStatus, StatusFilter, ViewMode } from '@/lib/types';
import { cn, hueFor, initials } from '@/lib/utils';

type StatusMeta = {
  label: string;
  tone: 'success' | 'warning' | 'danger' | 'neutral' | 'accent';
  dot: string;
};

function statusMeta(project: Project, status: ProjectStatus | undefined, job?: { state: string }): StatusMeta {
  if (job?.state === 'running' || job?.state === 'queued') {
    return { label: job.state === 'queued' ? '排队中' : '运行中', tone: 'accent', dot: 'bg-primary pulse-soft' };
  }
  if (job?.state === 'failed') return { label: '上次失败', tone: 'danger', dot: 'bg-destructive' };
  if (!status) return { label: '查询中', tone: 'accent', dot: 'bg-primary pulse-soft' };
  if (!status.ok) return { label: '查询失败', tone: 'danger', dot: 'bg-destructive' };
  if (status.state === 'deployed') return { label: '已部署', tone: 'success', dot: 'bg-success' };
  if (status.state === 'missing') return { label: '未部署', tone: 'neutral', dot: 'bg-muted-foreground' };
  return { label: '状态未知', tone: 'warning', dot: 'bg-warning' };
}

function currentVersion(project: Project, status?: ProjectStatus) {
  if (status?.version) return status.version;
  const last = project.last_deploy;
  if (last?.version && last.version !== 'previous') return last.version;
  return '';
}

function matchesFilter(project: Project, status: ProjectStatus | undefined, job: { state: string } | undefined, filter: StatusFilter) {
  switch (filter) {
    case 'running': return job?.state === 'running' || job?.state === 'queued';
    case 'deployed': return !!status?.ok && status.state === 'deployed';
    case 'missing': return !!status?.ok && status.state === 'missing';
    case 'error': return !!status && !status.ok || job?.state === 'failed';
    default: return true;
  }
}

function StatusBadge({ meta }: { meta: StatusMeta }) {
  return (
    <Badge
      variant="outline"
      className={cn(
        'gap-1.5 border-transparent font-medium',
        meta.tone === 'success' && 'bg-success-soft text-success',
        meta.tone === 'warning' && 'bg-warning-soft text-warning',
        meta.tone === 'danger' && 'bg-danger-soft text-destructive',
        meta.tone === 'accent' && 'bg-accent text-accent-foreground',
        meta.tone === 'neutral' && 'bg-muted text-muted-foreground',
      )}
    >
      <span className={cn('size-1.5 rounded-full', meta.dot)} />
      {meta.label}
    </Badge>
  );
}

const HEALTH_META: Record<HealthState, { label: string; tone: StatusMeta['tone']; dot: string }> = {
  healthy: { label: '健康', tone: 'success', dot: 'bg-success' },
  unhealthy: { label: '不健康', tone: 'danger', dot: 'bg-destructive' },
  unconfigured: { label: '未配健康检查', tone: 'neutral', dot: 'bg-muted-foreground' },
  error: { label: '健康检查失败', tone: 'warning', dot: 'bg-warning' },
  disabled: { label: '检查已关闭', tone: 'neutral', dot: 'bg-muted-foreground' },
};

/**
 * Health is a separate probe from "已部署": the directory existing says nothing
 * about whether the process is alive, which is exactly the complaint that
 * non-web projects never got a real check.
 *
 * 项目配置里「启用健康检查」关掉后不再探测，这里只如实显示「已关闭」。
 */
function HealthBadge({ health }: { health?: ProjectHealth }) {
  if (!health) return null;
  const meta = HEALTH_META[health.state] ?? HEALTH_META.error;
  const title = [
    health.checked_at ? `检查时间：${health.checked_at}` : '',
    health.method_label ? `方式：${health.method_label}` : '',
    health.detail || '',
  ].filter(Boolean).join('\n');
  return (
    <Badge
      variant="outline"
      title={title}
      className={cn(
        'gap-1.5 border-transparent font-medium',
        meta.tone === 'success' && 'bg-success-soft text-success',
        meta.tone === 'warning' && 'bg-warning-soft text-warning',
        meta.tone === 'danger' && 'bg-danger-soft text-destructive',
        meta.tone === 'neutral' && 'bg-muted text-muted-foreground',
      )}
    >
      {health.state === 'disabled' ? <PowerOff className="size-3" /> : <HeartPulse className="size-3" />}
      {meta.label}
    </Badge>
  );
}

async function copyText(value: string) {
  try {
    await navigator.clipboard.writeText(value);
    toast.success('已复制');
  } catch (_) {
    toast.error('复制失败，请手动选择');
  }
}

function ProjectMenu({
  project,
  busy,
}: {
  project: Project;
  busy: boolean;
}) {
  const { runProjectAction, removeProject, refreshHealth, moveProject } = usePanel();
  const { openProject, openHistory } = useAppUI();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label="更多项目操作">
          <MoreHorizontal className="size-4" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-48">
        <DropdownMenuItem onSelect={() => openHistory(project)}>
          <History className="size-4" /> 历史版本
        </DropdownMenuItem>
        <DropdownMenuItem
          disabled={busy || project.health_enabled === false}
          onSelect={() => {
            void refreshHealth(project.id, { fresh: true }).then((result) => {
              if (result.state === 'disabled') {
                toast.error('健康检查已关闭（编辑配置 → 发布与健康检查 → 启用健康检查）');
              } else if (result.state === 'unconfigured') {
                toast.error('没有配置健康检查（编辑配置 → 服务器 → 发布与健康检查）');
              } else if (result.ok) {
                toast.success(`健康检查通过：${result.detail || result.method_label || ''}`);
              } else {
                toast.error(`健康检查未通过：${result.detail || result.state}`);
              }
            });
          }}
        >
          <HeartPulse className="size-4" /> {project.health_enabled === false ? '健康检查已关闭' : '检查健康'}
        </DropdownMenuItem>
        <DropdownMenuItem disabled={busy} onSelect={() => void runProjectAction(project, 'history')}>
          <Server className="size-4" /> 服务器备份
        </DropdownMenuItem>
        <DropdownMenuItem disabled={busy} onSelect={() => void runProjectAction(project, 'package')}>
          <Package className="size-4" /> 仅打包
        </DropdownMenuItem>
        <DropdownMenuItem disabled={busy} onSelect={() => void runProjectAction(project, 'restart')}>
          <Play className="size-4" /> 执行脚本
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        {/* 排序以前是操作行末尾一个孤零零的箭头，在 3 列布局下会被挤到第二行；
            收进这里既省位置，也和「编辑/删除」归到同一组管理操作。 */}
        <DropdownMenuItem onSelect={() => moveProject(project.id, -1)}>
          <ArrowUp className="size-4" /> 上移项目
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => moveProject(project.id, 1)}>
          <ArrowDown className="size-4" /> 下移项目
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => openProject(project)}>
          <Settings2 className="size-4" /> 编辑配置
        </DropdownMenuItem>
        <DropdownMenuItem
          variant="destructive"
          onSelect={() => {
            if (window.confirm(`确定删除项目「${project.name || project.id}」？只删除面板配置，不会改动服务器。`)) {
              void removeProject(project.id).then(() => toast.success('项目已删除')).catch((error) => toast.error(error.message));
            }
          }}
        >
          <Trash2 className="size-4" /> 删除项目
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/**
 * 「查看日志」和「性能诊断」是日常最常点的两个只读入口：以前一个藏在菜单里、
 * 一个要先去日志页再自己选项目。现在都直接在项目上给按钮，跳转时带上项目与主机。
 */
function useProjectQuickActions(project: Project) {
  const navigate = useNavigate();
  const { openDiagnose } = useAppUI();
  const openLogs = useCallback(() => {
    const host = project.hosts?.[0] || '';
    navigate(host
      ? `/logs?project=${encodeURIComponent(project.id)}&host=${encodeURIComponent(host)}`
      : `/logs?project=${encodeURIComponent(project.id)}`);
  }, [navigate, project.id, project.hosts]);
  const openDiagnosis = useCallback(() => openDiagnose(project), [openDiagnose, project]);
  return { openLogs, openDiagnosis };
}

function ProjectCard({
  project,
  index,
  onDragStart,
  onDrop,
}: {
  project: Project;
  index: number;
  onDragStart: (event: DragEvent<HTMLElement>, project: Project) => void;
  onDrop: (event: DragEvent<HTMLElement>, project: Project) => void;
}) {
  const { statuses, health, jobs, historyCounts, runProjectAction } = usePanel();
  const { openProject, openHistory, openRollback } = useAppUI();
  const { openLogs, openDiagnosis } = useProjectQuickActions(project);
  const status = statuses[project.id];
  const projectHealth = health[project.id];
  const job = jobs[project.id];
  const busy = job?.state === 'running' || job?.state === 'queued';
  const meta = statusMeta(project, status, job);
  const version = currentVersion(project, status);
  const hue = hueFor(project.id);

  return (
    <article
      data-project-id={project.id}
      className="group flex min-w-0 flex-col rounded-xl border border-border bg-card p-5 shadow-card transition-all hover:border-border/80 hover:shadow-popover"
      onDragOver={(event) => event.preventDefault()}
      onDrop={(event) => onDrop(event, project)}
    >
      <div className="flex items-start gap-3">
        <div
          className="flex size-11 shrink-0 items-center justify-center rounded-xl border text-sm font-semibold"
          style={{
            backgroundColor: `hsl(${hue} 58% 94%)`,
            borderColor: `hsl(${hue} 42% 88%)`,
            color: `hsl(${hue} 42% 40%)`,
          }}
        >
          {initials(project.name || project.id)}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <h3 className="min-w-24 truncate text-[15px] font-semibold tracking-tight text-foreground">{project.name || project.id}</h3>
            <StatusBadge meta={meta} />
            <HealthBadge health={projectHealth} />
          </div>
          <div className="mt-1.5 flex items-center gap-2 text-xs text-muted-foreground">
            <span className="truncate font-mono text-[11px]" title={project.id}>{project.id}</span>
            <span className="shrink-0 text-border">·</span>
            <button type="button" onClick={() => openHistory(project)} className="inline-flex shrink-0 items-center gap-1 transition-colors hover:text-primary">
              <History className="size-3" /> {historyCounts[project.id] || 0} 个版本
            </button>
          </div>
        </div>
        <div className="flex items-center gap-0.5">
          <button
            type="button"
            draggable
            onDragStart={(event) => onDragStart(event, project)}
            className="flex size-8 cursor-grab items-center justify-center rounded-lg text-muted-foreground opacity-50 transition-all hover:bg-muted hover:text-foreground group-hover:opacity-100 active:cursor-grabbing"
            aria-label="拖动排序"
            title="拖动排序"
          >
            <GripVertical className="size-4" />
          </button>
          <ProjectMenu project={project} busy={!!busy} />
        </div>
      </div>

      <div className="mt-5 rounded-xl border border-border bg-muted/40 p-3.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-medium text-muted-foreground">当前版本</span>
          {version && (
            <button type="button" onClick={() => void copyText(version)} className="rounded p-1 text-muted-foreground transition-colors hover:bg-background hover:text-foreground" aria-label="复制版本号">
              <Copy className="size-3.5" />
            </button>
          )}
        </div>
        {version ? (
          <code className="mt-1.5 block truncate font-mono text-[13px] font-medium text-foreground" title={version}>{version}</code>
        ) : (
          <div className="mt-1.5 text-[13px] text-muted-foreground">{status?.state === 'deployed' ? '已部署，暂无版本记录' : '尚未部署'}</div>
        )}
      </div>

      <div className="mt-4 grid grid-cols-2 gap-4">
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground"><Server className="size-3.5" /> 目标主机</div>
          <div className="mt-1 truncate font-mono text-xs text-foreground" title={(project.hosts || []).join(', ')}>{(project.hosts || []).join(', ') || '—'}</div>
        </div>
        <div className="min-w-0">
          <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground"><Clock3 className="size-3.5" /> 最近发布</div>
          <div className="mt-1 text-xs text-foreground">{project.last_deploy?.time ? formatRelativeTime(project.last_deploy.time) : '—'}</div>
        </div>
      </div>
      <div className="mt-3 flex items-center gap-2 rounded-lg bg-muted/50 px-2.5 py-2 text-[11px] text-muted-foreground">
        <span className="shrink-0 font-medium">部署目录</span>
        <code className="truncate font-mono text-[10.5px]" title={project.remote_root}>{project.remote_root || '—'}</code>
      </div>

      {status && !status.ok && status.error && (
        <div className="mt-3 flex items-start gap-2 rounded-lg bg-danger-soft px-3 py-2 text-xs text-destructive">
          <CircleAlert className="mt-0.5 size-3.5 shrink-0" />
          <span className="line-clamp-2">{status.error}</span>
        </div>
      )}

      {projectHealth && (projectHealth.state === 'unhealthy' || projectHealth.state === 'error') && (
        <div className="mt-3 flex items-start gap-2 rounded-lg bg-danger-soft px-3 py-2 text-xs text-destructive">
          <HeartPulse className="mt-0.5 size-3.5 shrink-0" />
          <span className="line-clamp-2">{projectHealth.detail || '健康检查未通过'}</span>
        </div>
      )}

      {/*
        操作区分两组，视觉上才有主次：
          左组「部署动作」：发布是实心主按钮，演练 / 回滚是同款细边框，统一等高；
          右组「查看动作」：查看日志 / 性能诊断用无边框轻样式，弱化但不抢主操作。
        两组之间一条细竖线分隔，窄屏时线与整组自动换行。
      */}
      <div className="mt-auto flex flex-wrap items-center gap-1.5 pt-5">
        <Button size="sm" disabled={!!busy} className="gap-1.5" onClick={() => void runProjectAction(project, 'deploy')}>
          {busy ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}
          {busy ? '发布中' : '发布'}
        </Button>
        <Button variant="outline" size="sm" className="bg-card" disabled={!!busy} onClick={() => void runProjectAction(project, 'dryrun')}>演练</Button>
        <Button variant="outline" size="sm" className="bg-card" disabled={!!busy} onClick={() => openRollback(project)}>回滚</Button>
        <span className="mx-0.5 hidden h-4 w-px shrink-0 bg-border sm:block" aria-hidden="true" />
        <Button variant="ghost" size="sm" className="gap-1.5 text-muted-foreground hover:text-foreground" onClick={openLogs} title="打开该项目的实时 / 历史日志">
          <ScrollText className="size-3.5" /> 日志
        </Button>
        <Button variant="ghost" size="sm" className="gap-1.5 text-muted-foreground hover:text-foreground" onClick={openDiagnosis} title="采集内存 / GC / 线程栈并给出诊断">
          <Activity className="size-3.5" /> 诊断
        </Button>
      </div>
      <span className="sr-only">第 {index + 1} 个项目</span>
    </article>
  );
}

function ProjectListRow({
  project,
}: {
  project: Project;
}) {
  const { statuses, health, jobs, historyCounts, runProjectAction } = usePanel();
  const { openProject, openHistory, openRollback } = useAppUI();
  const { openLogs, openDiagnosis } = useProjectQuickActions(project);
  const status = statuses[project.id];
  const projectHealth = health[project.id];
  const job = jobs[project.id];
  const busy = job?.state === 'running' || job?.state === 'queued';
  const meta = statusMeta(project, status, job);
  const version = currentVersion(project, status);

  return (
    <div data-project-id={project.id} className="grid grid-cols-1 items-center gap-4 border-b border-border px-4 py-4 last:border-0 md:grid-cols-[minmax(180px,1.2fr)_minmax(160px,1fr)_110px_auto]">
      <div className="flex min-w-0 items-center gap-3">
        <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-accent text-xs font-semibold text-accent-foreground">{initials(project.name || project.id)}</div>
        <div className="min-w-0">
          <div className="truncate text-sm font-semibold text-foreground">{project.name || project.id}</div>
          <button type="button" onClick={() => openHistory(project)} className="mt-0.5 flex items-center gap-1 text-[11px] text-muted-foreground hover:text-primary">
            <span className="font-mono">{project.id}</span><span>·</span><span>{historyCounts[project.id] || 0} 个版本</span>
          </button>
        </div>
      </div>
      <div className="min-w-0">
        <div className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground md:hidden">当前版本</div>
        {version ? <button type="button" onClick={() => void copyText(version)} className="mt-1 block max-w-full truncate font-mono text-xs text-foreground hover:text-primary" title={version}>{version}</button> : <div className="mt-1 text-xs text-muted-foreground">—</div>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <StatusBadge meta={meta} />
        <HealthBadge health={projectHealth} />
      </div>
      <div className="flex flex-wrap items-center gap-1.5 md:justify-end">
        <Button size="sm" className="gap-1.5" disabled={!!busy} onClick={() => void runProjectAction(project, 'deploy')}>{busy ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}发布</Button>
        <Button variant="outline" size="sm" className="bg-card" disabled={!!busy} onClick={() => openRollback(project)}>回滚</Button>
        <span className="mx-0.5 hidden h-4 w-px shrink-0 bg-border sm:block" aria-hidden="true" />
        <Button variant="ghost" size="sm" className="gap-1.5 text-muted-foreground hover:text-foreground" onClick={openLogs} title="查看该项目的实时 / 历史日志"><ScrollText className="size-3.5" />日志</Button>
        <Button variant="ghost" size="sm" className="gap-1.5 text-muted-foreground hover:text-foreground" onClick={openDiagnosis} title="采集内存 / GC / 线程栈并给出诊断"><Activity className="size-3.5" />诊断</Button>
        <Button variant="ghost" size="icon" className="size-8" onClick={() => openProject(project)} aria-label="编辑项目"><Settings2 className="size-4" /></Button>
        <ProjectMenu project={project} busy={!!busy} />
      </div>
    </div>
  );
}

/**
 * One summary per state, and that summary *is* the filter: the numbers used to
 * be printed twice (stat cards + filter chips), so they now live in the control
 * the user actually clicks.
 */
const FILTER_TILES: Record<StatusFilter, { label: string; hint: string; icon: LucideIcon; iconTone: string }> = {
  all: { label: '全部项目', hint: '当前工作区', icon: LayoutGrid, iconTone: 'bg-accent text-primary' },
  running: { label: '运行中', hint: '发布 / 演练任务', icon: Activity, iconTone: 'bg-accent text-primary' },
  deployed: { label: '已部署', hint: '部署目录就位', icon: CircleCheck, iconTone: 'bg-success-soft text-success' },
  missing: { label: '未部署', hint: '目标目录不存在', icon: CircleDashed, iconTone: 'bg-muted text-muted-foreground' },
  error: { label: '查询失败', hint: '查询或发布异常', icon: CircleAlert, iconTone: 'bg-danger-soft text-destructive' },
};

export function ProjectsPage() {
  const { projects, statuses, jobs, loading, error, refreshAll, reorderProject } = usePanel();
  const { openProject } = useAppUI();
  const [searchParams, setSearchParams] = useSearchParams();
  const [query, setQuery] = useState('');
  const [view, setView] = useState<ViewMode>(() => {
    const requested = searchParams.get('view');
    if (requested === 'list' || requested === 'grid' || requested === 'masonry') return requested;
    try { return localStorage.getItem(STORAGE_KEYS.view) === 'list' ? 'list' : 'grid'; } catch (_) { return 'grid'; }
  });
  const filter = (searchParams.get('filter') || 'all') as StatusFilter;
  const [draggingId, setDraggingId] = useState('');

  const counts = useMemo(() => {
    const result = { all: projects.length, running: 0, deployed: 0, missing: 0, error: 0 };
    projects.forEach((project) => {
      const status = statuses[project.id];
      const job = jobs[project.id];
      if (job?.state === 'running' || job?.state === 'queued') result.running++;
      if (status?.ok && status.state === 'deployed') result.deployed++;
      if (status?.ok && status.state === 'missing') result.missing++;
      if ((status && !status.ok) || job?.state === 'failed') result.error++;
    });
    return result;
  }, [projects, statuses, jobs]);

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    return projects.filter((project) => {
      const status = statuses[project.id];
      const matchesSearch = !keyword || [
        project.id,
        project.name,
        (project.hosts || []).join(' '),
        project.remote_root,
        status?.version,
        project.last_deploy?.version,
      ].join(' ').toLowerCase().includes(keyword);
      return matchesSearch && matchesFilter(project, status, jobs[project.id], filter);
    });
  }, [projects, statuses, jobs, query, filter]);

  const focusId = searchParams.get('focus');
  useEffect(() => {
    if (!focusId) return;
    if (filter !== 'all') {
      const params = new URLSearchParams(searchParams);
      params.delete('filter');
      params.set('focus', focusId);
      setSearchParams(params, { replace: true });
    }
    setQuery('');
    const timer = window.setTimeout(() => {
      const element = document.querySelector<HTMLElement>(`[data-project-id="${CSS.escape(focusId)}"]`);
      if (!element) return;
      element.scrollIntoView({ behavior: 'smooth', block: 'center' });
      element.classList.add('ring-2', 'ring-ring', 'ring-offset-2', 'ring-offset-background');
      window.setTimeout(() => element.classList.remove('ring-2', 'ring-ring', 'ring-offset-2', 'ring-offset-background'), 1800);
      const params = new URLSearchParams(searchParams);
      params.delete('focus');
      setSearchParams(params, { replace: true });
    }, 120);
    return () => window.clearTimeout(timer);
  }, [focusId, filter, filtered.length, searchParams, setSearchParams]);

  function changeFilter(next: StatusFilter) {
    const params = new URLSearchParams(searchParams);
    if (next === 'all') params.delete('filter');
    else params.set('filter', next);
    setSearchParams(params, { replace: true });
  }

  function changeView(next: ViewMode) {
    setView(next);
    try { localStorage.setItem(STORAGE_KEYS.view, next); } catch (_) {}
    const params = new URLSearchParams(searchParams);
    if (next === 'list') params.set('view', 'list');
    else params.delete('view');
    setSearchParams(params, { replace: true });
  }

  function dragStart(event: DragEvent<HTMLElement>, project: Project) {
    setDraggingId(project.id);
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', project.id);
  }

  function drop(event: DragEvent<HTMLElement>, project: Project) {
    event.preventDefault();
    const sourceId = event.dataTransfer.getData('text/plain') || draggingId;
    if (sourceId && sourceId !== project.id) {
      reorderProject(sourceId, project.id);
    }
    setDraggingId('');
  }

  return (
    <div className="space-y-6">
      <header className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <span className="flex size-11 shrink-0 items-center justify-center rounded-xl border border-border bg-card text-primary shadow-card">
            <Boxes className="size-5" strokeWidth={1.8} aria-hidden="true" />
          </span>
          <div className="min-w-0 space-y-1">
            <h1 className="text-xl font-semibold tracking-tight text-foreground sm:text-2xl">项目概览</h1>
            <p className="max-w-2xl text-sm leading-6 text-muted-foreground">集中管理部署项目，快速发布、回滚并查看实时状态。</p>
          </div>
        </div>
        <Button onClick={() => openProject(null)}><Plus className="size-4" />新建项目</Button>
      </header>

      {error && (
        <div className="flex items-center justify-between gap-3 rounded-xl border border-destructive/20 bg-danger-soft px-4 py-3 text-sm text-destructive">
          <span>{error}</span>
          <Button variant="outline" size="sm" onClick={() => void refreshAll()}>重试</Button>
        </div>
      )}

      {loading ? (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
            {STATUS_FILTERS.map((value) => <div key={value} className="h-[104px] animate-pulse rounded-xl border border-border bg-card" />)}
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            {[0, 1].map((item) => <div key={item} className="h-80 animate-pulse rounded-xl border border-border bg-card" />)}
          </div>
        </>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5" role="group" aria-label="按状态筛选项目">
            {STATUS_FILTERS.map((value) => {
              const tile = FILTER_TILES[value];
              const Icon = tile.icon;
              const active = filter === value;
              return (
                <button
                  key={value}
                  type="button"
                  onClick={() => changeFilter(value)}
                  aria-pressed={active}
                  className={cn(
                    'flex flex-col rounded-xl border p-4 text-left shadow-card transition-colors',
                    active ? 'border-primary/45 bg-accent' : 'border-border bg-card hover:border-primary/30 hover:bg-muted/40',
                  )}
                >
                  <span className="flex items-start justify-between gap-2">
                    <span className={cn('text-xs font-medium', active ? 'text-accent-foreground' : 'text-muted-foreground')}>{tile.label}</span>
                    <span className={cn('flex size-8 items-center justify-center rounded-lg', tile.iconTone)}><Icon className="size-4" /></span>
                  </span>
                  <span className={cn('mt-3 text-2xl font-semibold leading-none tracking-tight', active ? 'text-primary' : 'text-foreground')}>{counts[value]}</span>
                  <span className="mt-1.5 text-[11px] text-muted-foreground">{tile.hint}</span>
                </button>
              );
            })}
          </div>

          <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
            <div className="relative min-w-0 sm:max-w-xs sm:flex-1">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索项目、主机或版本…" className="pl-9" />
            </div>
            {query.trim() && <span className="text-[11px] text-muted-foreground">找到 {filtered.length} 个项目</span>}
            <div className="ml-auto flex items-center rounded-lg border border-border bg-card p-1">
              <Button variant={view === 'grid' ? 'secondary' : 'ghost'} size="icon" className="size-7" onClick={() => changeView('grid')} aria-label="卡片视图"><LayoutGrid className="size-4" /></Button>
              <Button variant={view === 'list' ? 'secondary' : 'ghost'} size="icon" className="size-7" onClick={() => changeView('list')} aria-label="列表视图"><List className="size-4" /></Button>
            </div>
          </div>
        </>
      )}

      {!loading && (filtered.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-border bg-card px-6 py-20 text-center">
          <div className="flex size-14 items-center justify-center rounded-2xl bg-accent text-accent-foreground"><Search className="size-6" /></div>
          <h2 className="mt-4 text-base font-semibold text-foreground">{projects.length ? '没有匹配的项目' : '还没有项目'}</h2>
          <p className="mt-1 max-w-sm text-sm text-muted-foreground">{projects.length ? '试试其他关键词，或切换状态筛选。' : '新建第一个项目，开始管理你的部署流程。'}</p>
          {!projects.length && <Button className="mt-5" onClick={() => openProject(null)}><Plus className="size-4" />新建项目</Button>}
        </div>
      ) : view === 'grid' ? (
        <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
          {filtered.map((project, index) => <ProjectCard key={project.id} project={project} index={index} onDragStart={dragStart} onDrop={drop} />)}
        </div>
      ) : (
        <div className="overflow-hidden rounded-xl border border-border bg-card shadow-card">
          <div className="hidden grid-cols-[minmax(180px,1.2fr)_minmax(160px,1fr)_110px_auto] gap-4 border-b border-border bg-muted/40 px-4 py-2.5 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground md:grid">
            <span>项目</span><span>当前版本</span><span>状态</span><span className="text-right">操作</span>
          </div>
          {filtered.map((project) => <ProjectListRow key={project.id} project={project} />)}
        </div>
      ))}

    </div>
  );
}

