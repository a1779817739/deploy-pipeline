import {
  memo,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  AlertTriangle,
  ArrowDownToLine,
  Download,
  Pause,
  Play,
  RotateCcw,
  Search,
  Square,
  Trash2,
  Wifi,
  WifiOff,
} from 'lucide-react';
import { Badge, Button, Card, Input, Select, Switch } from '@/components/ui';
import { openLogStream } from '@/lib/api';
import { detectLevel, escapeRegExp, highlightSegments, shortPath } from '@/lib/log-utils';
import type { LogSource } from '@/lib/types';
import { cn } from '@/lib/utils';

const BUFFER_LIMIT = 5000;

type StreamStatus = 'connecting' | 'streaming' | 'reconnecting' | 'stopped' | 'error';
type FilterMode = 'dim' | 'only';

const STATUS_LABEL: Record<StreamStatus, string> = {
  connecting: '连接中',
  streaming: '已连接',
  reconnecting: '重连中',
  stopped: '已停止',
  error: '连接失败',
};

const STATUS_TONE: Record<StreamStatus, string> = {
  connecting: 'bg-warning-soft text-warning',
  streaming: 'bg-success-soft text-success',
  reconnecting: 'bg-warning-soft text-warning',
  stopped: 'bg-muted text-muted-foreground',
  error: 'bg-destructive/10 text-destructive',
};

function levelClass(line: string): string {
  switch (detectLevel(line)) {
    case 'error':
      return 'text-red-300';
    case 'warn':
      return 'text-amber-300';
    case 'info':
      return 'text-slate-300';
    case 'debug':
      return 'text-slate-500';
    default:
      return 'text-slate-300';
  }
}

const LogRow = memo(function LogRow({
  text,
  query,
  ignoreCase,
  dim,
}: {
  text: string;
  query: string;
  ignoreCase: boolean;
  dim: boolean;
}) {
  const segments = query.trim() ? highlightSegments(text, query, ignoreCase) : null;
  return (
    <div className={cn('w-max min-w-full whitespace-pre px-3', levelClass(text), dim && 'opacity-30')}>
      {segments
        ? segments.map((segment, index) => (segment.hit
          ? <mark key={index} className="rounded bg-amber-300/30 px-0.5 text-amber-100">{segment.text}</mark>
          : <span key={index}>{segment.text}</span>))
        : (text || ' ')}
    </div>
  );
});

export interface LogViewerProps {
  projectId: string;
  projectName: string;
  source: LogSource;
  host: string;
  hosts: string[];
  onHostChange: (host: string) => void;
  onOpenSearch: () => void;
}

/** 「实时」页签：SSE + tail -F，带客户端筛选/高亮。 */
export function LogViewer({
  projectId,
  projectName,
  source,
  host,
  hosts,
  onHostChange,
  onOpenSearch,
}: LogViewerProps) {
  const [lines, setLines] = useState<string[]>([]);
  const [status, setStatus] = useState<StreamStatus>('connecting');
  const [errorText, setErrorText] = useState('');
  const [notice, setNotice] = useState('');
  const [follow, setFollow] = useState(true);
  const [paused, setPaused] = useState(false);
  const [query, setQuery] = useState('');
  const [ignoreCase, setIgnoreCase] = useState(true);
  const [filterMode, setFilterMode] = useState<FilterMode>('dim');
  const [dropped, setDropped] = useState(0);
  const [reloadKey, setReloadKey] = useState(0);

  const streamRef = useRef<EventSource | null>(null);
  const pendingRef = useRef<string[]>([]);
  const linesRef = useRef<string[]>([]);
  const droppedRef = useRef(0);
  const manualStopRef = useRef(false);
  const pausedRef = useRef(false);
  const preRef = useRef<HTMLPreElement>(null);

  pausedRef.current = paused;

  // 建立/重建流：项目、源、主机、重连计数任一变化都会换一条新连接。
  useEffect(() => {
    let disposed = false;
    let retryTimer: number | null = null;
    manualStopRef.current = false;
    pendingRef.current = [];
    linesRef.current = [];
    droppedRef.current = 0;
    setLines([]);
    setDropped(0);
    setStatus('connecting');
    setErrorText('');
    setNotice('');

    const stream = openLogStream(
      projectId,
      { source: source.id, host, tail: 200 },
      {
        onHello: () => {
          if (!disposed) setStatus('streaming');
        },
        onLine: (payload) => {
          if (disposed) return;
          pendingRef.current.push(payload.line);
          if (pendingRef.current.length > BUFFER_LIMIT) {
            const overflow = pendingRef.current.length - BUFFER_LIMIT;
            pendingRef.current.splice(0, overflow);
            droppedRef.current += overflow;
          }
        },
        onNotice: (payload) => {
          if (!disposed) setNotice(payload.text);
        },
        onEnd: (payload) => {
          stream.close();
          if (disposed || manualStopRef.current) return;
          if (payload.reason === 'timeout') {
            setStatus('reconnecting');
            retryTimer = window.setTimeout(() => {
              if (!disposed) setReloadKey((value) => value + 1);
            }, 3000);
          } else {
            setStatus('stopped');
            setErrorText(payload.reason === 'eof'
              ? '日志文件已结束（可能被轮转或删除），点「重新连接」继续。'
              : '日志流已结束。');
          }
        },
        onError: (error) => {
          if (disposed || manualStopRef.current) return;
          const payload = error as { message?: string } | null;
          if (payload && typeof payload.message === 'string') {
            stream.close();
            setStatus('error');
            setErrorText(payload.message);
            return;
          }
          // 原生 EventSource 错误：浏览器会自动重连，这里只更新状态
          setStatus('reconnecting');
        },
      },
    );
    streamRef.current = stream;

    return () => {
      disposed = true;
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      stream.close();
      if (streamRef.current === stream) streamRef.current = null;
    };
  }, [projectId, source.id, source.path, host, reloadKey]);

  // 200ms 批量落盘到 React state，避免每行一次 setState。
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (pausedRef.current || !pendingRef.current.length) return;
      const batch = pendingRef.current.splice(0);
      const merged = linesRef.current.concat(batch);
      const overflow = Math.max(0, merged.length - BUFFER_LIMIT);
      if (overflow > 0) {
        merged.splice(0, overflow);
        droppedRef.current += overflow;
        setDropped(droppedRef.current);
      }
      linesRef.current = merged;
      setLines(merged);
    }, 200);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!follow || paused) return;
    const element = preRef.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, [lines, follow, paused]);

  const matcher = useMemo(() => {
    const keyword = query.trim();
    if (!keyword) return null;
    try {
      return new RegExp(escapeRegExp(keyword), ignoreCase ? 'i' : '');
    } catch {
      return null;
    }
  }, [query, ignoreCase]);

  const visible = useMemo(
    () => lines.map((line, index) => ({
      line,
      index,
      hit: matcher ? matcher.test(line) : true,
    })).filter((row) => (filterMode === 'only' ? row.hit : true)),
    [lines, matcher, filterMode],
  );

  const hitCount = useMemo(
    () => (matcher ? lines.filter((line) => matcher.test(line)).length : lines.length),
    [lines, matcher],
  );

  function stop() {
    manualStopRef.current = true;
    streamRef.current?.close();
    setStatus('stopped');
  }

  function restart() {
    manualStopRef.current = false;
    setErrorText('');
    setReloadKey((value) => value + 1);
  }

  function clear() {
    pendingRef.current = [];
    linesRef.current = [];
    droppedRef.current = 0;
    setLines([]);
    setDropped(0);
  }

  function exportLog() {
    const text = linesRef.current.join('\n');
    if (!text) return;
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    const stamp = new Date().toISOString().replace(/[:T]/g, '-').slice(0, 19);
    anchor.href = url;
    anchor.download = `${projectName}-${source.id}-${stamp}.log`;
    anchor.click();
    URL.revokeObjectURL(url);
  }

  function onScroll() {
    const element = preRef.current;
    if (!element) return;
    const atBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 40;
    if (atBottom && !follow) setFollow(true);
    if (!atBottom && follow) setFollow(false);
  }

  const running = status === 'streaming' || status === 'connecting' || status === 'reconnecting';

  return (
    <Card className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border px-3 py-2.5 sm:px-4">
        <span className={cn(
          'inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-xs font-semibold',
          STATUS_TONE[status],
        )}>
          {status === 'error' ? <WifiOff className="size-3" aria-hidden="true" /> : <Wifi className="size-3" aria-hidden="true" />}
          {STATUS_LABEL[status]}
        </span>
        <span className="text-sm font-medium text-foreground">{source.name}</span>
        <code className="max-w-full truncate font-mono text-[11px] text-muted-foreground" title={source.path}>
          {shortPath(source.path)}
        </code>
        {hosts.length > 1 ? (
          <Select
            value={host}
            onChange={(event) => onHostChange(event.target.value)}
            className="h-7 w-auto min-w-32 text-xs"
            aria-label="选择主机"
          >
            {hosts.map((item) => <option key={item} value={item}>{item}</option>)}
          </Select>
        ) : null}
        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <label className="mr-1 hidden items-center gap-2 text-[11px] text-muted-foreground sm:flex">
            <Switch checked={follow} onCheckedChange={setFollow} aria-label="跟随输出" />
            跟随
          </label>
          <Button variant="ghost" size="icon" className="size-8" onClick={() => setPaused((value) => !value)} aria-label={paused ? '继续接收' : '暂停滚动'} title={paused ? '继续接收' : '暂停滚动'}>
            {paused ? <Play className="size-3.5" /> : <Pause className="size-3.5" />}
          </Button>
          <Button variant="ghost" size="icon" className="size-8" onClick={clear} aria-label="清空缓冲" title="清空缓冲">
            <Trash2 className="size-3.5" />
          </Button>
          <Button variant="ghost" size="icon" className="size-8" onClick={exportLog} aria-label="导出当前缓冲" title="导出当前缓冲">
            <Download className="size-3.5" />
          </Button>
          <Button variant="outline" size="sm" onClick={onOpenSearch}>
            <Search aria-hidden="true" />
            全文检索
          </Button>
          {running ? (
            <Button variant="ghost" size="icon" className="size-8 text-red-500 hover:bg-destructive/10" onClick={stop} aria-label="停止日志流" title="停止日志流">
              <Square className="size-3.5" />
            </Button>
          ) : (
            <Button variant="ghost" size="icon" className="size-8" onClick={restart} aria-label="重新连接" title="重新连接">
              <RotateCcw className="size-3.5" />
            </Button>
          )}
        </div>
      </div>

      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-border bg-muted/20 px-3 py-2 sm:px-4">
        <div className="relative min-w-40 flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="筛选当前缓冲（只作用于已收到的行）"
            className="h-8 pl-8 text-xs"
            aria-label="筛选当前缓冲"
          />
        </div>
        <Button
          type="button"
          variant={ignoreCase ? 'secondary' : 'ghost'}
          size="sm"
          className="h-8 px-2 font-mono text-[11px]"
          onClick={() => setIgnoreCase((value) => !value)}
          aria-pressed={ignoreCase}
          title="忽略大小写"
        >
          Aa
        </Button>
        <div className="flex items-center rounded-lg border border-border bg-background p-0.5">
          <button
            type="button"
            onClick={() => setFilterMode('dim')}
            className={cn('rounded-md px-2 py-1 text-[11px] transition-colors', filterMode === 'dim' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground')}
          >
            变暗非命中
          </button>
          <button
            type="button"
            onClick={() => setFilterMode('only')}
            className={cn('rounded-md px-2 py-1 text-[11px] transition-colors', filterMode === 'only' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:text-foreground')}
          >
            仅命中
          </button>
        </div>
        <span className="ml-auto text-[11px] text-muted-foreground">
          {lines.length} 行
          {matcher ? ` · 命中 ${hitCount}` : ''}
          {dropped ? ` · 已丢弃 ${dropped}` : ''}
          {paused ? ' · 已暂停' : ''}
        </span>
      </div>

      {notice ? (
        <div className="shrink-0 border-b border-warning/30 bg-warning-soft px-3 py-1.5 text-xs text-warning sm:px-4">
          {notice}
        </div>
      ) : null}
      {errorText ? (
        <div className="flex shrink-0 items-start gap-2 border-b border-destructive/30 bg-destructive/10 px-3 py-1.5 text-xs text-destructive sm:px-4">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <span className="break-words">{errorText}</span>
        </div>
      ) : null}

      <div className="relative flex min-h-0 flex-1 flex-col">
        <pre
          ref={preRef}
          onScroll={onScroll}
          className="log-scroll min-h-0 flex-1 overflow-auto bg-[#0b0f17] py-2 font-mono text-[11.5px] leading-6 text-slate-300"
          aria-label="实时日志内容"
        >
          {visible.length === 0 ? (
            <div className="px-3 py-6 text-center text-white/30">
              {lines.length === 0 ? '等待日志输出…' : '没有匹配的行'}
            </div>
          ) : visible.map((row) => (
            <LogRow
              key={row.index}
              text={row.line}
              query={query}
              ignoreCase={ignoreCase}
              dim={filterMode === 'dim' && Boolean(matcher) && !row.hit}
            />
          ))}
        </pre>
        {!follow ? (
          <Button
            variant="secondary"
            size="sm"
            className="absolute bottom-3 right-4 gap-1.5 bg-white/10 text-white hover:bg-white/15"
            onClick={() => {
              setFollow(true);
              const element = preRef.current;
              if (element) element.scrollTop = element.scrollHeight;
            }}
          >
            <ArrowDownToLine aria-hidden="true" />
            跟随最新
          </Button>
        ) : null}
      </div>

      <div className="shrink-0 border-t border-border px-3 py-2 text-[11px] text-muted-foreground sm:px-4">
        实时流只读；筛选只作用于本页最多 {BUFFER_LIMIT} 行缓冲。搜整个文件请用「全文检索」。
      </div>
    </Card>
  );
}
