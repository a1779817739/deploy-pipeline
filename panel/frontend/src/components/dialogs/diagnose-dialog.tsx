import { useEffect, useMemo, useRef, useState } from 'react';
import { Activity, AlertTriangle, ChevronLeft, History, RefreshCw, Sparkles, Square } from 'lucide-react';
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Select,
  Spinner,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/components/ui';
import {
  cancelJob,
  compareDiagnostics,
  loadDiagnostics,
  loadJob,
  previewDiagnosticsAi,
  runDiagnosticsAi,
  startDiagnose,
} from '@/lib/api';
import type {
  DiagnoseRequest,
  DiagnosticsAiPreview,
  DiagnosticsCompareResponse,
  DiagnosticsFinding,
  DiagnosticsHistoMode,
  DiagnosticsReport,
  Project,
} from '@/lib/types';
import { cn } from '@/lib/utils';
import { DiagnosticsHistory } from '@/components/diagnostics-history';

export interface DiagnoseDialogProps {
  project: Project | null;
  open: boolean;
  onOpenChange(open: boolean): void;
}

type Phase = 'form' | 'running' | 'report' | 'history';

const STATE_ORDER = ['RUNNABLE', 'BLOCKED', 'WAITING', 'TIMED_WAITING', 'NEW', 'TERMINATED'];

function mb(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  if (value >= 1024) return `${(value / 1024).toFixed(2)} GB`;
  return `${value.toFixed(0)} MB`;
}

function pct(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return `${value.toFixed(1)}%`;
}

function severityTone(severity: string) {
  if (severity === 'critical') return 'border-destructive/30 bg-danger-soft text-destructive';
  if (severity === 'warning') return 'border-warning/30 bg-warning-soft text-warning';
  return 'border-border bg-muted/40 text-muted-foreground';
}

function FindingCard({ finding }: { finding: DiagnosticsFinding }) {
  return (
    <div className={cn('rounded-xl border p-3', severityTone(finding.severity))}>
      <div className="flex items-start gap-2">
        <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
        <div className="min-w-0">
          <div className="text-sm font-semibold">{finding.title}</div>
          {finding.detail ? <div className="mt-1 text-xs leading-relaxed opacity-90">{finding.detail}</div> : null}
          {finding.suggestion ? <div className="mt-1.5 text-xs leading-relaxed opacity-80">建议：{finding.suggestion}</div> : null}
        </div>
      </div>
    </div>
  );
}

function Stat({
  label,
  value,
  hint,
  tone,
}: {
  label: string;
  value: string;
  hint?: string;
  tone?: string;
}) {
  return (
    <div className="rounded-xl border border-border bg-card p-3">
      <div className="text-[11px] font-medium text-muted-foreground">{label}</div>
      <div className={cn('mt-1 text-lg font-semibold tracking-tight text-foreground', tone)}>{value}</div>
      {hint ? <div className="mt-0.5 truncate text-[11px] text-muted-foreground">{hint}</div> : null}
    </div>
  );
}

function Sparkline({ values, className }: { values: Array<number | null | undefined>; className?: string }) {
  const points = values.map((value) => (value === null || value === undefined ? null : Number(value)));
  const numbers = points.filter((value): value is number => value !== null && Number.isFinite(value));
  if (numbers.length < 2) {
    return <div className={cn('text-xs text-muted-foreground', className)}>数据不足</div>;
  }
  const max = Math.max(...numbers);
  const min = Math.min(...numbers);
  const span = max - min || 1;
  const width = 240;
  const height = 48;
  const step = width / Math.max(1, points.length - 1);
  const coords = points
    .map((value, index) => {
      if (value === null || !Number.isFinite(value)) return null;
      const x = index * step;
      const y = height - ((value - min) / span) * (height - 4) - 2;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .filter(Boolean)
    .join(' ');
  return (
    <svg viewBox={`0 0 ${width} ${height}`} className={cn('h-12 w-full', className)} role="img" aria-label="趋势图">
      <polyline fill="none" stroke="currentColor" strokeWidth="2" points={coords} className="text-primary" />
    </svg>
  );
}

function StateBars({ states }: { states?: Record<string, number> }) {
  const entries = STATE_ORDER
    .map((name) => [name, states?.[name] || 0] as const)
    .filter(([, count]) => count > 0);
  const total = entries.reduce((sum, [, count]) => sum + count, 0);
  if (!total) return <div className="text-xs text-muted-foreground">没有线程状态数据</div>;
  const tones: Record<string, string> = {
    RUNNABLE: 'bg-success',
    BLOCKED: 'bg-destructive',
    WAITING: 'bg-primary',
    TIMED_WAITING: 'bg-warning',
  };
  return (
    <div className="space-y-2">
      <div className="flex h-2 overflow-hidden rounded-full bg-muted">
        {entries.map(([name, count]) => (
          <span key={name} className={cn('h-full', tones[name] || 'bg-muted-foreground')} style={{ width: `${(count / total) * 100}%` }} />
        ))}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
        {entries.map(([name, count]) => (
          <span key={name} className="inline-flex items-center gap-1.5">
            <span className={cn('size-2 rounded-full', tones[name] || 'bg-muted-foreground')} />
            {name} {count}
          </span>
        ))}
      </div>
    </div>
  );
}

function SourceLine({ report }: { report: DiagnosticsReport }) {
  const source = report.source || {};
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
      <Badge variant="outline">JDK {source.jdk || '—'}</Badge>
      <Badge variant="outline">{source.gc || 'GC 未知'}</Badge>
      {source.pid ? <Badge variant="outline">PID {source.pid}</Badge> : null}
      <span>主机 {report.host || '—'}</span>
      <span>窗口 {report.window?.seconds || '—'}s · {report.window?.ticks || 0} 个采样点</span>
      {report.duration ? <span>用时 {report.duration}s</span> : null}
      {report.source?.attach === 'denied' ? <Badge variant="warning">attach 被拒</Badge> : null}
    </div>
  );
}

function ComparePanel({ diff }: { diff: DiagnosticsCompareResponse }) {
  const rows = (diff.rows || []).filter((row) => row.base !== null || row.current !== null);
  const unit = (row: typeof rows[number]) => (row.unit === '%' ? '%' : row.unit === 'MB' ? ' MB' : '');
  const worse = (row: typeof rows[number]) =>
    row.key === 'heap_pct' || row.key === 'heap_used_mb' || row.key === 'old_mb'
      || row.key === 'metaspace_mb' || row.key === 'cpu_pct' || row.key === 'rss_mb'
      || row.key === 'fgc' || row.key === 'gc_time_pct' || row.key === 'threads' || row.key === 'fds';
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
        <span>基线 {diff.base}</span>
        {diff.base_meta?.started ? <span>· {diff.base_meta.started}</span> : null}
        <span>→ 本次 {diff.current_meta?.started || '—'}</span>
      </div>
      <div className="overflow-hidden rounded-xl border border-border">
        <table className="w-full text-left text-xs">
          <thead className="bg-muted/50 text-[11px] text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">指标</th>
              <th className="px-3 py-2 text-right font-medium">上次</th>
              <th className="px-3 py-2 text-right font-medium">本次</th>
              <th className="px-3 py-2 text-right font-medium">变化</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border">
            {rows.map((row) => {
              const up = (row.delta ?? 0) > 0;
              const tone = row.delta === null || row.delta === 0
                ? 'text-muted-foreground'
                : worse(row) === up
                  ? 'text-warning'
                  : 'text-success';
              return (
                <tr key={row.key}>
                  <td className="px-3 py-1.5">{row.label}</td>
                  <td className="px-3 py-1.5 text-right font-mono text-muted-foreground">
                    {row.base === null ? '—' : `${row.base}${unit(row)}`}
                  </td>
                  <td className="px-3 py-1.5 text-right font-mono">
                    {row.current === null ? '—' : `${row.current}${unit(row)}`}
                  </td>
                  <td className={cn('px-3 py-1.5 text-right font-mono', tone)}>
                    {row.delta === null
                      ? '—'
                      : `${row.delta > 0 ? '+' : ''}${row.delta}${unit(row)}${row.pct === null ? '' : ` (${row.pct > 0 ? '+' : ''}${row.pct}%)`}`}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {(diff.findings?.new?.length || diff.findings?.resolved?.length) ? (
        <div className="grid gap-2 md:grid-cols-2">
          {(diff.findings.new || []).length ? (
            <div className="rounded-xl border border-warning/30 bg-warning-soft px-3 py-2 text-[11px] text-warning">
              <div className="font-semibold">新增结论</div>
              {(diff.findings.new || []).map((finding) => <div key={finding.rule}>{finding.title}</div>)}
            </div>
          ) : null}
          {(diff.findings.resolved || []).length ? (
            <div className="rounded-xl border border-border bg-muted/30 px-3 py-2 text-[11px] text-muted-foreground">
              <div className="font-semibold text-success">已消失</div>
              {(diff.findings.resolved || []).map((finding) => <div key={finding.rule}>{finding.title}</div>)}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export function DiagnoseDialog({ project, open, onOpenChange }: DiagnoseDialogProps) {
  const [phase, setPhase] = useState<Phase>('form');
  const [seconds, setSeconds] = useState(15);
  const [intervalMs, setIntervalMs] = useState(1000);
  const [dumps, setDumps] = useState(2);
  const [histo, setHisto] = useState<DiagnosticsHistoMode>('quick');
  const [host, setHost] = useState('');
  const [jobId, setJobId] = useState('');
  const [jobState, setJobState] = useState('');
  const [report, setReport] = useState<DiagnosticsReport | null>(null);
  const [progress, setProgress] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [starting, setStarting] = useState(false);
  const [aiPreview, setAiPreview] = useState<DiagnosticsAiPreview | null>(null);
  const [aiLoading, setAiLoading] = useState(false);
  const [aiError, setAiError] = useState('');
  const [historyKey, setHistoryKey] = useState(0);
  const [viewingHistory, setViewingHistory] = useState(false);
  const [compare, setCompare] = useState<DiagnosticsCompareResponse | null>(null);
  const [compareLoading, setCompareLoading] = useState(false);
  const [compareError, setCompareError] = useState('');
  const cancelled = useRef(false);

  const hosts = project?.hosts || [];

  useEffect(() => {
    if (!open || !project) return;
    setPhase('form');
    setJobId('');
    setJobState('');
    setReport(null);
    setProgress([]);
    setError('');
    setStarting(false);
    setAiPreview(null);
    setAiError('');
    setAiLoading(false);
    setViewingHistory(false);
    setCompare(null);
    setCompareError('');
    setCompareLoading(false);
    setSeconds(15);
    setIntervalMs(1000);
    setDumps(2);
    setHisto('quick');
    setHost(hosts[0] || '');
  }, [open, project?.id]);

  useEffect(() => {
    if (phase !== 'running' || !jobId) return;
    cancelled.current = false;
    let timer = 0;

    const tick = async () => {
      try {
        const [job, diag] = await Promise.all([
          loadJob(jobId),
          loadDiagnostics(jobId).catch(() => null),
        ]);
        if (cancelled.current) return;
        setJobState(job.state);
        setProgress(job.lines.slice(-8));
        if (diag) setReport(diag);
        if (job.state !== 'queued' && job.state !== 'running') {
          const final = await loadDiagnostics(jobId).catch(() => null);
          if (!cancelled.current) {
            if (final) {
              setReport(final);
            } else {
              setError('诊断作业结束，但没有生成报告；请到「最近活动 → 作业日志」查看采集输出。');
            }
            setViewingHistory(false);
            setHistoryKey((value) => value + 1);
            setPhase('report');
          }
          return;
        }
      } catch (loadError) {
        if (!cancelled.current) {
          setError(loadError instanceof Error ? loadError.message : String(loadError));
        }
      }
      timer = window.setTimeout(() => void tick(), 1000);
    };

    void tick();
    return () => {
      cancelled.current = true;
      window.clearTimeout(timer);
    };
  }, [phase, jobId]);

  const series = report?.series || [];
  const heapPct = report?.jvm?.heap?.pct;
  const oldPct = useMemo(() => {
    const used = report?.jvm?.regions?.old_mb;
    const capacity = report?.jvm?.regions?.old_capacity_mb;
    if (used === null || used === undefined || !capacity) return null;
    return (used / capacity) * 100;
  }, [report]);
  const findings = useMemo(() => report?.findings || [], [report]);

  async function start() {
    if (!project) return;
    setStarting(true);
    setError('');
    setReport(null);
    setProgress([]);
    setAiPreview(null);
    setAiError('');
    setAiLoading(false);
    try {
      const payload: DiagnoseRequest = {
        seconds,
        interval_ms: intervalMs,
        dumps,
        histo,
        host: host || hosts[0] || '',
      };
      const response = await startDiagnose(project.id, payload);
      setJobId(response.job);
      setJobState(response.state);
      setPhase('running');
    } catch (startError) {
      setError(startError instanceof Error ? startError.message : String(startError));
    } finally {
      setStarting(false);
    }
  }

  async function cancel() {
    if (jobId) {
      await cancelJob(jobId).catch(() => undefined);
    }
    setPhase('form');
    setJobId('');
    setReport(null);
    setProgress([]);
    setAiPreview(null);
    setAiError('');
    setAiLoading(false);
    setCompare(null);
    setCompareError('');
    setViewingHistory(false);
    setHistoryKey((value) => value + 1);
  }

  /** 从历史列表打开一份旧报告：只读回看，不会重新采集。 */
  async function openHistoryReport(id: string) {
    setError('');
    setAiPreview(null);
    setAiError('');
    setCompare(null);
    setCompareError('');
    setViewingHistory(true);
    setJobId(id);
    setJobState('');
    setPhase('report');
    try {
      const loaded = await loadDiagnostics(id);
      setReport(loaded);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : String(loadError));
      setReport(null);
    }
  }

  async function loadCompare() {
    if (!jobId) return;
    setCompareLoading(true);
    setCompareError('');
    try {
      setCompare(await compareDiagnostics(jobId));
    } catch (compareLoadError) {
      setCompare(null);
      setCompareError(compareLoadError instanceof Error ? compareLoadError.message : String(compareLoadError));
    } finally {
      setCompareLoading(false);
    }
  }

  async function previewAi() {
    if (!jobId) return;
    setAiLoading(true);
    setAiError('');
    try {
      const preview = await previewDiagnosticsAi(jobId);
      setAiPreview(preview);
      if (!preview.enabled) {
        setAiError(preview.reason || 'LLM 未启用或未配置 API Key');
      }
    } catch (previewError) {
      setAiError(previewError instanceof Error ? previewError.message : String(previewError));
    } finally {
      setAiLoading(false);
    }
  }

  async function runAi(force = false) {
    if (!jobId) return;
    setAiLoading(true);
    setAiError('');
    try {
      const response = await runDiagnosticsAi(jobId, force);
      setReport((current) => (current ? { ...current, ai: response.ai } : current));
      setAiPreview(null);
    } catch (runError) {
      setAiError(runError instanceof Error ? runError.message : String(runError));
    } finally {
      setAiLoading(false);
    }
  }

  const title = project ? `${project.name || project.id} · 性能诊断` : '性能诊断';

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next && phase === 'running') void cancel();
        onOpenChange(next);
      }}
    >
      <DialogContent
        size="xl"
        className="flex max-h-[calc(100dvh_-_1rem)] flex-col gap-0 overflow-hidden p-0 sm:max-h-[calc(100dvh_-_2rem)] sm:max-w-5xl"
      >
        <DialogHeader className="shrink-0 border-b border-border px-4 py-4 pr-12 text-left sm:px-6 sm:py-5">
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle className="flex items-center gap-2">
              <Activity className="size-4 text-primary" aria-hidden="true" />
              {title}
            </DialogTitle>
            {phase === 'running' ? <Badge variant="warning">{jobState || '采集中'}</Badge> : null}
            {phase === 'report' && report?.partial ? <Badge variant="warning">部分结果</Badge> : null}
            {report?.source?.attach === 'denied' ? <Badge variant="destructive">attach 被拒</Badge> : null}
            {phase === 'form' || phase === 'report' ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="ml-auto mr-7"
                onClick={() => setPhase('history')}
              >
                <History aria-hidden="true" /> 历史
              </Button>
            ) : null}
          </div>
          <DialogDescription className="break-words">
            对运行中的 JVM 做一次按需采样：内存、GC、CPU、线程栈和对象直方图。
            诊断期间项目不能发布；每次默认 15 秒。
          </DialogDescription>
        </DialogHeader>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4 sm:px-6 sm:py-5">
          {error ? (
            <div className="mb-4 rounded-xl border border-destructive/20 bg-danger-soft px-3 py-2 text-sm text-destructive">
              {error}
            </div>
          ) : null}

          {phase === 'form' ? (
            <div className="space-y-5">
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="space-y-1.5 text-sm">
                  <span className="font-medium text-foreground">采样时长</span>
                  <Select value={String(seconds)} onChange={(event) => setSeconds(Number(event.target.value))}>
                    <option value="5">5 秒（快速看当前状态）</option>
                    <option value="15">15 秒（推荐）</option>
                    <option value="30">30 秒（看 GC 趋势）</option>
                    <option value="60">60 秒（最长）</option>
                  </Select>
                </label>
                <label className="space-y-1.5 text-sm">
                  <span className="font-medium text-foreground">采样间隔</span>
                  <Select value={String(intervalMs)} onChange={(event) => setIntervalMs(Number(event.target.value))}>
                    <option value="1000">1 秒</option>
                    <option value="500">0.5 秒</option>
                    <option value="2000">2 秒</option>
                    <option value="5000">5 秒</option>
                  </Select>
                </label>
                <label className="space-y-1.5 text-sm">
                  <span className="font-medium text-foreground">线程栈次数</span>
                  <Select value={String(dumps)} onChange={(event) => setDumps(Number(event.target.value))}>
                    <option value="1">1 次（开始）</option>
                    <option value="2">2 次（开始 + 结束，推荐）</option>
                    <option value="3">3 次（开始 + 中间 + 结束）</option>
                  </Select>
                </label>
                <label className="space-y-1.5 text-sm">
                  <span className="font-medium text-foreground">对象直方图</span>
                  <Select value={histo} onChange={(event) => setHisto(event.target.value as DiagnosticsHistoMode)}>
                    <option value="off">关闭</option>
                    <option value="quick">近似（jmap -histo，推荐）</option>
                    <option value="live">准确（会触发一次 Full GC）</option>
                  </Select>
                </label>
                {hosts.length > 1 ? (
                  <label className="space-y-1.5 text-sm sm:col-span-2">
                    <span className="font-medium text-foreground">目标主机</span>
                    <Select value={host} onChange={(event) => setHost(event.target.value)}>
                      {hosts.map((item) => <option key={item} value={item}>{item}</option>)}
                    </Select>
                  </label>
                ) : null}
              </div>

              {histo === 'live' ? (
                <div className="rounded-xl border border-warning/30 bg-warning-soft px-3 py-2 text-xs leading-relaxed text-warning">
                  live 直方图会触发一次 Full GC，可能造成短暂停顿。每次诊断最多 1 次，同项目 30 分钟冷却。
                </div>
              ) : null}

              <div className="rounded-xl border border-border bg-muted/30 px-3 py-3 text-xs leading-relaxed text-muted-foreground">
                目标机需要是 Linux，并且能找到该进程自己的 jcmd/jstat；只有 JRE 时会降级为进程指标 + 一次
                SIGQUIT 线程栈。报告会写到 <code className="font-mono">panel/data/diag/</code>，不自动发给 LLM。
              </div>

              <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-card px-3 py-2.5">
                <History className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
                <div className="min-w-0 flex-1 text-xs text-muted-foreground">
                  每次诊断的报告都会保留，可以随时回看或和上次对比。
                </div>
                <Button type="button" variant="outline" size="sm" onClick={() => setPhase('history')}>
                  <History aria-hidden="true" /> 历史诊断
                </Button>
              </div>
            </div>
          ) : null}

          {phase === 'history' ? (
            <DiagnosticsHistory
              projectId={project?.id || ''}
              currentJobId={jobId || undefined}
              refreshKey={historyKey}
              onOpen={(id) => void openHistoryReport(id)}
            />
          ) : null}

          {phase === 'running' ? (
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
                <Stat label="堆使用率" value={pct(heapPct)} hint={report?.jvm?.heap ? `${mb(report.jvm.heap.used_mb)} / ${mb(report.jvm.heap.max_mb)}` : '等待数据'} tone={heapPct && heapPct >= 85 ? 'text-destructive' : undefined} />
                <Stat label="进程 RSS" value={mb(report?.process?.rss_mb)} hint={`${report?.process?.threads ?? '—'} 个线程`} />
                <Stat label="CPU" value={pct(report?.process?.cpu_pct)} hint={`load ${report?.system?.load1 ?? '—'}`} />
                <Stat label="Old 区" value={mb(report?.jvm?.regions?.old_mb)} hint={pct(oldPct)} />
                <Stat label="GC 时间占比" value={pct(report?.jvm?.gc?.gc_time_pct)} hint={`FGC ${report?.jvm?.gc_delta?.fgc ?? '—'}`} />
                <Stat label="状态" value={jobState || '采集中'} hint={`${report?.window?.ticks || 0} 个采样点`} />
              </div>
              <div className="grid gap-3 lg:grid-cols-2">
                <div className="rounded-xl border border-border bg-card p-3">
                  <div className="mb-1 text-xs font-medium text-muted-foreground">堆使用趋势</div>
                  <Sparkline values={series.map((row) => row.heap_used_mb)} />
                </div>
                <div className="rounded-xl border border-border bg-card p-3">
                  <div className="mb-1 text-xs font-medium text-muted-foreground">CPU 趋势</div>
                  <Sparkline values={series.map((row) => row.cpu_pct)} />
                </div>
              </div>
              <div className="rounded-xl border border-border bg-muted/30 p-3">
                <div className="mb-2 text-xs font-medium text-muted-foreground">采集进度</div>
                <pre className="max-h-40 overflow-auto whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-foreground">
                  {progress.length ? progress.join('\n') : '等待第一组采样…'}
                </pre>
              </div>
            </div>
          ) : null}

          {phase === 'report' ? (
            <div className="space-y-4">
              {viewingHistory ? (
                <div className="flex flex-wrap items-center gap-2 rounded-xl border border-primary/20 bg-primary/5 px-3 py-2 text-xs text-foreground">
                  <History className="size-3.5 shrink-0 text-primary" aria-hidden="true" />
                  <span className="min-w-0 flex-1">
                    历史报告只读回看{report?.started ? `（${report.started}）` : ''}，不会重新采集。
                  </span>
                  <Button type="button" variant="ghost" size="sm" onClick={() => setPhase('history')}>
                    <ChevronLeft aria-hidden="true" /> 返回列表
                  </Button>
                </div>
              ) : null}
              {report ? <SourceLine report={report} /> : null}
              {report?.error ? (
                <div className="rounded-xl border border-warning/30 bg-warning-soft px-3 py-2 text-xs text-warning">
                  {report.error}
                </div>
              ) : null}
              {findings.length ? (
                <div className="grid gap-2 md:grid-cols-2">
                  {findings.map((finding) => <FindingCard key={`${finding.rule}-${finding.title}`} finding={finding} />)}
                </div>
              ) : (
                <div className="rounded-xl border border-border bg-muted/30 px-3 py-2 text-sm text-muted-foreground">
                  没有命中规则，报告里的指标仍可查看。
                </div>
              )}

              <div className="rounded-xl border border-border bg-card p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <History className="size-4 text-primary" aria-hidden="true" />
                  <span className="text-sm font-semibold text-foreground">与上次对比</span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="ml-auto"
                    disabled={compareLoading || !jobId}
                    onClick={() => void loadCompare()}
                  >
                    {compareLoading ? <Spinner aria-hidden="true" /> : <History aria-hidden="true" />}
                    {compare ? '重新对比' : '开始对比'}
                  </Button>
                </div>
                <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                  自动选同项目、同主机、比这份更早的最近一份报告作基线。
                </p>
                {compareError ? (
                  <div className="mt-2 rounded-lg border border-warning/30 bg-warning-soft px-2.5 py-2 text-[11px] text-warning">
                    {compareError}
                  </div>
                ) : null}
                {compare ? <div className="mt-3"><ComparePanel diff={compare} /></div> : null}
              </div>

              <div className="rounded-xl border border-border bg-card p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Sparkles className="size-4 text-primary" aria-hidden="true" />
                  <span className="text-sm font-semibold text-foreground">AI 解读</span>
                  {report?.ai?.model ? <Badge variant="outline">{report.ai.model}</Badge> : null}
                  {report?.ai?.summary ? <Badge variant="secondary">AI 生成，需人工确认</Badge> : null}
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="ml-auto"
                    disabled={aiLoading || !jobId}
                    onClick={() => void previewAi()}
                  >
                    {aiLoading ? <Spinner aria-hidden="true" /> : <Sparkles aria-hidden="true" />}
                    {report?.ai?.summary ? '重新解读' : 'AI 解读'}
                  </Button>
                </div>
                <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
                  只发送脱敏后的指标、规则和热点栈；不含 heap dump、原始日志、源码或命令行参数。
                </p>
                {aiError ? (
                  <div className="mt-2 rounded-lg border border-warning/30 bg-warning-soft px-2.5 py-2 text-[11px] text-warning">
                    {aiError}
                  </div>
                ) : null}

                {aiPreview ? (
                  <div className="mt-3 space-y-2">
                    <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                      <span>将发送 {aiPreview.bytes} 字节</span>
                      <span>模型 {aiPreview.model || '—'}</span>
                      <span>不含 heap dump / 原始日志 / 源码</span>
                    </div>
                    {!aiPreview.enabled ? (
                      <div className="rounded-lg border border-warning/30 bg-warning-soft px-2.5 py-2 text-[11px] text-warning">
                        {aiPreview.reason || 'LLM 未启用'}
                      </div>
                    ) : null}
                    <pre className="max-h-56 overflow-auto rounded-lg border border-border bg-muted/30 p-3 font-mono text-[10.5px] leading-relaxed text-foreground">
                      {JSON.stringify(aiPreview.evidence, null, 2)}
                    </pre>
                    <div className="flex justify-end gap-2">
                      <Button type="button" variant="ghost" size="sm" onClick={() => setAiPreview(null)}>取消</Button>
                      <Button
                        type="button"
                        size="sm"
                        disabled={!aiPreview.enabled || aiLoading}
                        onClick={() => void runAi(true)}
                      >
                        {aiLoading ? <Spinner aria-hidden="true" /> : <Sparkles aria-hidden="true" />}
                        确认发送
                      </Button>
                    </div>
                  </div>
                ) : report?.ai?.summary || report?.ai?.error ? (
                  <div className="mt-3 space-y-2">
                    {report.ai?.summary ? (
                      <p className="text-sm leading-relaxed text-foreground">{report.ai.summary}</p>
                    ) : null}
                    {(report.ai?.hypotheses || []).map((hypothesis, index) => (
                      <div key={`${hypothesis.cause}-${index}`} className="rounded-lg border border-border bg-muted/30 p-2.5">
                        <div className="flex items-start justify-between gap-2">
                          <div className="text-xs font-medium text-foreground">{hypothesis.cause}</div>
                          {typeof hypothesis.confidence === 'number' ? (
                            <Badge variant="outline">{Math.round(hypothesis.confidence * 100)}%</Badge>
                          ) : null}
                        </div>
                        {hypothesis.evidence?.length ? (
                          <div className="mt-1 font-mono text-[10px] text-muted-foreground">
                            {hypothesis.evidence.join(' · ')}
                          </div>
                        ) : null}
                        {hypothesis.verify ? (
                          <div className="mt-1 text-[11px] text-muted-foreground">验证：{hypothesis.verify}</div>
                        ) : null}
                      </div>
                    ))}
                    {(report.ai?.next_steps || []).length ? (
                      <div className="text-[11px] leading-relaxed text-muted-foreground">
                        下一步：{(report.ai?.next_steps || []).join('；')}
                      </div>
                    ) : null}
                    {(report.ai?.unknowns || []).length ? (
                      <div className="text-[11px] leading-relaxed text-muted-foreground">
                        不确定：{(report.ai?.unknowns || []).join('；')}
                      </div>
                    ) : null}
                    {report.ai?.error ? (
                      <div className="text-[11px] text-warning">{report.ai.error}</div>
                    ) : null}
                  </div>
                ) : null}
              </div>

              <Tabs defaultValue="overview" className="space-y-3">
                <TabsList className="flex-wrap">
                  <TabsTrigger value="overview">概览</TabsTrigger>
                  <TabsTrigger value="memory">内存</TabsTrigger>
                  <TabsTrigger value="gc">GC</TabsTrigger>
                  <TabsTrigger value="threads">线程</TabsTrigger>
                  <TabsTrigger value="system">系统</TabsTrigger>
                </TabsList>

                <TabsContent value="overview" className="space-y-3">
                  <div className="grid grid-cols-2 gap-3 lg:grid-cols-3">
                    <Stat label="堆使用率" value={pct(report?.jvm?.heap?.pct)} hint={report?.jvm?.heap ? `${mb(report.jvm.heap.used_mb)} / ${mb(report.jvm.heap.max_mb)}` : '—'} />
                    <Stat label="进程 RSS" value={mb(report?.process?.rss_mb)} hint={`${report?.process?.threads ?? '—'} 个线程`} />
                    <Stat label="CPU" value={pct(report?.process?.cpu_pct)} hint={`${report?.system?.cores ?? '—'} 核 · load ${report?.system?.load1 ?? '—'}`} />
                    <Stat label="Full GC（窗口内）" value={String(report?.jvm?.gc_delta?.fgc ?? '—')} hint={`累计 ${report?.jvm?.gc?.fgc ?? '—'} 次`} />
                    <Stat label="GC 时间占比" value={pct(report?.jvm?.gc?.gc_time_pct)} />
                    <Stat label="打开 FD" value={report?.process?.fds !== null && report?.process?.fds !== undefined ? String(report.process.fds) : '—'} hint={report?.process?.fd_limit ? `上限 ${report.process.fd_limit}` : ''} />
                  </div>
                  <div className="grid gap-3 lg:grid-cols-2">
                    <div className="rounded-xl border border-border bg-card p-3">
                      <div className="mb-1 text-xs font-medium text-muted-foreground">堆使用趋势</div>
                      <Sparkline values={series.map((row) => row.heap_used_mb)} />
                    </div>
                    <div className="rounded-xl border border-border bg-card p-3">
                      <div className="mb-1 text-xs font-medium text-muted-foreground">线程状态</div>
                      <StateBars states={report?.threads?.states || report?.jvm?.threads?.states} />
                    </div>
                  </div>
                </TabsContent>

                <TabsContent value="memory" className="space-y-3">
                  <div className="grid gap-3 lg:grid-cols-2">
                    <div className="rounded-xl border border-border bg-card p-3">
                      <div className="mb-2 text-xs font-medium text-muted-foreground">堆分区</div>
                      <div className="space-y-1 text-xs">
                        <div className="flex justify-between gap-2"><span>Eden</span><span className="font-mono">{mb(report?.jvm?.regions?.eden_mb)}</span></div>
                        <div className="flex justify-between gap-2"><span>Old</span><span className="font-mono">{mb(report?.jvm?.regions?.old_mb)}</span></div>
                        <div className="flex justify-between gap-2"><span>Survivor</span><span className="font-mono">{mb(report?.jvm?.regions?.survivor_mb)}</span></div>
                        <div className="flex justify-between gap-2"><span>Metaspace</span><span className="font-mono">{mb(report?.jvm?.nonheap?.metaspace_mb)}</span></div>
                      </div>
                    </div>
                    <div className="rounded-xl border border-border bg-card p-3">
                      <div className="mb-2 text-xs font-medium text-muted-foreground">直方图模式</div>
                      <div className="text-sm">{report?.memory?.histo_mode || '未采集（off 或没有 jmap）'}</div>
                      <div className="mt-1 text-[11px] text-muted-foreground">
                        浅堆 = 对象自身大小，不含引用链；retained/泄漏结论需要 heap dump + MAT。
                      </div>
                    </div>
                  </div>
                  {report?.memory?.top_classes?.length ? (
                    <div className="overflow-hidden rounded-xl border border-border">
                      <table className="w-full text-left text-xs">
                        <thead className="bg-muted/50 text-[11px] text-muted-foreground">
                          <tr><th className="px-3 py-2 font-medium">类</th><th className="px-3 py-2 text-right font-medium">实例</th><th className="px-3 py-2 text-right font-medium">浅堆</th><th className="px-3 py-2 text-right font-medium">占堆</th></tr>
                        </thead>
                        <tbody className="divide-y divide-border">
                          {(report.memory.top_classes || []).slice(0, 15).map((item) => (
                            <tr key={item.class}>
                              <td className="max-w-[420px] truncate px-3 py-1.5 font-mono text-[11px]" title={item.class}>{item.display || item.class}</td>
                              <td className="px-3 py-1.5 text-right font-mono">{item.instances}</td>
                              <td className="px-3 py-1.5 text-right font-mono">{mb((item.bytes || 0) / 1024 / 1024)}</td>
                              <td className="px-3 py-1.5 text-right font-mono">{pct(item.pct)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <div className="rounded-xl border border-dashed border-border px-3 py-6 text-center text-xs text-muted-foreground">
                      没有类直方图。可能是 histo=off、目标机没有 jmap，或 JRE 降级。
                    </div>
                  )}
                  {report?.memory?.growing?.length ? (
                    <div className="rounded-xl border border-border bg-card p-3">
                      <div className="mb-2 text-xs font-medium text-muted-foreground">较上次诊断增长最快</div>
                      <div className="space-y-1 text-xs">
                        {(report.memory.growing || []).slice(0, 8).map((item) => (
                          <div key={item.class} className="flex items-center justify-between gap-2">
                            <span className="truncate font-mono text-[11px]" title={item.class}>{item.display || item.class}</span>
                            <span className="shrink-0 font-mono text-warning">+{mb((item.bytes_delta || 0) / 1024 / 1024)}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : null}
                </TabsContent>

                <TabsContent value="gc" className="space-y-3">
                  <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                    <Stat label="Young GC" value={String(report?.jvm?.gc?.ygc ?? '—')} hint={`${report?.jvm?.gc?.ygct_ms ?? 0} ms`} />
                    <Stat label="Full GC" value={String(report?.jvm?.gc?.fgc ?? '—')} hint={`${report?.jvm?.gc?.fgct_ms ?? 0} ms`} />
                    <Stat label="窗口内 FGC" value={String(report?.jvm?.gc_delta?.fgc ?? '—')} hint={`${report?.jvm?.gc_delta?.fgct_ms ?? 0} ms`} />
                    <Stat label="GC 时间占比" value={pct(report?.jvm?.gc?.gc_time_pct)} />
                  </div>
                  <div className="rounded-xl border border-border bg-card p-3">
                    <div className="mb-1 text-xs font-medium text-muted-foreground">GC 累计时间趋势（ms）</div>
                    <Sparkline values={series.map((row) => row.gc_ms)} />
                  </div>
                </TabsContent>

                <TabsContent value="threads" className="space-y-3">
                  <div className="rounded-xl border border-border bg-card p-3">
                    <div className="mb-2 flex items-center justify-between gap-2 text-xs text-muted-foreground">
                      <span>线程状态</span>
                      <span>{report?.threads?.threads_total ?? report?.jvm?.threads?.live ?? '—'} 个线程</span>
                    </div>
                    <StateBars states={report?.threads?.states || report?.jvm?.threads?.states} />
                  </div>

                  {(report?.threads?.deadlocks || []).length ? (
                    <div className="space-y-2">
                      {(report?.threads?.deadlocks || []).map((deadlock, index) => (
                        <div key={index} className="rounded-xl border border-destructive/30 bg-danger-soft px-3 py-2 text-xs text-destructive">
                          死锁：{(deadlock.threads || []).join(' / ') || 'jstack 报告了死锁'}
                        </div>
                      ))}
                    </div>
                  ) : null}

                  <div className="grid gap-3 lg:grid-cols-2">
                    <div className="rounded-xl border border-border bg-card p-3">
                      <div className="mb-2 text-xs font-medium text-muted-foreground">热点方法（按样本）</div>
                      <div className="space-y-1">
                        {(report?.threads?.hot_methods || []).slice(0, 10).map((item) => (
                          <div key={item.frame} className="flex items-start justify-between gap-2 text-[11px]">
                            <span className={cn('truncate font-mono', item.app ? 'text-foreground' : 'text-muted-foreground')} title={item.frame}>{item.frame}</span>
                            <span className="shrink-0 font-mono text-muted-foreground">{item.samples} ×</span>
                          </div>
                        ))}
                        {!(report?.threads?.hot_methods || []).length ? <div className="text-xs text-muted-foreground">没有线程栈数据</div> : null}
                      </div>
                    </div>
                    <div className="rounded-xl border border-border bg-card p-3">
                      <div className="mb-2 text-xs font-medium text-muted-foreground">锁竞争 / Top CPU</div>
                      <div className="space-y-1.5">
                        {(report?.threads?.locks || []).slice(0, 5).map((lock) => (
                          <div key={lock.lock} className="text-[11px]">
                            <span className={cn('font-mono', (lock.blocked || 0) > 0 ? 'text-warning' : 'text-muted-foreground')}>
                              {(lock.blocked || 0) > 0 ? `${lock.blocked} 个阻塞` : `${lock.parked || lock.waiters} 个等待`}
                            </span>
                            <span className="ml-2 font-mono text-muted-foreground">{lock.lock}</span>
                            {lock.owner ? <span className="ml-1 text-muted-foreground">持有者 {lock.owner}</span> : null}
                          </div>
                        ))}
                        {(report?.threads?.top_cpu || []).slice(0, 5).map((thread) => (
                          <div key={`${thread.nid}-${thread.name}`} className="truncate text-[11px]">
                            <span className="font-mono text-primary">{pct(thread.cpu_pct)}</span>
                            <span className="ml-2">{thread.name}</span>
                          </div>
                        ))}
                        {!(report?.threads?.locks || []).length && !(report?.threads?.top_cpu || []).length ? <div className="text-xs text-muted-foreground">没有锁/CPU 数据</div> : null}
                      </div>
                    </div>
                  </div>
                </TabsContent>

                <TabsContent value="system" className="space-y-3">
                  <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                    <Stat label="load1 / 5 / 15" value={`${report?.system?.load1 ?? '—'} / ${report?.system?.load5 ?? '—'} / ${report?.system?.load15 ?? '—'}`} hint={`${report?.system?.cores ?? '—'} 核`} />
                    <Stat label="系统内存" value={mb(report?.system?.mem_available_mb)} hint={`总 ${mb(report?.system?.mem_total_mb)}`} />
                    <Stat label="Swap" value={mb(report?.system?.swap_used_mb)} />
                    <Stat label="磁盘" value={pct(report?.system?.disk?.used_pct)} hint={report?.system?.disk?.path || ''} />
                  </div>
                  <div className="rounded-xl border border-border bg-card p-3">
                    <div className="mb-1 text-xs font-medium text-muted-foreground">RSS 趋势</div>
                    <Sparkline values={series.map((row) => row.rss_mb)} />
                  </div>
                </TabsContent>
              </Tabs>

              {!report && !error ? (
                <div className="flex items-center gap-2 text-sm text-muted-foreground">
                  <Spinner aria-hidden="true" /> 读取报告…
                </div>
              ) : null}
            </div>
          ) : null}
        </div>

        <DialogFooter className="shrink-0 flex-wrap border-t border-border bg-muted/20 px-4 py-3 sm:px-6">
          {phase === 'history' ? (
            <>
              <Button type="button" variant="ghost" size="sm" onClick={() => setPhase('form')}>
                <ChevronLeft aria-hidden="true" /> 返回
              </Button>
              <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>关闭</Button>
            </>
          ) : null}
          {phase === 'form' ? (
            <>
              <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>取消</Button>
              <Button type="button" size="sm" disabled={starting || !project} onClick={() => void start()}>
                {starting ? <Spinner aria-hidden="true" /> : <Activity aria-hidden="true" />}
                开始诊断
              </Button>
            </>
          ) : null}
          {phase === 'running' ? (
            <>
              <Button type="button" variant="ghost" size="sm" onClick={() => void cancel()}>
                <Square aria-hidden="true" /> 中止
              </Button>
              <Button type="button" variant="outline" size="sm" disabled>
                <RefreshCw className="animate-spin" aria-hidden="true" /> 采集中
              </Button>
            </>
          ) : null}
          {phase === 'report' ? (
            <>
              {viewingHistory ? (
                <Button type="button" variant="ghost" size="sm" onClick={() => setPhase('history')}>
                  <History aria-hidden="true" /> 历史列表
                </Button>
              ) : (
                <Button type="button" variant="ghost" size="sm" onClick={() => { setPhase('form'); setReport(null); setJobId(''); setCompare(null); setCompareError(''); }}>
                  <RefreshCw aria-hidden="true" /> 再采一次
                </Button>
              )}
              <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>关闭</Button>
            </>
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
