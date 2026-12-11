import { useCallback, useEffect, useMemo, useState } from 'react';
import { AlertTriangle, FileText, RefreshCw, Search, X } from 'lucide-react';
import { Badge, Button, Card, Input, Select, Spinner } from '@/components/ui';
import { readProjectLog } from '@/lib/api';
import { formatDateTime, formatFileSize } from '@/lib/format';
import type { LogSource } from '@/lib/types';
import { cn } from '@/lib/utils';

const READ_OPTIONS = [200, 500, 1000, 2000, 5000];

export interface LogHistoryPanelProps {
  projectId: string;
  host: string;
  currentSources: LogSource[];
  history: LogSource[];
  errors: Array<{ source: string; message: string }>;
  onSearch: (source: LogSource) => void;
}

function sourceLabel(current: LogSource[], sourceId: string): string {
  const found = current.find((item) => item.id === sourceId);
  return found ? found.name : sourceId;
}

/** 「历史」页签：按日志源分组列出轮转文件，点开读末尾 N 行。 */
export function LogHistoryPanel({
  projectId,
  host,
  currentSources,
  history,
  errors,
  onSearch,
}: LogHistoryPanelProps) {
  const [filter, setFilter] = useState('');
  const [selectedId, setSelectedId] = useState<string>('');
  const [tail, setTail] = useState(500);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [detail, setDetail] = useState<{ source: string; path: string; lines: string[]; size: number; truncated: boolean } | null>(null);

  const filtered = useMemo(() => {
    const keyword = filter.trim().toLowerCase();
    if (!keyword) return history;
    return history.filter((item) => `${item.name} ${sourceLabel(currentSources, item.source)}`.toLowerCase().includes(keyword));
  }, [history, filter, currentSources]);

  const errorBySource = useMemo(() => {
    const map = new Map<string, string>();
    errors.forEach((item) => map.set(item.source, item.message));
    return map;
  }, [errors]);

  const groups = useMemo(() => {
    const order: string[] = [];
    const map = new Map<string, LogSource[]>();
    filtered.forEach((item) => {
      if (!map.has(item.source)) {
        map.set(item.source, []);
        order.push(item.source);
      }
      map.get(item.source)?.push(item);
    });
    // 目录不存在/无权限时 history 可能为空，但错误仍要显示在该源下面
    currentSources.forEach((item) => {
      if (!map.has(item.id)) {
        map.set(item.id, []);
        order.push(item.id);
      }
    });
    return order
      .map((sourceId) => ({
        sourceId,
        label: sourceLabel(currentSources, sourceId),
        items: map.get(sourceId) || [],
      }))
      .filter((group) => group.items.length > 0 || errorBySource.has(group.sourceId));
  }, [filtered, currentSources, errorBySource]);

  const selected = useMemo(
    () => history.find((item) => item.id === selectedId) || null,
    [history, selectedId],
  );

  const load = useCallback(async (source: LogSource, lines: number) => {
    setLoading(true);
    setError('');
    try {
      const result = await readProjectLog(projectId, { source: source.id, host, tail: lines });
      setDetail({
        source: result.source,
        path: result.path,
        lines: result.lines || [],
        size: result.size,
        truncated: result.truncated,
      });
    } catch (loadError) {
      setDetail(null);
      setError(loadError instanceof Error ? loadError.message : String(loadError));
    } finally {
      setLoading(false);
    }
  }, [projectId, host]);

  useEffect(() => {
    if (!selected) {
      setDetail(null);
      setError('');
      return;
    }
    void load(selected, tail);
  }, [selected, tail, load]);

  // 历史列表刷新后如果选中的文件没了，清掉详情
  useEffect(() => {
    if (selectedId && !selected) {
      setSelectedId('');
      setDetail(null);
    }
  }, [selectedId, selected]);

  return (
    <div className="grid gap-4 lg:grid-cols-[320px_minmax(0,1fr)]">
      <Card className="flex min-h-0 flex-col overflow-hidden">
        <div className="space-y-2 border-b border-border px-3 py-2.5 sm:px-4">
          <div className="flex items-center justify-between gap-2">
            <span className="text-sm font-semibold text-foreground">历史文件</span>
            <Badge variant="outline">{history.length} 个</Badge>
          </div>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            <Input
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder="按文件名或日志源筛选…"
              className="h-8 pl-8 text-xs"
              aria-label="筛选历史文件"
            />
          </div>
        </div>

        <div className="max-h-[62vh] min-h-48 overflow-auto">
          {history.length === 0 && errors.length === 0 ? (
            <div className="px-4 py-10 text-center text-sm text-muted-foreground">
              还没有轮转历史。服务产生归档日志后，这里会按日志源分组列出。
            </div>
          ) : groups.length === 0 ? (
            <div className="px-4 py-10 text-center text-sm text-muted-foreground">没有匹配的文件名</div>
          ) : (
            <div className="divide-y divide-border">
              {groups.map((group) => (
                <div key={group.sourceId} className="py-1">
                  <div className="px-3 py-1.5 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground sm:px-4">
                    {group.label}
                  </div>
                  {errorBySource.get(group.sourceId) ? (
                    <div className="mx-3 mb-1 flex items-start gap-1.5 rounded-lg bg-warning-soft px-2 py-1.5 text-[11px] text-warning sm:mx-4">
                      <AlertTriangle className="mt-0.5 size-3 shrink-0" aria-hidden="true" />
                      <span className="break-words">{errorBySource.get(group.sourceId)}</span>
                    </div>
                  ) : null}
                  {group.items.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setSelectedId(item.id)}
                      className={cn(
                        'flex w-full items-start gap-2 px-3 py-2 text-left transition-colors sm:px-4',
                        selectedId === item.id ? 'bg-muted text-foreground' : 'text-muted-foreground hover:bg-muted/50',
                      )}
                    >
                      <FileText className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                      <span className="min-w-0 flex-1">
                        <span className="block break-all font-mono text-[11.5px]">{item.name}</span>
                        <span className="mt-0.5 block text-[10.5px] text-muted-foreground">
                          {formatFileSize(item.size)}
                          {item.mtime ? ` · ${formatDateTime(item.mtime * 1000)}` : ''}
                        </span>
                      </span>
                    </button>
                  ))}
                </div>
              ))}
            </div>
          )}
        </div>
      </Card>

      <Card className="flex min-h-0 flex-col overflow-hidden">
        {!selected ? (
          <div className="flex flex-1 flex-col items-center justify-center px-6 py-16 text-center">
            <FileText className="size-9 text-muted-foreground" aria-hidden="true" />
            <h2 className="mt-3 text-sm font-semibold text-foreground">选一个历史文件</h2>
            <p className="mt-1 max-w-sm text-xs text-muted-foreground">
              历史文件是只读归档：可以看末尾 N 行、按关键字检索，不支持实时跟随。
            </p>
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2.5 sm:px-4">
              <span className="min-w-0 flex-1">
                <span className="block break-all font-mono text-xs font-medium text-foreground" title={selected.path}>
                  {selected.name}
                </span>
                <span className="mt-0.5 block text-[11px] text-muted-foreground">
                  {formatFileSize(selected.size)}
                  {selected.mtime ? ` · 修改于 ${formatDateTime(selected.mtime * 1000)}` : ''}
                  {detail ? ` · 文件 ${formatFileSize(detail.size)}` : ''}
                </span>
              </span>
              <Select
                value={String(tail)}
                onChange={(event) => setTail(Number(event.target.value))}
                className="h-8 w-auto text-xs"
                aria-label="读取行数"
              >
                {READ_OPTIONS.map((value) => <option key={value} value={value}>末尾 {value} 行</option>)}
              </Select>
              <Button variant="outline" size="sm" onClick={() => void load(selected, tail)} disabled={loading}>
                {loading ? <Spinner size="sm" label="读取中" /> : <RefreshCw aria-hidden="true" />}
                刷新
              </Button>
              <Button variant="outline" size="sm" onClick={() => onSearch(selected)}>
                <Search aria-hidden="true" />
                搜索本文件
              </Button>
              <Button
                variant="ghost"
                size="icon"
                className="size-8"
                onClick={() => setSelectedId('')}
                aria-label="关闭文件"
              >
                <X className="size-4" />
              </Button>
            </div>

            {error ? (
              <div className="flex items-start gap-2 border-b border-destructive/30 bg-destructive/10 px-3 py-2 text-xs text-destructive sm:px-4">
                <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                <span className="break-words">{error}</span>
              </div>
            ) : null}

            <div className="min-h-0 flex-1">
              {loading && !detail ? (
                <div className="flex items-center gap-2 px-4 py-6 text-sm text-muted-foreground">
                  <Spinner aria-hidden="true" /> 读取中…
                </div>
              ) : (
                <pre className="scrollbar-thin h-full max-h-[62vh] overflow-auto whitespace-pre-wrap break-words bg-muted/30 px-4 py-3 font-mono text-[11.5px] leading-6 text-foreground">
                  {detail?.lines?.length
                    ? detail.lines.join('\n')
                    : (detail ? '（这个文件是空的）' : ' ')}
                </pre>
              )}
            </div>
            {detail?.truncated ? (
              <div className="border-t border-border px-3 py-2 text-[11px] text-muted-foreground sm:px-4">
                只显示末尾 {tail} 行；要更早的内容请调大读取行数，或直接下载/搜索。
              </div>
            ) : null}
          </>
        )}
      </Card>
    </div>
  );
}
