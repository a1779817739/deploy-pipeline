import { useEffect, useRef, useState, type FormEvent } from 'react';
import { AlertTriangle, Search } from 'lucide-react';
import {
  Badge,
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  Label,
  Select,
  Spinner,
} from '@/components/ui';
import { searchProjectLog } from '@/lib/api';
import { formatFileSize } from '@/lib/format';
import { highlightSegments, shortPath } from '@/lib/log-utils';
import type { LogSearchResponse, LogSource } from '@/lib/types';

export interface LogSearchDialogProps {
  projectId: string;
  host: string;
  source: LogSource | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

function HighlightedText({ text, query, ignoreCase }: { text: string; query: string; ignoreCase: boolean }) {
  const segments = highlightSegments(text, query, ignoreCase);
  return (
    <>
      {segments.map((segment, index) => (segment.hit
        ? <mark key={index} className="rounded bg-amber-300/40 px-0.5">{segment.text}</mark>
        : <span key={index}>{segment.text}</span>))}
    </>
  );
}

/** 对选中的当前/历史日志文件做远端 grep，返回行号 + 上下文。 */
export function LogSearchDialog({
  projectId,
  host,
  source,
  open,
  onOpenChange,
}: LogSearchDialogProps) {
  const [query, setQuery] = useState('');
  const [mode, setMode] = useState<'fixed' | 'regex'>('fixed');
  const [ignoreCase, setIgnoreCase] = useState(true);
  const [before, setBefore] = useState(2);
  const [after, setAfter] = useState(2);
  const [limit, setLimit] = useState(500);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<LogSearchResponse | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!open) {
      abortRef.current?.abort();
      abortRef.current = null;
      return;
    }
    setQuery('');
    setError('');
    setResult(null);
    setMode('fixed');
    setIgnoreCase(true);
    setBefore(2);
    setAfter(2);
    setLimit(500);
  }, [open, source?.id]);

  useEffect(() => () => abortRef.current?.abort(), []);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const keyword = query.trim();
    if (!source || !keyword || loading) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setError('');
    setResult(null);
    try {
      const data = await searchProjectLog(
        projectId,
        { source: source.id, host, q: keyword, mode, ignoreCase, before, after, limit },
        controller.signal,
      );
      if (!controller.signal.aborted) setResult(data);
    } catch (searchError) {
      if (!controller.signal.aborted) {
        setError(searchError instanceof Error ? searchError.message : String(searchError));
      }
    } finally {
      if (abortRef.current === controller) {
        setLoading(false);
        abortRef.current = null;
      }
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        size="lg"
        className="flex max-h-[calc(100dvh_-_1rem)] flex-col gap-0 overflow-hidden p-0 sm:max-h-[calc(100dvh_-_2rem)] sm:max-w-3xl"
      >
        <DialogHeader className="shrink-0 border-b border-border px-4 py-4 pr-12 text-left sm:px-6 sm:py-5">
          <div className="flex flex-wrap items-center gap-2">
            <DialogTitle className="flex items-center gap-2">
              <Search className="size-4 text-muted-foreground" aria-hidden="true" />
              全文检索
            </DialogTitle>
            {source ? <Badge variant="outline">{source.name}</Badge> : null}
          </div>
          <DialogDescription className="break-all font-mono text-xs">
            {source ? shortPath(source.path) : '没有选中日志文件'}
          </DialogDescription>
        </DialogHeader>

        <form className="flex min-h-0 flex-1 flex-col" onSubmit={(event) => void submit(event)}>
          <div className="shrink-0 space-y-3 border-b border-border px-4 py-4 sm:px-6">
            <div className="flex flex-col gap-2 sm:flex-row">
              <div className="flex-1 space-y-1.5">
                <Label htmlFor="log-search-query" className="text-xs">关键字</Label>
                <Input
                  id="log-search-query"
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder="例如 ERROR、订单号、异常类名…"
                  className="font-mono"
                  autoFocus
                  maxLength={200}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="log-search-mode" className="text-xs">模式</Label>
                <Select
                  id="log-search-mode"
                  value={mode}
                  onChange={(event) => setMode(event.target.value as 'fixed' | 'regex')}
                  className="h-9 sm:w-36"
                >
                  <option value="fixed">普通字符串</option>
                  <option value="regex">正则表达式</option>
                </Select>
              </div>
            </div>

            <div className="flex flex-wrap items-end gap-3">
              <label className="flex items-center gap-2 pb-1.5 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={ignoreCase}
                  onChange={(event) => setIgnoreCase(event.target.checked)}
                  className="size-3.5 accent-primary"
                />
                忽略大小写
              </label>
              <div className="space-y-1">
                <Label htmlFor="log-search-before" className="text-[11px]">上文行数</Label>
                <Select
                  id="log-search-before"
                  value={String(before)}
                  onChange={(event) => setBefore(Number(event.target.value))}
                  className="h-8 w-24 text-xs"
                >
                  {[0, 1, 2, 3, 5, 10].map((value) => <option key={value} value={value}>{value}</option>)}
                </Select>
              </div>
              <div className="space-y-1">
                <Label htmlFor="log-search-after" className="text-[11px]">下文行数</Label>
                <Select
                  id="log-search-after"
                  value={String(after)}
                  onChange={(event) => setAfter(Number(event.target.value))}
                  className="h-8 w-24 text-xs"
                >
                  {[0, 1, 2, 3, 5, 10].map((value) => <option key={value} value={value}>{value}</option>)}
                </Select>
              </div>
              <div className="space-y-1">
                <Label htmlFor="log-search-limit" className="text-[11px]">最多命中</Label>
                <Select
                  id="log-search-limit"
                  value={String(limit)}
                  onChange={(event) => setLimit(Number(event.target.value))}
                  className="h-8 w-28 text-xs"
                >
                  {[100, 500, 1000, 2000].map((value) => <option key={value} value={value}>{value}</option>)}
                </Select>
              </div>
              <Button type="submit" size="sm" className="ml-auto" disabled={!source || !query.trim() || loading}>
                {loading ? <Spinner size="sm" label="检索中" /> : <Search aria-hidden="true" />}
                {loading ? '检索中…' : '开始检索'}
              </Button>
            </div>
          </div>

          <div className="min-h-0 flex-1 overflow-auto px-4 py-4 sm:px-6">
            {error ? (
              <div className="flex items-start gap-2 rounded-lg border border-destructive/30 bg-destructive/10 px-3 py-2 text-sm text-destructive">
                <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span className="break-words">{error}</span>
              </div>
            ) : result ? (
              <>
                <div className="mb-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <Badge variant={result.matched ? 'success' : 'outline'}>{result.matched} 条命中</Badge>
                  <span>扫描 {formatFileSize(result.scanned_bytes)}</span>
                  <span>{result.duration_ms} ms</span>
                  {result.truncated ? <Badge variant="warning">结果已截断</Badge> : null}
                  {result.mode === 'regex' ? <Badge variant="outline">正则</Badge> : null}
                </div>
                {result.items.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-border px-4 py-10 text-center text-sm text-muted-foreground">
                    没有找到匹配。若日志很大，可能是命中超过上限，请换更具体的关键字。
                  </div>
                ) : (
                  <div className="divide-y divide-border rounded-xl border border-border">
                    {result.items.map((item) => (
                      <div key={`${item.line}-${item.text.slice(0, 12)}`} className="px-3 py-2.5 text-[12px]">
                        <div className="flex items-start gap-2">
                          <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 font-mono text-[10.5px] text-muted-foreground">
                            {item.line}
                          </span>
                          <code className="min-w-0 flex-1 whitespace-pre-wrap break-words font-mono leading-5 text-foreground">
                            <HighlightedText text={item.text} query={result.query} ignoreCase={result.ignore_case} />
                          </code>
                        </div>
                        {item.before.length ? (
                          <div className="mt-1 space-y-0.5 border-l-2 border-border pl-3 font-mono text-[11px] leading-5 text-muted-foreground">
                            {item.before.map((line, index) => <div key={`b-${index}`} className="break-words">{line}</div>)}
                          </div>
                        ) : null}
                        {item.after.length ? (
                          <div className="mt-0.5 space-y-0.5 border-l-2 border-border pl-3 font-mono text-[11px] leading-5 text-muted-foreground">
                            {item.after.map((line, index) => <div key={`a-${index}`} className="break-words">{line}</div>)}
                          </div>
                        ) : null}
                      </div>
                    ))}
                  </div>
                )}
                <p className="mt-3 text-[11px] text-muted-foreground">
                  文件：<code className="font-mono">{shortPath(result.path)}</code>
                </p>
              </>
            ) : (
              <div className="py-10 text-center text-sm text-muted-foreground">
                在服务器上检索整个日志文件，返回行号和前后上下文。
              </div>
            )}
          </div>
        </form>

        <DialogFooter className="shrink-0 border-t border-border bg-muted/20 px-4 py-3 sm:px-6">
          <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            关闭
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
