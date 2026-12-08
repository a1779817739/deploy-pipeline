import { useEffect, useMemo, useState, type FormEvent } from 'react';
import {
  CheckCircle2,
  Clock3,
  Coffee,
  FlaskConical,
  Info,
  RefreshCw,
  Save,
  Terminal,
  Trash2,
  XCircle,
  type LucideIcon,
} from 'lucide-react';
import { toast } from 'sonner';

import { usePanel } from '@/components/panel-provider';
import {
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
  Input,
  Label,
  Separator,
  Spinner,
  Textarea,
} from '@/components/ui';
import { formatDateTime } from '@/lib/format';
import type {
  BuildProbe,
  BuildSettings,
  BuildSettingsInput,
  ProbeResult,
  PruneResult,
  RetentionSettings,
} from '@/lib/types';
import { cn } from '@/lib/utils';

function normalizeSettings(settings: BuildSettingsInput): BuildSettings {
  return {
    java_home: (settings.java_home ?? '').trim(),
    maven_home: (settings.maven_home ?? '').trim(),
    mvn_cmd: (settings.mvn_cmd ?? '').trim() || 'mvn',
    default_build_cmd: (settings.default_build_cmd ?? '').trim(),
  };
}

function settingsMatch(left: BuildSettingsInput, right: BuildSettingsInput): boolean {
  const a = normalizeSettings(left);
  const b = normalizeSettings(right);
  return a.java_home === b.java_home
    && a.maven_home === b.maven_home
    && a.mvn_cmd === b.mvn_cmd
    && a.default_build_cmd === b.default_build_cmd;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

type RetentionForm = {
  days: string;
  keep_pkg_days: string;
  keep_pkg_copies: string;
};

/**
 * 保留策略表单：字符串化以便编辑；没配置过就用面板默认 7 天 / 7 天 / 3 个。
 * 后端在缺字段时也是回落到这三个默认值，两边保持一致。
 */
function retentionForm(settings?: RetentionSettings): RetentionForm {
  return {
    days: String(settings?.days ?? 7),
    keep_pkg_days: String(settings?.keep_pkg_days ?? 7),
    keep_pkg_copies: String(settings?.keep_pkg_copies ?? 3),
  };
}

function ProbeStatusCard({
  label,
  description,
  icon: Icon,
  result,
}: {
  label: string;
  description: string;
  icon: LucideIcon;
  result: ProbeResult | null;
}) {
  const state = result === null ? 'idle' : result.ok ? 'success' : 'error';

  return (
    <div
      className={cn(
        'rounded-xl border p-4 transition-colors',
        state === 'success' && 'border-success/25 bg-success-soft/50',
        state === 'error' && 'border-destructive/25 bg-danger-soft/50',
        state === 'idle' && 'border-border bg-muted/30',
      )}
    >
      <div className="flex items-start gap-3">
        <span
          className={cn(
            'flex size-9 shrink-0 items-center justify-center rounded-lg',
            state === 'success' && 'bg-success-soft text-success',
            state === 'error' && 'bg-danger-soft text-destructive',
            state === 'idle' && 'bg-background text-muted-foreground',
          )}
        >
          <Icon className="size-4" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-sm font-semibold text-foreground">{label}</h3>
            <Badge
              variant={state === 'success' ? 'success' : state === 'error' ? 'destructive' : 'outline'}
            >
              {state === 'success' ? '可用' : state === 'error' ? '不可用' : '未检测'}
            </Badge>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">{description}</p>
        </div>
        {result ? (
          result.ok ? (
            <CheckCircle2 className="size-4 shrink-0 text-success" aria-hidden="true" />
          ) : (
            <XCircle className="size-4 shrink-0 text-destructive" aria-hidden="true" />
          )
        ) : null}
      </div>

      <div className="mt-4 rounded-lg border border-border/70 bg-background/80 px-3 py-2.5">
        <p className="break-words font-mono text-xs leading-5 text-foreground">
          {result?.out || '点击「检测环境」后显示命令输出'}
        </p>
        {result?.via ? (
          <p className="mt-2 break-all border-t border-border/60 pt-2 font-mono text-[11px] leading-5 text-muted-foreground">
            调用：{result.via}
          </p>
        ) : null}
      </div>
    </div>
  );
}

export default function BuildSettingsPage() {
  const { config, build, saveBuildSettings, probeBuildSettings, saveRetentionSettings, pruneRecords } = usePanel();
  const [form, setForm] = useState<BuildSettings>(() => ({ ...build }));
  const [probe, setProbe] = useState<BuildProbe | null>(null);
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);
  const [saving, setSaving] = useState(false);
  const [probing, setProbing] = useState(false);
  const [error, setError] = useState('');
  // 记录保留（作业日志 / 历史记录 / 构建包）—— 没配置过就用面板默认值 7 / 7 / 3
  const [retention, setRetention] = useState(() => retentionForm(config.retention));
  const [savingRetention, setSavingRetention] = useState(false);
  const [pruning, setPruning] = useState(false);
  const [lastPruned, setLastPruned] = useState<PruneResult | null>(null);

  useEffect(() => {
    setForm({ ...build });
  }, [build]);

  useEffect(() => {
    setRetention(retentionForm(config.retention));
  }, [config.retention?.days, config.retention?.keep_pkg_days, config.retention?.keep_pkg_copies]);

  const payload = useMemo<BuildSettingsInput>(() => normalizeSettings(form), [form]);
  const dirty = !settingsMatch(payload, build);
  const probeIsStale = probe !== null && !settingsMatch(payload, probe.settings);
  const busy = saving || probing;

  function updateField(field: keyof BuildSettings, value: string) {
    setForm((current) => ({ ...current, [field]: value }));
    if (error) setError('');
  }

  function updateRetention(field: keyof RetentionForm, value: string) {
    setRetention((current) => ({ ...current, [field]: value }));
  }

  async function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;

    setSaving(true);
    setError('');
    try {
      const saved = await saveBuildSettings(payload);
      setForm({ ...saved });
      toast.success('构建环境已保存');
    } catch (saveError) {
      const message = errorMessage(saveError);
      setError(message);
      toast.error('保存失败：' + message);
    } finally {
      setSaving(false);
    }
  }

  async function handleProbe() {
    if (busy) return;

    setProbing(true);
    setError('');
    try {
      // probeBuildSettings saves the current values first, then runs both probes.
      const result = await probeBuildSettings(payload);
      setProbe(result);
      setForm({ ...result.settings });
      setCheckedAt(new Date());
      toast.success(
        result.java?.ok && result.mvn?.ok
          ? '环境检测完成，Java 与 Maven 均可用'
          : '环境检测完成，请查看不可用项',
      );
    } catch (probeError) {
      const message = errorMessage(probeError);
      setError(message);
      toast.error('检测失败：' + message);
    } finally {
      setProbing(false);
    }
  }

  async function handleSaveRetention() {
    if (savingRetention || pruning) return;
    const days = Number.parseInt(retention.days, 10);
    const pkgDays = Number.parseInt(retention.keep_pkg_days, 10);
    const pkgCopies = Number.parseInt(retention.keep_pkg_copies, 10);
    if (![days, pkgDays, pkgCopies].every((value) => Number.isFinite(value) && value >= 0)) {
      toast.error('保留天数必须是 0 或正整数（0 = 不清理）');
      return;
    }
    if (days > 3650 || pkgDays > 3650 || pkgCopies > 100) {
      toast.error('天数最多 3650，构建包保底个数最多 100');
      return;
    }
    setSavingRetention(true);
    try {
      const saved = await saveRetentionSettings({
        days,
        keep_pkg_days: pkgDays,
        keep_pkg_copies: pkgCopies,
      });
      setRetention(retentionForm(saved));
      toast.success('保留策略已保存');
    } catch (saveRetentionError) {
      toast.error('保存失败：' + errorMessage(saveRetentionError));
    } finally {
      setSavingRetention(false);
    }
  }

  async function handlePrune() {
    if (savingRetention || pruning) return;
    setPruning(true);
    try {
      const pruned = await pruneRecords();
      setLastPruned(pruned);
      toast.success(`清理完成：日志 ${pruned.logs} 个、历史记录 ${pruned.history} 条`);
    } catch (pruneError) {
      toast.error('清理失败：' + errorMessage(pruneError));
    } finally {
      setPruning(false);
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5 p-4 sm:gap-6 sm:p-6 lg:p-8">
      <header className="flex items-start gap-3">
        <span className="flex size-11 shrink-0 items-center justify-center rounded-xl border bg-card text-primary shadow-card">
          <Terminal className="size-5" aria-hidden="true" />
        </span>
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-xl font-semibold tracking-tight text-foreground sm:text-2xl">
              构建环境
            </h1>
            <Badge variant="secondary">全局设置</Badge>
          </div>
          <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
            统一配置本机 JDK、Maven 与默认构建命令。所有项目默认继承，单个项目仍可在高级选项中覆盖。
          </p>
        </div>
      </header>

      <Card>
        <CardHeader>
          <CardTitle>JDK / Maven</CardTitle>
          <CardDescription>
            目录配置面向运行面板的这台机器，构建命令会使用这里的 Java 与 Maven 环境。
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSave} noValidate>
            <fieldset disabled={busy} className="min-w-0">
              <section aria-labelledby="runtime-settings-title" className="space-y-5">
                <div>
                  <h2 id="runtime-settings-title" className="text-sm font-semibold text-foreground">
                    运行时与包管理
                  </h2>
                  <p className="mt-1 text-xs leading-5 text-muted-foreground">
                    留空时使用面板进程已有的 PATH；Maven 目录会自动补上 bin。
                  </p>
                </div>

                <div className="grid gap-5 md:grid-cols-2">
                  <div className="space-y-2 md:col-span-2">
                    <Label htmlFor="build-java-home">JDK 目录</Label>
                    <Input
                      id="build-java-home"
                      name="java_home"
                      value={form.java_home}
                      onChange={(event) => updateField('java_home', event.target.value)}
                      placeholder="C:/Program Files/Zulu/zulu-21"
                      spellCheck={false}
                      autoCapitalize="off"
                      autoCorrect="off"
                    />
                    <p className="text-xs leading-5 text-muted-foreground">
                      会作为 <code className="font-mono text-foreground">JAVA_HOME</code> 传给构建命令。
                    </p>
                  </div>

                  <div className="space-y-2 md:col-span-2">
                    <Label htmlFor="build-maven-home">Maven 目录</Label>
                    <Input
                      id="build-maven-home"
                      name="maven_home"
                      value={form.maven_home}
                      onChange={(event) => updateField('maven_home', event.target.value)}
                      placeholder="D:/tool/apache-maven-3.8.8"
                      spellCheck={false}
                      autoCapitalize="off"
                      autoCorrect="off"
                    />
                    <p className="text-xs leading-5 text-muted-foreground">
                      推荐填写 Maven 根目录（包含 <code className="font-mono text-foreground">bin</code> 的那一层）。
                      直接粘贴 <code className="font-mono text-foreground">.../bin</code> 或{' '}
                      <code className="font-mono text-foreground">.../bin/mvn</code> 也会自动识别。
                    </p>
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="build-mvn-cmd">Maven 命令</Label>
                    <Input
                      id="build-mvn-cmd"
                      name="mvn_cmd"
                      value={form.mvn_cmd}
                      onChange={(event) => updateField('mvn_cmd', event.target.value)}
                      placeholder="mvn"
                      spellCheck={false}
                      autoCapitalize="off"
                      autoCorrect="off"
                    />
                    <p className="text-xs leading-5 text-muted-foreground">
                      一般无需修改；留空会自动恢复为 <code className="font-mono text-foreground">mvn</code>。
                    </p>
                  </div>
                </div>
              </section>

              <Separator className="my-6" />

              <section aria-labelledby="build-command-title" className="space-y-4">
                <div>
                  <h2 id="build-command-title" className="text-sm font-semibold text-foreground">
                    默认构建命令
                  </h2>
                  <p className="mt-1 text-xs leading-5 text-muted-foreground">
                    项目未填写自己的构建命令时使用；全部留空则不执行构建。
                  </p>
                </div>
                <div className="space-y-2">
                  <Label htmlFor="build-default-command">命令</Label>
                  <Textarea
                    id="build-default-command"
                    name="default_build_cmd"
                    value={form.default_build_cmd}
                    onChange={(event) => updateField('default_build_cmd', event.target.value)}
                    placeholder="mvn -B -DskipTests package"
                    rows={3}
                    spellCheck={false}
                    autoCapitalize="off"
                    autoCorrect="off"
                    className="min-h-24 font-mono text-xs leading-6"
                  />
                  <p className="text-xs leading-5 text-muted-foreground">
                    支持 Maven Wrapper，例如 <code className="font-mono text-foreground">./mvnw -B package</code>。
                  </p>
                </div>
              </section>
            </fieldset>

            {error ? (
              <div
                role="alert"
                className="mt-5 flex items-start gap-2 rounded-lg border border-destructive/25 bg-danger-soft px-3 py-2.5 text-sm text-destructive"
              >
                <XCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span className="break-words">{error}</span>
              </div>
            ) : null}

            <CardFooter className="sticky bottom-0 z-10 -mx-6 mt-6 flex flex-col gap-3 rounded-b-xl border-t bg-card/95 px-6 py-4 backdrop-blur supports-[backdrop-filter]:bg-card/80 sm:flex-row sm:items-center">
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <span
                  className={cn(
                    'size-1.5 rounded-full',
                    dirty ? 'bg-warning' : 'bg-success',
                  )}
                  aria-hidden="true"
                />
                {dirty ? '有未保存的更改' : '已与已保存配置同步'}
              </div>
              <div className="flex flex-col-reverse gap-2 sm:ml-auto sm:flex-row">
                <Button
                  type="button"
                  variant="outline"
                  onClick={handleProbe}
                  disabled={busy}
                  className="w-full sm:w-auto"
                >
                  {probing ? <Spinner size="sm" label="正在检测环境" /> : <RefreshCw aria-hidden="true" />}
                  {probing ? '检测中…' : '检测环境'}
                </Button>
                <Button type="submit" disabled={busy} className="w-full sm:w-auto">
                  {saving ? <Spinner size="sm" label="正在保存构建设置" /> : <Save aria-hidden="true" />}
                  {saving ? '保存中…' : '保存'}
                </Button>
              </div>
            </CardFooter>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1.5">
              <CardTitle className="flex items-center gap-2">
                <FlaskConical className="size-4 text-primary" aria-hidden="true" />
                环境探测
              </CardTitle>
              <CardDescription>
                检测会先保存当前表单，再分别执行 Java 与 Maven 的版本命令。
              </CardDescription>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {probe ? (
                <Badge variant="outline">{probe.platform === 'win' ? 'Windows' : 'POSIX'}</Badge>
              ) : null}
              {probeIsStale ? <Badge variant="warning">结果已过期</Badge> : null}
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 lg:grid-cols-2">
            <ProbeStatusCard
              label="Java"
              description="java -version"
              icon={Coffee}
              result={probe?.java ?? null}
            />
            <ProbeStatusCard
              label="Maven"
              description="mvn -v"
              icon={Terminal}
              result={probe?.mvn ?? null}
            />
          </div>

          <div className="flex flex-col gap-2 rounded-xl border bg-muted/30 px-4 py-3 text-xs leading-5 text-muted-foreground sm:flex-row sm:items-center sm:justify-between">
            <p className="flex items-start gap-2">
              <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
              项目级 JDK / Maven 配置优先于这里的全局设置。
            </p>
            {checkedAt ? (
              <span className="flex shrink-0 items-center gap-1.5">
                <Clock3 className="size-3.5" aria-hidden="true" />
                上次检测：{formatDateTime(checkedAt)}
              </span>
            ) : null}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Trash2 className="size-4 text-primary" aria-hidden="true" />
            记录保留
          </CardTitle>
          <CardDescription>
            面板会按下面的策略自动清理历史数据：启动时清一次，之后每 6 小时清一次，也可以随时立即清理。
            没配置过就用默认值 <strong className="text-foreground">7 天 / 7 天 / 3 个</strong>。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-3">
            <div className="space-y-2">
              <Label htmlFor="retention-days">作业日志与历史记录（天）</Label>
              <Input
                id="retention-days"
                type="number"
                min={0}
                max={3650}
                value={retention.days}
                onChange={(event) => updateRetention('days', event.target.value)}
              />
              <p className="text-xs leading-5 text-muted-foreground">
                <code className="font-mono">data/logs</code>、<code className="font-mono">data/history.jsonl</code>；0 = 不清理
              </p>
            </div>
            <div className="space-y-2">
              <Label htmlFor="retention-pkg-days">构建包保留（天）</Label>
              <Input
                id="retention-pkg-days"
                type="number"
                min={0}
                max={3650}
                value={retention.keep_pkg_days}
                onChange={(event) => updateRetention('keep_pkg_days', event.target.value)}
              />
              <p className="text-xs leading-5 text-muted-foreground">
                <code className="font-mono">data/pkg/*.tar.gz</code>；0 = 不按天数删
              </p>
            </div>
            <div className="space-y-2">
              <Label htmlFor="retention-pkg-copies">每个项目至少保留（个）</Label>
              <Input
                id="retention-pkg-copies"
                type="number"
                min={0}
                max={100}
                value={retention.keep_pkg_copies}
                onChange={(event) => updateRetention('keep_pkg_copies', event.target.value)}
              />
              <p className="text-xs leading-5 text-muted-foreground">构建包兜底：不管多旧，最新 N 个不删</p>
            </div>
          </div>

          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              onClick={() => void handleSaveRetention()}
              disabled={savingRetention || pruning}
            >
              {savingRetention ? <Spinner size="sm" label="正在保存保留策略" /> : <Save aria-hidden="true" />}
              {savingRetention ? '保存中…' : '保存'}
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => void handlePrune()}
              disabled={savingRetention || pruning}
            >
              {pruning ? <Spinner size="sm" label="正在清理" /> : <Trash2 aria-hidden="true" />}
              {pruning ? '清理中…' : '立即清理'}
            </Button>
          </div>

          <div className="rounded-xl border bg-muted/30 px-4 py-3 text-xs leading-5 text-muted-foreground">
            {lastPruned ? (
              <>
                上次清理（日志/历史保留 {lastPruned.days} 天）：删除作业日志{' '}
                <strong className="text-foreground">{lastPruned.logs}</strong> 个、历史记录{' '}
                <strong className="text-foreground">{lastPruned.history}</strong> 条（剩余{' '}
                <strong className="text-foreground">{lastPruned.history_kept}</strong> 条）、构建包{' '}
                <strong className="text-foreground">{lastPruned.pkg}</strong> 个。
              </>
            ) : (
              <span className="flex items-start gap-2">
                <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
                构建包删掉后，对应历史记录会显示「产物包已清理」；回滚与重新发布都不依赖本地包（回滚用服务器上的
                <code className="mx-1 font-mono">bak/app</code>，发布每次重新构建）。
              </span>
            )}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
