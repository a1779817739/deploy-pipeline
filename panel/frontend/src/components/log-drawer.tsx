import { useEffect, useRef, useState, type PointerEvent } from 'react';
import { ArrowDownToLine, Square, Trash2, X } from 'lucide-react';
import { Badge } from '@/components/ui';
import { Button } from '@/components/ui';
import { Switch } from '@/components/ui';
import { usePanel } from '@/components/panel-provider';
import { ACTION_LABELS, JOB_STATE_LABELS } from '@/lib/constants';
import { cn } from '@/lib/utils';

function Elapsed({ startedAt, running }: { startedAt: number; running: boolean }) {
  const [elapsed, setElapsed] = useState((Date.now() - startedAt) / 1000);
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => setElapsed((Date.now() - startedAt) / 1000), 100);
    return () => window.clearInterval(timer);
  }, [running, startedAt]);
  return <span className="font-mono text-[11px] text-white/50">{elapsed.toFixed(1)}s</span>;
}

function lineClass(line: string) {
  if (/^✗|失败|error|Error|No such|not found/.test(line)) return 'text-red-300';
  if (/^✓|一致|通过|完成/.test(line)) return 'text-emerald-300';
  if (/^!|警告|warn|跳过/.test(line)) return 'text-amber-300';
  if (/^\$ /.test(line)) return 'text-sky-300';
  if (/^==>/.test(line)) return 'font-semibold text-white';
  return 'text-slate-300';
}

export function LogDrawer() {
  const { logSession, closeLog, clearLog, cancelActiveJob } = usePanel();
  const [follow, setFollow] = useState(true);
  const [height, setHeight] = useState<number | null>(null);
  const logRef = useRef<HTMLPreElement>(null);
  const dragRef = useRef<{ y: number; height: number } | null>(null);

  useEffect(() => {
    if (follow && logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [follow, logSession?.lines.length]);

  if (!logSession) return null;

  const running = logSession.state === 'running' || logSession.state === 'queued';
  const stateTone = logSession.state === 'success'
    ? 'border-emerald-400/20 bg-emerald-400/10 text-emerald-300'
    : logSession.state === 'failed'
      ? 'border-red-400/20 bg-red-400/10 text-red-300'
      : logSession.state === 'canceled'
        ? 'border-white/10 bg-white/5 text-white/60'
        : 'border-sky-400/20 bg-sky-400/10 text-sky-300';

  function startResize(event: PointerEvent<HTMLDivElement>) {
    dragRef.current = { y: event.clientY, height: event.currentTarget.parentElement?.getBoundingClientRect().height || 360 };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function resize(event: PointerEvent<HTMLDivElement>) {
    if (!dragRef.current) return;
    const next = Math.max(220, Math.min(window.innerHeight * 0.88, dragRef.current.height + dragRef.current.y - event.clientY));
    setHeight(next);
  }

  function endResize() {
    dragRef.current = null;
  }

  return (
    <section
      className="fixed inset-x-0 bottom-0 z-40 flex flex-col overflow-hidden rounded-t-xl border-t border-white/10 bg-[#0b0f17] shadow-[0_-20px_60px_-24px_rgba(0,0,0,0.65)]"
      style={{ height: height ?? '46vh' }}
      aria-label="实时部署日志"
    >
      <div
        className="flex h-4 shrink-0 cursor-ns-resize items-center justify-center touch-none bg-white/[0.02]"
        onPointerDown={startResize}
        onPointerMove={resize}
        onPointerUp={endResize}
        onPointerCancel={endResize}
        onDoubleClick={() => setHeight(null)}
        title="拖动调整高度，双击还原"
      >
        <span className="h-1 w-10 rounded-full bg-white/20 transition-colors hover:bg-primary" />
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-white/[0.07] bg-[#111722] px-4 py-2.5 text-white sm:gap-3 sm:px-5">
        <div className="flex items-center gap-1.5" aria-hidden="true">
          <span className="size-2 rounded-full bg-red-400/70" />
          <span className="size-2 rounded-full bg-amber-400/70" />
          <span className="size-2 rounded-full bg-emerald-400/70" />
        </div>
        <span className="text-sm font-medium text-white">{logSession.projectName}</span>
        <span className="text-xs text-white/40">·</span>
        <span className="text-xs text-white/60">{ACTION_LABELS[logSession.action]}</span>
        <Badge variant="outline" className={cn('border-transparent', stateTone)}>{JOB_STATE_LABELS[logSession.state]}</Badge>
        <Elapsed startedAt={logSession.startedAt} running={running} />
        <div className="ml-auto flex items-center gap-1.5">
          <label className="mr-2 hidden items-center gap-2 text-[11px] text-white/50 sm:flex">
            <Switch checked={follow} onCheckedChange={setFollow} aria-label="跟随输出" />
            跟随输出
          </label>
          <Button variant="ghost" size="icon" className="size-8 text-white/50 hover:bg-white/5 hover:text-white" onClick={clearLog} aria-label="清空日志"><Trash2 className="size-3.5" /></Button>
          {running && <Button variant="ghost" size="icon" className="size-8 text-red-300 hover:bg-red-400/10 hover:text-red-200" onClick={() => void cancelActiveJob()} aria-label="中止任务"><Square className="size-3.5" /></Button>}
          <Button variant="ghost" size="icon" className="size-8 text-white/50 hover:bg-white/5 hover:text-white" onClick={closeLog} aria-label="关闭日志"><X className="size-4" /></Button>
        </div>
      </div>
      <div className="relative min-h-0 flex-1">
        <pre ref={logRef} className="scrollbar-thin h-full overflow-auto whitespace-pre-wrap break-words px-5 py-4 font-mono text-[11.5px] leading-6 text-slate-300">
          {logSession.lines.length ? logSession.lines.map((line, index) => <div key={index} className={lineClass(line)}>{line || ' '}</div>) : <div className="text-white/30">等待日志输出…</div>}
        </pre>
        {!follow && (
          <Button
            variant="secondary"
            size="sm"
            className="absolute bottom-3 right-4 gap-1.5 bg-white/10 text-white hover:bg-white/15"
            onClick={() => {
              setFollow(true);
              if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
            }}
          >
            <ArrowDownToLine className="size-3.5" />跟随最新
          </Button>
        )}
      </div>
    </section>
  );
}
