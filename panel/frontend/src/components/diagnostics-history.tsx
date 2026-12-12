import { useCallback, useEffect, useMemo, useState } from 'react';
import { Activity, AlertTriangle, ChevronLeft, ChevronRight, Clock, RefreshCw, Search } from 'lucide-react';
import { Badge, Button, EmptyState, Input, Select, Spinner } from '@/components/ui';
import { loadDiagnosticsList } from '@/lib/api';
import { formatDateTime, formatRelativeTime } from '@/lib/format';
import type { DiagnosticsMeta } from '@/lib/types';
import { cn } from '@/lib/utils';

const PAGE_SIZE = 20;

const SEVERITY_OPTIONS = [
  { value: '', label: '全部级别' },
  { value: 'critical', label: '只看严重' },
  { value: 'warning', label: '只看警告' },
  { value: 'warning,critical', label: '严重 + 警告' },
];

function severityVariant(severity: string) {
  if (severity === 'critical') return 'destructive' as const;
  if (severity === 'warning') return 'warning' as const;
  return 'secondary' as const;
}

function severityLabel(severity: string) {
  if (severity === 'critical') return '严重';
  if (severity === 'warning') return '警告';
  if (!severity) return '正常';
  return severity;
}

export interface DiagnosticsHistoryProps {
  projectId: string;
  /** 当前报告 id：命中时高亮，避免自己和自己对比。 */
  currentJobId?: string;
  disabled?: boolean;
  onOpen(jobId: string): void;
  /** 刷新列表的触发器变化时重新拉取（例如刚跑完一次诊断）。 */
  refreshKey?: number;
}

/** 性能诊断「历史」视图：列出已落盘的报告，点开只读回看。 */
export function DiagnosticsHistory({
  projectId,
  currentJobId,
  disabled,
  onOpen,
  refreshKey = 0,
}: DiagnosticsHistoryProps) {
  const [items, setItems] = useState<DiagnosticsMeta[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [severity, setSeverity] = useState('');
  const [keyword, setKeyword] = useState('');
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const response = await loadDiagnosticsList(projectId, {
        limit: PAGE_SIZE,
        offset,
        severity: severity || undefined,
        q: query || undefined,
      });
      setItems(response.items || []);
      setTotal(typeof response.total === 'number' ? response.total : (response.items || []).length);
    } catch (loadError) {
      setError(loadError instanceof Error ? loadError.message : String(loadError));
      setItems([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, [projectId, offset, severity, query]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  // 过滤条件变化时回到第一页，避免停留在越界的页码
  useEffect(() => {
    setOffset(0);
  }, [severity, query]);

  const page = Math.floor(offset / PAGE_SIZE) + 1;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const hasPrev = offset > 0;
  const hasNext = offset + PAGE_SIZE < total;

  const subtitle = useMemo(() => {
    if (loading) return '加载中…';
    if (!total) return '';
    return `共 ${total} 份 · 第 ${page} / ${pages} 页`;
  }, [loading, total, page, pages]);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Select
          value={severity}
          onChange={(event) => setSeverity(event.target.value)}
          containerClassName="w-auto min-w-32"
          className="h-8 text-xs"
          aria-label="按严重级别过滤"
        >
          {SEVERITY_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>{option.label}</option>
          ))}
        </Select>
        <form
          className="flex min-w-0 flex-1 items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            setQuery(keyword.trim());
          }}
        >
          <div className="relative min-w-0 flex-1">
            <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            <Input
              value={keyword}
              onChange={(event) => setKeyword(event.target.value)}
              placeholder="按结论 / 主机搜索"
              className="h-8 pl-7 text-xs"
              aria-label="搜索诊断历史"
            />
          </div>
          <Button type="submit" variant="outline" size="sm" className="h-8">搜索</Button>
        </form>
        <Button
          type="button"
          variant="ghost"
          size="icon"
          className="size-8"
          aria-label="刷新历史"
          disabled={loading}
          onClick={() => void load()}
        >
          <RefreshCw className={cn('size-3.5', loading && 'animate-spin')} />
        </Button>
      </div>

      {error ? (
        <div className="rounded-xl border border-destructive/20 bg-danger-soft px-3 py-2 text-sm text-destructive">
          {error}
        </div>
      ) : null}

      {loading && !items.length ? (
        <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
          <Spinner aria-hidden="true" /> 读取诊断历史…
        </div>
      ) : null}

      {!loading && !items.length && !error ? (
        <EmptyState
          size="sm"
          icon={<Activity />}
          title={query || severity ? '没有匹配的诊断记录' : '还没有诊断历史'}
          description={
            query || severity
              ? '换个关键字或级别再试。'
              : '点「开始诊断」跑一次，完成后报告会保存到 panel/data/diag/，之后可以在这里随时回看。'
          }
          action={
            query || severity ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => { setKeyword(''); setQuery(''); setSeverity(''); }}
              >
                清除筛选
              </Button>
            ) : null
          }
        />
      ) : null}

      {items.length ? (
        <div className="overflow-hidden rounded-xl border border-border">
          <ul className="divide-y divide-border">
            {items.map((item) => {
              const isCurrent = item.id === currentJobId;
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    disabled={disabled}
                    onClick={() => onOpen(item.id)}
                    className={cn(
                      'flex w-full items-start gap-3 px-3 py-2.5 text-left transition-colors',
                      'hover:bg-muted/50 focus-visible:bg-muted/50 focus-visible:outline-none',
                      disabled && 'cursor-not-allowed opacity-60',
                      isCurrent && 'bg-muted/40',
                    )}
                  >
                    <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
                      {item.severity === 'critical' || item.severity === 'warning'
                        ? <AlertTriangle className="size-3.5" aria-hidden="true" />
                        : <Activity className="size-3.5" aria-hidden="true" />}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate text-sm font-medium text-foreground" title={item.summary}>
                          {item.summary || item.error || '未发现明显异常'}
                        </span>
                        <Badge variant={severityVariant(item.severity || '')}>
                          {severityLabel(item.severity || '')}
                        </Badge>
                        {isCurrent ? <Badge variant="outline">当前</Badge> : null}
                        {item.state === 'failed' ? <Badge variant="destructive">失败</Badge> : null}
                        {item.state === 'canceled' ? <Badge variant="outline">已取消</Badge> : null}
                      </span>
                      <span className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground">
                        <Clock className="size-3" aria-hidden="true" />
                        <span title={formatDateTime(item.started)}>{formatRelativeTime(item.started)}</span>
                        <span>·</span>
                        <span>{formatDateTime(item.started)}</span>
                        <span>·</span>
                        <span>{item.host || '未记录主机'}</span>
                        {item.duration ? <><span>·</span><span>{item.duration}s</span></> : null}
                        {item.findings ? <><span>·</span><span>{item.findings} 条结论</span></> : null}
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}

      {total > PAGE_SIZE ? (
        <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>{subtitle}</span>
          <div className="flex items-center gap-1">
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7"
              disabled={!hasPrev || loading}
              onClick={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}
            >
              <ChevronLeft aria-hidden="true" /> 上一页
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7"
              disabled={!hasNext || loading}
              onClick={() => setOffset((value) => value + PAGE_SIZE)}
            >
              下一页 <ChevronRight aria-hidden="true" />
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
