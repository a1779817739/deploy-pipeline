import {
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react';
import {
  Check,
  ChevronDown,
  Copy,
  Eye,
  FileKey2,
  Fingerprint,
  FolderKey,
  KeyRound,
  Pencil,
  Plus,
  RefreshCw,
  Server,
  ShieldCheck,
  Terminal,
  Trash2,
  UserRound,
  Wifi,
  XCircle,
  type LucideIcon,
} from 'lucide-react';
import { toast } from 'sonner';

import { usePanel } from '@/components/panel-provider';
import {
  Badge,
  Button,
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Input,
  Label,
  Separator,
  Spinner,
  Textarea,
} from '@/components/ui';
import { formatDateTime } from '@/lib/format';
import type {
  GenerateKeyInput,
  SSHKey,
  SSHKeyInput,
  TestKeyResponse,
} from '@/lib/types';
import { cn } from '@/lib/utils';

type KeyFormState = {
  id: string;
  name: string;
  path: string;
  user: string;
  port: string;
  note: string;
  test_host: string;
};

type GenerateFormState = {
  id: string;
  filename: string;
  name: string;
  user: string;
  port: string;
  note: string;
};

type TestDialogState = {
  key: SSHKey;
  result: TestKeyResponse | null;
  checkedAt: Date | null;
};

type Availability = {
  label: string;
  variant: 'success' | 'warning' | 'destructive';
  description: string;
};

const EMPTY_KEY_FORM: KeyFormState = {
  id: '',
  name: '',
  path: '',
  user: '',
  port: '',
  note: '',
  test_host: '',
};

const EMPTY_GENERATE_FORM: GenerateFormState = {
  id: '',
  filename: '',
  name: '',
  user: '',
  port: '',
  note: '',
};

const KEY_ID_PATTERN = /^[a-z0-9][a-z0-9_-]{0,31}$/;

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function keyToForm(key: SSHKey): KeyFormState {
  return {
    id: key.id,
    name: key.name || '',
    path: key.path || '',
    user: key.user || '',
    port: key.port ? String(key.port) : '',
    note: key.note || '',
    test_host: key.test_host || '',
  };
}

function parsePort(value: string): number | null {
  const text = value.trim();
  if (!text) return 0;
  const port = Number(text);
  return Number.isInteger(port) && port >= 0 && port <= 65535 ? port : null;
}

function validateKeyForm(form: KeyFormState): string {
  if (!form.id.trim()) return '请填写密钥 ID';
  if (!KEY_ID_PATTERN.test(form.id.trim())) {
    return '密钥 ID 只能使用小写字母、数字、下划线或连字符，最长 32 位';
  }
  if (!form.path.trim()) return '请填写私钥路径';
  if (parsePort(form.port) === null) return '端口必须是 0-65535 之间的整数';
  if (form.test_host.trim().length > 255 || /\s/.test(form.test_host.trim())) {
    return '测试主机不能包含空白字符，且最长 255 位';
  }
  return '';
}

function keyPayload(form: KeyFormState): SSHKeyInput {
  return {
    id: form.id.trim(),
    name: form.name.trim() || form.id.trim(),
    path: form.path.trim(),
    user: form.user.trim(),
    port: parsePort(form.port) ?? 0,
    note: form.note.trim(),
    test_host: form.test_host.trim(),
  };
}

function availabilityFor(key: SSHKey): Availability {
  if (!key.exists) {
    return {
      label: '私钥缺失',
      variant: 'destructive',
      description: '本机找不到私钥文件，请检查路径',
    };
  }
  if (!key.has_pub) {
    return {
      label: '缺少 .pub',
      variant: 'warning',
      description: '仍可能从无口令私钥推导公钥，建议补齐 .pub 文件',
    };
  }
  return {
    label: '可用',
    variant: 'success',
    description: '私钥与公钥文件均已找到',
  };
}

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to the selection-based path for non-secure contexts.
  }

  try {
    const textarea = document.createElement('textarea');
    textarea.value = text;
    textarea.style.position = 'fixed';
    textarea.style.opacity = '0';
    document.body.appendChild(textarea);
    textarea.select();
    const copied = document.execCommand('copy');
    document.body.removeChild(textarea);
    return copied;
  } catch {
    return false;
  }
}

function StatCard({
  label,
  value,
  hint,
  icon: Icon,
}: {
  label: string;
  value: number;
  hint: string;
  icon: LucideIcon;
}) {
  return (
    <Card className="p-4">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-xs font-medium text-muted-foreground">{label}</p>
          <p className="mt-1 text-2xl font-semibold tracking-tight text-foreground">{value}</p>
          <p className="mt-1 text-[11px] leading-5 text-muted-foreground">{hint}</p>
        </div>
        <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground">
          <Icon className="size-4" aria-hidden="true" />
        </span>
      </div>
    </Card>
  );
}

function KeyMeta({
  icon: Icon,
  label,
  children,
  className,
}: {
  icon: LucideIcon;
  label: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn('flex min-w-0 items-start gap-2 text-xs text-muted-foreground', className)}>
      <Icon className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
      <span className="shrink-0">{label}</span>
      <span className="min-w-0 break-all text-foreground">{children}</span>
    </div>
  );
}

function GuideSection({
  step,
  title,
  tag,
  defaultOpen = false,
  children,
}: {
  step: string;
  title: string;
  tag: ReactNode;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  return (
    <details
      open={defaultOpen}
      className="group overflow-hidden rounded-xl border bg-muted/20 open:bg-card"
    >
      <summary className="flex cursor-pointer list-none items-center gap-3 px-4 py-3 outline-none transition-colors hover:bg-accent/60 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
        <span className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-accent text-xs font-semibold text-accent-foreground">
          {step}
        </span>
        <span className="min-w-0 flex-1 text-sm font-medium text-foreground">{title}</span>
        {tag}
        <ChevronDown
          className="size-4 shrink-0 text-muted-foreground transition-transform group-open:rotate-180"
          aria-hidden="true"
        />
      </summary>
      <div className="space-y-3 border-t px-4 py-4 text-sm leading-6 text-muted-foreground">
        {children}
      </div>
    </details>
  );
}

function GuideCode({ children }: { children: ReactNode }) {
  return (
    <pre className="scrollbar-thin overflow-x-auto rounded-lg border bg-background px-3 py-2.5 font-mono text-xs leading-6 text-foreground">
      {children}
    </pre>
  );
}

function TestResultPanel({
  result,
  checkedAt,
}: {
  result: TestKeyResponse;
  checkedAt: Date | null;
}) {
  const detail = result.ok
    ? result.output || 'ok'
    : result.error?.trim() || `退出码 ${result.code ?? '未知'}`;

  return (
    <div
      className={cn(
        'rounded-xl border p-4',
        result.ok
          ? 'border-success/25 bg-success-soft/50'
          : 'border-destructive/25 bg-danger-soft/50',
      )}
      role="status"
    >
      <div className="flex flex-wrap items-center gap-2">
        {result.ok ? (
          <Check className="size-4 text-success" aria-hidden="true" />
        ) : (
          <XCircle className="size-4 text-destructive" aria-hidden="true" />
        )}
        <h3 className={cn('text-sm font-semibold', result.ok ? 'text-success' : 'text-destructive')}>
          {result.ok ? '连接成功' : '连接失败'}
        </h3>
        {checkedAt ? (
          <span className="text-[11px] text-muted-foreground">{formatDateTime(checkedAt)}</span>
        ) : null}
      </div>
      <pre className="mt-3 max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-border/70 bg-background/80 px-3 py-2 font-mono text-xs leading-5 text-foreground">
        {detail}
      </pre>
    </div>
  );
}

export default function KeysPage() {
  const {
    config,
    keys,
    sshDir,
    saveSSHKey,
    removeSSHKey,
    testSSHKey,
    generateSSHKey,
    reloadKeys,
  } = usePanel();

  const [keyForm, setKeyForm] = useState<KeyFormState>({ ...EMPTY_KEY_FORM });
  const [editingId, setEditingId] = useState<string | null>(null);
  const [formError, setFormError] = useState('');
  const [savingKey, setSavingKey] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<SSHKey | null>(null);
  const [deleting, setDeleting] = useState(false);

  const [generateOpen, setGenerateOpen] = useState(false);
  const [generateForm, setGenerateForm] = useState<GenerateFormState>({ ...EMPTY_GENERATE_FORM });
  const [generateError, setGenerateError] = useState('');
  const [generating, setGenerating] = useState(false);

  const [testDialog, setTestDialog] = useState<TestDialogState | null>(null);
  const [testHost, setTestHost] = useState('');
  const [testError, setTestError] = useState('');
  const [testing, setTesting] = useState(false);

  const [publicKey, setPublicKey] = useState<SSHKey | null>(null);
  const [copied, setCopied] = useState<'public' | 'command' | null>(null);
  const keyFormRef = useRef<HTMLFormElement | null>(null);

  const stats = useMemo(() => ({
    total: keys.length,
    available: keys.filter((key) => key.exists && key.has_pub).length,
    references: keys.reduce((total, key) => total + (key.usage || 0), 0),
  }), [keys]);

  function focusKeyForm() {
    window.requestAnimationFrame(() => {
      keyFormRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      document.getElementById('ssh-key-id')?.focus({ preventScroll: true });
    });
  }

  function resetKeyForm(shouldFocus = false) {
    setEditingId(null);
    setKeyForm({ ...EMPTY_KEY_FORM });
    setFormError('');
    if (shouldFocus) focusKeyForm();
  }

  function startEdit(key: SSHKey) {
    setEditingId(key.id);
    setKeyForm(keyToForm(key));
    setFormError('');
    focusKeyForm();
  }

  function updateKeyField(field: keyof KeyFormState, value: string) {
    setKeyForm((current) => ({ ...current, [field]: value }));
    if (formError) setFormError('');
  }

  async function persistKeyForm(): Promise<SSHKey | null> {
    const validationError = validateKeyForm(keyForm);
    if (validationError) {
      setFormError(validationError);
      return null;
    }

    setSavingKey(true);
    setFormError('');
    try {
      const saved = await saveSSHKey(keyPayload(keyForm));
      setEditingId(saved.id);
      setKeyForm(keyToForm(saved));
      toast.success('密钥已保存');
      return saved;
    } catch (saveError) {
      const message = errorMessage(saveError);
      setFormError(message);
      toast.error('保存失败：' + message);
      return null;
    } finally {
      setSavingKey(false);
    }
  }

  async function handleSaveKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (savingKey) return;
    await persistKeyForm();
  }

  function openTestDialog(key: SSHKey) {
    setTestDialog({ key, result: null, checkedAt: null });
    setTestHost(key.test_host || '');
    setTestError('');
  }

  async function handleTestFromForm() {
    if (savingKey) return;
    // Match the legacy workflow: persist current credentials and test_host first.
    const saved = await persistKeyForm();
    if (saved) openTestDialog(saved);
  }

  async function handleRunTest() {
    if (!testDialog || testing) return;
    const host = testHost.trim();
    if (!host) {
      setTestError('请填写测试主机，IP 或域名均可');
      return;
    }
    if (host.length > 255 || /\s/.test(host)) {
      setTestError('测试主机不能包含空白字符，且最长 255 位');
      return;
    }

    setTesting(true);
    setTestError('');
    try {
      const result = await testSSHKey(testDialog.key.id, host);
      setTestDialog({
        key: { ...testDialog.key, test_host: host },
        result,
        checkedAt: new Date(),
      });
      if (editingId === testDialog.key.id) {
        setKeyForm((current) => current.id === testDialog.key.id
          ? { ...current, test_host: host }
          : current);
      }
      if (result.ok) {
        toast.success('连接成功' + (result.output ? `：${result.output}` : ''));
      } else {
        toast.error('连接失败：' + (result.error?.trim() || `退出码 ${result.code ?? '未知'}`));
      }
    } catch (testConnectionError) {
      const message = errorMessage(testConnectionError);
      setTestError(message);
      toast.error('测试失败：' + message);
    } finally {
      setTesting(false);
    }
  }

  async function handleRefreshKeys() {
    if (refreshing) return;
    setRefreshing(true);
    try {
      await reloadKeys();
      toast.success('密钥库已刷新');
    } catch (refreshError) {
      toast.error('刷新失败：' + errorMessage(refreshError));
    } finally {
      setRefreshing(false);
    }
  }

  async function handleDeleteKey() {
    if (!deleteTarget || deleting) return;
    setDeleting(true);
    try {
      await removeSSHKey(deleteTarget.id);
      if (editingId === deleteTarget.id) resetKeyForm();
      toast.success('已从密钥库移除登记');
      setDeleteTarget(null);
    } catch (deleteError) {
      toast.error('删除失败：' + errorMessage(deleteError));
    } finally {
      setDeleting(false);
    }
  }

  function openGenerateDialog() {
    setGenerateForm({ ...EMPTY_GENERATE_FORM });
    setGenerateError('');
    setGenerateOpen(true);
  }

  function updateGenerateField(field: keyof GenerateFormState, value: string) {
    setGenerateForm((current) => ({ ...current, [field]: value }));
    if (generateError) setGenerateError('');
  }

  async function handleGenerateKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (generating) return;

    const id = generateForm.id.trim();
    const filename = generateForm.filename.trim();
    if (!KEY_ID_PATTERN.test(id)) {
      setGenerateError('密钥 ID 只能使用小写字母、数字、下划线或连字符，最长 32 位');
      return;
    }
    if (filename && (filename.includes('/') || filename.includes('\\') || filename.startsWith('.'))) {
      setGenerateError('文件名不能包含路径分隔符，也不能以点开头');
      return;
    }
    if (parsePort(generateForm.port) === null) {
      setGenerateError('端口必须是 0-65535 之间的整数');
      return;
    }

    const payload: GenerateKeyInput = {
      id,
      filename: filename || undefined,
      name: generateForm.name.trim() || undefined,
      user: generateForm.user.trim() || undefined,
      port: parsePort(generateForm.port) || undefined,
      note: generateForm.note.trim() || undefined,
    };

    setGenerating(true);
    setGenerateError('');
    try {
      const generated = await generateSSHKey(payload);
      setGenerateOpen(false);
      setGenerateForm({ ...EMPTY_GENERATE_FORM });
      resetKeyForm();
      toast.success('密钥已生成：' + generated.path);
      setCopied(null);
      setPublicKey(generated);
    } catch (generateKeyError) {
      const message = errorMessage(generateKeyError);
      setGenerateError(message);
      toast.error('生成失败：' + message);
    } finally {
      setGenerating(false);
    }
  }

  function openPublicKey(key: SSHKey) {
    setCopied(null);
    setPublicKey(key);
  }

  async function handleCopyPublicKey() {
    if (!publicKey?.pubkey) return;
    const success = await copyText(publicKey.pubkey);
    if (success) {
      setCopied('public');
      toast.success('公钥已复制');
      window.setTimeout(() => setCopied(null), 1800);
    } else {
      toast.error('复制失败，请手动选中公钥');
    }
  }

  const installCommand = publicKey
    ? [
        'mkdir -p ~/.ssh && chmod 700 ~/.ssh',
        `echo '${(publicKey.pubkey || '').replace(/'/g, `'\\''`)}' >> ~/.ssh/authorized_keys`,
        'chmod 600 ~/.ssh/authorized_keys',
      ].join('\n')
    : '';
  const installUser = publicKey?.user.trim() || config.defaults.ssh_user.trim() || 'root';

  async function handleCopyCommand() {
    if (!installCommand) return;
    const success = await copyText(installCommand);
    if (success) {
      setCopied('command');
      toast.success('安装命令已复制');
      window.setTimeout(() => setCopied(null), 1800);
    } else {
      toast.error('复制失败，请手动选中命令');
    }
  }

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 p-4 sm:gap-6 sm:p-6 lg:p-8">
      <header className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-3">
          <span className="flex size-11 shrink-0 items-center justify-center rounded-xl border bg-card text-primary shadow-card">
            <KeyRound className="size-5" aria-hidden="true" />
          </span>
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-semibold tracking-tight text-foreground sm:text-2xl">
                SSH 密钥库
              </h1>
              <Badge variant="secondary">多项目复用</Badge>
            </div>
            <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
              登记一次，多个项目可复用。面板只保存私钥路径与连接信息，不保存私钥内容。
            </p>
          </div>
        </div>
        <div className="flex flex-col gap-2 sm:flex-row">
          <Button variant="outline" onClick={handleRefreshKeys} disabled={refreshing}>
            {refreshing ? <Spinner size="sm" label="正在刷新密钥库" /> : <RefreshCw aria-hidden="true" />}
            刷新
          </Button>
          <Button onClick={openGenerateDialog}>
            <Plus aria-hidden="true" />
            生成新密钥
          </Button>
        </div>
      </header>

      <div className="grid gap-3 sm:grid-cols-3">
        <StatCard
          label="已登记密钥"
          value={stats.total}
          hint="包含自动发现的仓库密钥"
          icon={KeyRound}
        />
        <StatCard
          label="完整可用"
          value={stats.available}
          hint="私钥与 .pub 文件均存在"
          icon={ShieldCheck}
        />
        <StatCard
          label="项目引用"
          value={stats.references}
          hint="被项目配置引用的总次数"
          icon={Server}
        />
      </div>

      <div className="flex flex-col gap-3 rounded-xl border bg-card px-4 py-3 shadow-card sm:flex-row sm:items-center">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground">
          <FolderKey className="size-4" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-xs font-medium text-muted-foreground">默认密钥目录</p>
          <code className="mt-0.5 block break-all font-mono text-xs text-foreground">
            {sshDir || '加载中…'}
          </code>
        </div>
        <Badge variant="outline">新密钥生成在此目录</Badge>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            已登记的密钥
            <Badge variant="secondary">{keys.length}</Badge>
          </CardTitle>
          <CardDescription>
            可用性徽标反映本机文件状态；引用中的密钥需要先在项目配置中解除引用才能删除。
          </CardDescription>
          <CardAction>
            <Button variant="ghost" size="sm" onClick={() => resetKeyForm(true)}>
              <Plus aria-hidden="true" />
              登记已有密钥
            </Button>
          </CardAction>
        </CardHeader>
        <CardContent>
          {keys.length === 0 ? (
            <EmptyState
              icon={<KeyRound aria-hidden="true" />}
              title="还没有登记任何密钥"
              description="生成一对新的免密密钥，或把已有私钥的路径登记到密钥库。"
              action={(
                <div className="flex flex-col gap-2 sm:flex-row">
                  <Button variant="outline" onClick={() => resetKeyForm(true)}>
                    登记已有密钥
                  </Button>
                  <Button onClick={openGenerateDialog}>
                    <Plus aria-hidden="true" />
                    生成新密钥
                  </Button>
                </div>
              )}
            />
          ) : (
            <div className="space-y-3">
              {keys.map((key) => {
                const availability = availabilityFor(key);
                return (
                  <article
                    key={key.id}
                    className="rounded-xl border bg-card p-4 transition-colors hover:border-primary/30"
                  >
                    <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
                      <div className="min-w-0 flex-1 space-y-3">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-accent text-accent-foreground">
                            <FileKey2 className="size-4" aria-hidden="true" />
                          </span>
                          <h2 className="break-words text-sm font-semibold text-foreground">
                            {key.name || key.id}
                          </h2>
                          <Badge variant={availability.variant} title={availability.description}>
                            {availability.label}
                          </Badge>
                          <code className="rounded-md bg-muted px-2 py-0.5 font-mono text-[11px] text-muted-foreground">
                            {key.id}
                          </code>
                        </div>

                        <div className="grid gap-2 sm:grid-cols-2">
                          <KeyMeta icon={FileKey2} label="私钥">
                            <code className="font-mono">{key.path || '未填写'}</code>
                          </KeyMeta>
                          <KeyMeta icon={UserRound} label="账号">
                            <code className="font-mono">{key.user || '使用默认用户'}</code>
                            <span className="ml-2 text-muted-foreground">端口 {key.port || 22}</span>
                          </KeyMeta>
                        </div>

                        {key.test_host ? (
                          <KeyMeta icon={Terminal} label="测试主机">
                            <code className="font-mono">{key.test_host}</code>
                          </KeyMeta>
                        ) : null}

                        <KeyMeta icon={Fingerprint} label="指纹">
                          {key.fingerprint ? (
                            <code className="font-mono text-[11px]">{key.fingerprint}</code>
                          ) : (
                            <span className="text-muted-foreground">
                              无法读取（可能缺少 .pub，或私钥带有口令）
                            </span>
                          )}
                        </KeyMeta>

                        {key.note ? (
                          <p className="rounded-lg bg-muted/40 px-3 py-2 text-xs leading-5 text-muted-foreground">
                            {key.note}
                          </p>
                        ) : null}

                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant={key.usage ? 'warning' : 'outline'}>
                            {key.usage ? `${key.usage} 个项目引用` : '尚未被项目引用'}
                          </Badge>
                          {key.used_by.map((projectId) => (
                            <code
                              key={projectId}
                              className="rounded-md border bg-background px-2 py-0.5 font-mono text-[11px] text-muted-foreground"
                            >
                              {projectId}
                            </code>
                          ))}
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap lg:shrink-0 lg:justify-end">
                        <Button variant="outline" size="sm" onClick={() => startEdit(key)}>
                          <Pencil aria-hidden="true" />
                          编辑
                        </Button>
                        <Button
                          variant="outline"
                          size="sm"
                          onClick={() => openPublicKey(key)}
                          disabled={!key.pubkey}
                          title={key.pubkey ? '查看并复制公钥' : '读不到公钥，请检查 .pub 或私钥口令'}
                        >
                          <Eye aria-hidden="true" />
                          公钥
                        </Button>
                        <Button variant="outline" size="sm" onClick={() => openTestDialog(key)}>
                          <Wifi aria-hidden="true" />
                          测试
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="text-destructive hover:bg-danger-soft hover:text-destructive"
                          onClick={() => setDeleteTarget(key)}
                          disabled={key.usage > 0}
                          title={key.usage > 0 ? '请先在项目配置中解除引用' : '从密钥库移除登记'}
                        >
                          <Trash2 aria-hidden="true" />
                          删除
                        </Button>
                      </div>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>

      <Card className="scroll-mt-4" id="ssh-key-form">
        <CardHeader>
          <CardTitle>{editingId ? '编辑密钥' : '登记已有密钥'}</CardTitle>
          <CardDescription>
            {editingId
              ? `正在编辑 ${editingId}；密钥 ID 创建后不可修改。`
              : '填写已有私钥的路径与默认连接信息，保存后即可在项目中选择。'}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form ref={keyFormRef} onSubmit={handleSaveKey} noValidate>
            <fieldset disabled={savingKey} className="min-w-0">
              <section aria-labelledby="key-identity-title" className="space-y-4">
                <div>
                  <h2 id="key-identity-title" className="text-sm font-semibold text-foreground">
                    密钥标识
                  </h2>
                  <p className="mt-1 text-xs leading-5 text-muted-foreground">
                    ID 用于项目中的 <code className="font-mono text-foreground">ssh_key_ref</code> 引用。
                  </p>
                </div>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-2">
                    <Label htmlFor="ssh-key-id">密钥 ID *</Label>
                    <Input
                      id="ssh-key-id"
                      name="id"
                      value={keyForm.id}
                      onChange={(event) => updateKeyField('id', event.target.value)}
                      placeholder="prod-key"
                      pattern="[a-z0-9][a-z0-9_\-]{0,31}"
                      readOnly={editingId !== null}
                      required
                      spellCheck={false}
                      autoCapitalize="off"
                      autoCorrect="off"
                      className={cn(editingId !== null && 'bg-muted text-muted-foreground')}
                    />
                    <p className="text-xs leading-5 text-muted-foreground">
                      小写字母、数字、下划线或连字符，最长 32 位。
                    </p>
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="ssh-key-name">别名</Label>
                    <Input
                      id="ssh-key-name"
                      name="name"
                      value={keyForm.name}
                      onChange={(event) => updateKeyField('name', event.target.value)}
                      placeholder="生产机密钥"
                    />
                    <p className="text-xs leading-5 text-muted-foreground">留空时使用密钥 ID。</p>
                  </div>
                </div>
              </section>

              <Separator className="my-6" />

              <section aria-labelledby="key-connection-title" className="space-y-4">
                <div>
                  <h2 id="key-connection-title" className="text-sm font-semibold text-foreground">
                    路径与连接信息
                  </h2>
                  <p className="mt-1 text-xs leading-5 text-muted-foreground">
                    这些字段会作为引用密钥时的默认值，项目仍可单独覆盖。
                  </p>
                </div>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-2 sm:col-span-2">
                    <Label htmlFor="ssh-key-path">私钥路径 *</Label>
                    <Input
                      id="ssh-key-path"
                      name="path"
                      value={keyForm.path}
                      onChange={(event) => updateKeyField('path', event.target.value)}
                      placeholder="C:/Users/me/.ssh/deploy_key"
                      required
                      spellCheck={false}
                      autoCapitalize="off"
                      autoCorrect="off"
                    />
                    <p className="text-xs leading-5 text-muted-foreground">
                      推荐绝对路径，支持 <code className="font-mono text-foreground">~</code>。
                      面板只读取文件用于连接，不会上传或展示私钥内容。
                    </p>
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="ssh-key-user">默认 SSH 用户</Label>
                    <Input
                      id="ssh-key-user"
                      name="user"
                      value={keyForm.user}
                      onChange={(event) => updateKeyField('user', event.target.value)}
                      placeholder="root"
                      spellCheck={false}
                      autoCapitalize="off"
                      autoCorrect="off"
                    />
                    <p className="text-xs leading-5 text-muted-foreground">留空时使用面板默认用户。</p>
                  </div>
                  <div className="space-y-2">
                    <Label htmlFor="ssh-key-port">默认端口</Label>
                    <Input
                      id="ssh-key-port"
                      name="port"
                      type="number"
                      inputMode="numeric"
                      min={0}
                      max={65535}
                      step={1}
                      value={keyForm.port}
                      onChange={(event) => updateKeyField('port', event.target.value)}
                      placeholder="22"
                    />
                    <p className="text-xs leading-5 text-muted-foreground">留空或填 0 时使用 22。</p>
                  </div>
                  <div className="space-y-2 sm:col-span-2">
                    <Label htmlFor="ssh-key-note">备注</Label>
                    <Textarea
                      id="ssh-key-note"
                      name="note"
                      value={keyForm.note}
                      onChange={(event) => updateKeyField('note', event.target.value)}
                      placeholder="华东区 / 运维共用"
                      rows={2}
                      className="min-h-16"
                    />
                  </div>
                  <div className="space-y-2 sm:col-span-2">
                    <Label htmlFor="ssh-key-test-host">测试主机</Label>
                    <Input
                      id="ssh-key-test-host"
                      name="test_host"
                      value={keyForm.test_host}
                      onChange={(event) => updateKeyField('test_host', event.target.value)}
                      placeholder="10.0.2.11"
                      spellCheck={false}
                      autoCapitalize="off"
                      autoCorrect="off"
                    />
                    <p className="text-xs leading-5 text-muted-foreground">
                      可填主机名或 IP，随密钥保存。测试连接时会记住本次使用的主机。
                    </p>
                  </div>
                </div>
              </section>
            </fieldset>

            {formError ? (
              <div
                role="alert"
                className="mt-5 flex items-start gap-2 rounded-lg border border-destructive/25 bg-danger-soft px-3 py-2.5 text-sm text-destructive"
              >
                <XCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span className="break-words">{formError}</span>
              </div>
            ) : null}

            <CardFooter className="sticky bottom-0 z-10 -mx-6 mt-6 flex flex-col gap-3 rounded-b-xl border-t bg-card/95 px-6 py-4 backdrop-blur supports-[backdrop-filter]:bg-card/80 sm:flex-row sm:items-center">
              <p className="text-xs leading-5 text-muted-foreground">
                测试连接会先保存当前表单。
              </p>
              <div className="flex flex-col gap-2 sm:ml-auto sm:flex-row">
                <Button
                  type="button"
                  variant="outline"
                  onClick={handleTestFromForm}
                  disabled={savingKey}
                  className="w-full sm:w-auto"
                >
                  {savingKey ? <Spinner size="sm" label="正在保存密钥" /> : <Wifi aria-hidden="true" />}
                  测试连接
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => resetKeyForm(true)}
                  disabled={savingKey}
                  className="w-full sm:w-auto"
                >
                  清空
                </Button>
                <Button type="submit" disabled={savingKey} className="w-full sm:w-auto">
                  {savingKey ? <Spinner size="sm" label="正在保存密钥" /> : <Check aria-hidden="true" />}
                  保存密钥
                </Button>
              </div>
            </CardFooter>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>完整流程教程</CardTitle>
          <CardDescription>
            从准备密钥到发布应用，每一步都标注了在哪台机器执行。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-center gap-2 rounded-xl border bg-muted/30 px-4 py-3 text-xs text-muted-foreground">
            <Badge variant="secondary">本机</Badge>
            <span>运行面板的这台电脑</span>
            <span className="text-border">/</span>
            <Badge variant="outline">服务器</Badge>
            <span>被部署的目标机器</span>
          </div>

          <GuideSection
            step="1"
            title="准备密钥"
            tag={<Badge variant="secondary">本机</Badge>}
            defaultOpen
          >
            <p>两种方式，选一种：</p>
            <p>
              <strong className="text-foreground">方式 A：面板生成（推荐）</strong>
              {' '}—— 点击上方「生成新密钥」，面板会在本仓库的{' '}
              <code className="font-mono text-foreground">.ssh-deploy/</code> 下生成一对空口令密钥，
              并自动登记。该目录已在 <code className="font-mono text-foreground">.gitignore</code> 中，不会被提交。
            </p>
            <p>
              <strong className="text-foreground">方式 B：登记已有私钥</strong>
              {' '}—— 如果已有密钥，在上方表单填写路径，例如{' '}
              <code className="font-mono text-foreground">D:/work/.ssh-deploy/deploy_key</code> 或{' '}
              <code className="font-mono text-foreground">~/.ssh/id_ed25519</code>，保存即可。
            </p>
            <p className="rounded-lg border border-warning/25 bg-warning-soft/60 px-3 py-2 text-warning">
              密钥必须没有口令：面板使用 <code className="font-mono">BatchMode=yes</code> 连接，
              带口令的密钥无法自动解锁。已有带口令的密钥，建议用方式 A 新建一把。
            </p>
          </GuideSection>

          <GuideSection
            step="2"
            title="把公钥装到服务器"
            tag={<Badge variant="outline">服务器</Badge>}
          >
            <p>
              在密钥列表点击该密钥的「公钥」按钮，复制公钥内容或整条安装命令。
            </p>
            <p>
              然后用能登录服务器的账号，在目标机上执行（换成你要用的账号）：
            </p>
            <GuideCode>{`mkdir -p ~/.ssh && chmod 700 ~/.ssh
echo 'ssh-ed25519 AAAA...你的公钥' >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys`}</GuideCode>
            <p>
              如果使用 <code className="font-mono text-foreground">root</code> 登录，就是 root 的{' '}
              <code className="font-mono text-foreground">~/.ssh</code>；
              要部署到别的账号，就切到那个账号再执行。
            </p>
            <p>也可以在本机用一条命令完成（会询问一次服务器密码）：</p>
            <GuideCode>ssh-copy-id -i ~/.ssh/deploy_key_xxx.pub root@服务器IP</GuideCode>
          </GuideSection>

          <GuideSection
            step="3"
            title="验证免密登录"
            tag={<Badge variant="secondary">本机</Badge>}
          >
            <p>回到本机执行，要求不输入密码就能返回 ok：</p>
            <GuideCode>ssh -i ~/.ssh/deploy_key_xxx -o BatchMode=yes root@服务器IP 'echo ok'</GuideCode>
            <p>
              也可以在面板密钥列表点击「测试」，直接填写服务器 IP。
              面板会用这条密钥试连并显示结果。
            </p>
            <p>
              不通时按顺序检查：公钥是否装进对应账号的{' '}
              <code className="font-mono text-foreground">authorized_keys</code>；
              <code className="font-mono text-foreground">~/.ssh</code> 是否为 700、
              <code className="font-mono text-foreground">authorized_keys</code> 是否为 600；
              文件属主是否就是该账号。
            </p>
          </GuideSection>

          <GuideSection
            step="4"
            title="新建项目并引用密钥"
            tag={<Badge variant="secondary">本机</Badge>}
          >
            <p>
              关闭本页，点击「新建项目」，在「服务器凭据」中使用
              「使用密钥库中的密钥」下拉选中刚登记的密钥。
            </p>
            <p>
              再填写项目 ID、本地代码目录、构建产物路径、目标服务器 IP、远端部署目录、
              启动命令（例如 <code className="font-mono text-foreground">start.sh start</code>）。
            </p>
          </GuideSection>

          <GuideSection
            step="5"
            title="发布"
            tag={(
              <span className="flex items-center gap-1">
                <Badge variant="secondary">本机</Badge>
                <span className="text-muted-foreground">→</span>
                <Badge variant="outline">服务器</Badge>
              </span>
            )}
          >
            <p>面板点击「发布」。本机负责构建、打包与上传，服务器只做三件事：</p>
            <GuideCode>{`/opt/myapp/temp/     接收上传的包（用完自动清理）
/opt/myapp/bak/      备份旧版本
/opt/myapp/app/      解压新版本 + 执行启动脚本`}</GuideCode>
            <p>
              服务器上不需要安装 systemd 单元、不需要创建用户、不需要写任何配置文件。
              只要 SSH 能登录、目录可写、有 bash 和 tar 就够了。
            </p>
          </GuideSection>

          <GuideSection
            step="!"
            title="出问题时的排查顺序"
            tag={<Badge variant="outline">本机 / 服务器</Badge>}
          >
            <p>
              <strong className="text-foreground">连不上</strong>
              {' '}→ 先在本机执行{' '}
              <code className="font-mono text-foreground">ssh -i 密钥 root@IP 'echo ok'</code>。
              面板的报错原文也会显示在测试结果中。
            </p>
            <p>
              <strong className="text-foreground">连上了但传不上去</strong>
              {' '}→ 检查目标目录写权限；执行{' '}
              <code className="font-mono text-foreground">df -h</code> 查看服务器磁盘空间。
            </p>
            <p>
              <strong className="text-foreground">传上去了但启动失败</strong>
              {' '}→ 面板会自动还原上一版。查看日志中的真实报错；常见原因是启动脚本没有执行位，
              可在项目配置的「可执行文件」中填写 <code className="font-mono text-foreground">start.sh</code>。
            </p>
            <p>
              <strong className="text-foreground">徽标显示「私钥缺失」</strong>
              {' '}→ 填写的路径在本机不存在，检查路径写法（推荐正斜杠{' '}
              <code className="font-mono text-foreground">/</code>，支持{' '}
              <code className="font-mono text-foreground">~</code>）。
            </p>
          </GuideSection>
        </CardContent>
      </Card>

      <Dialog
        open={generateOpen}
        onOpenChange={(open) => {
          if (!generating) setGenerateOpen(open);
        }}
      >
        <DialogContent size="lg">
          <DialogHeader>
            <DialogTitle>生成新的 SSH 密钥</DialogTitle>
            <DialogDescription>
              在本机生成一对无口令的 Ed25519 密钥，并自动登记到密钥库。文件名留空时使用 deploy_key。
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={handleGenerateKey} noValidate>
            <fieldset disabled={generating} className="min-w-0">
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-2">
                  <Label htmlFor="generate-key-id">密钥 ID *</Label>
                  <Input
                    id="generate-key-id"
                    value={generateForm.id}
                    onChange={(event) => updateGenerateField('id', event.target.value)}
                    placeholder="prod-key"
                    pattern="[a-z0-9][a-z0-9_\-]{0,31}"
                    required
                    spellCheck={false}
                    autoCapitalize="off"
                    autoCorrect="off"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="generate-key-filename">文件名</Label>
                  <Input
                    id="generate-key-filename"
                    value={generateForm.filename}
                    onChange={(event) => updateGenerateField('filename', event.target.value)}
                    placeholder="deploy_key"
                    spellCheck={false}
                    autoCapitalize="off"
                    autoCorrect="off"
                  />
                </div>
                <div className="space-y-2 sm:col-span-2">
                  <Label htmlFor="generate-key-name">别名</Label>
                  <Input
                    id="generate-key-name"
                    value={generateForm.name}
                    onChange={(event) => updateGenerateField('name', event.target.value)}
                    placeholder="生产机密钥"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="generate-key-user">默认 SSH 用户</Label>
                  <Input
                    id="generate-key-user"
                    value={generateForm.user}
                    onChange={(event) => updateGenerateField('user', event.target.value)}
                    placeholder="root"
                    spellCheck={false}
                    autoCapitalize="off"
                    autoCorrect="off"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="generate-key-port">默认端口</Label>
                  <Input
                    id="generate-key-port"
                    type="number"
                    inputMode="numeric"
                    min={0}
                    max={65535}
                    step={1}
                    value={generateForm.port}
                    onChange={(event) => updateGenerateField('port', event.target.value)}
                    placeholder="22"
                  />
                </div>
                <div className="space-y-2 sm:col-span-2">
                  <Label htmlFor="generate-key-note">备注</Label>
                  <Textarea
                    id="generate-key-note"
                    value={generateForm.note}
                    onChange={(event) => updateGenerateField('note', event.target.value)}
                    placeholder="华东区 / 运维共用"
                    rows={2}
                    className="min-h-16"
                  />
                </div>
              </div>

              <div className="mt-4 rounded-lg border bg-muted/40 px-3 py-2.5 text-xs leading-5 text-muted-foreground">
                密钥将保存到 <code className="font-mono text-foreground">{sshDir || '默认密钥目录'}</code>。
                如果同名文件已存在，生成会失败，请更换文件名。
              </div>

              {generateError ? (
                <div
                  role="alert"
                  className="mt-4 flex items-start gap-2 rounded-lg border border-destructive/25 bg-danger-soft px-3 py-2.5 text-sm text-destructive"
                >
                  <XCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                  <span className="break-words">{generateError}</span>
                </div>
              ) : null}
            </fieldset>

            <DialogFooter className="mt-6">
              <Button
                type="button"
                variant="outline"
                onClick={() => setGenerateOpen(false)}
                disabled={generating}
              >
                取消
              </Button>
              <Button type="submit" disabled={generating}>
                {generating ? <Spinner size="sm" label="正在生成密钥" /> : <KeyRound aria-hidden="true" />}
                {generating ? '生成中…' : '生成密钥'}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog
        open={testDialog !== null}
        onOpenChange={(open) => {
          if (!testing && !open) setTestDialog(null);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>测试 SSH 连接</DialogTitle>
            <DialogDescription>
              使用密钥「{testDialog?.key.name || testDialog?.key.id || ''}」连接指定主机。
              测试不会修改服务器配置，但会更新密钥保存的测试主机。
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4">
            <div className="rounded-lg border bg-muted/40 px-3 py-2.5 text-xs leading-5 text-muted-foreground">
              <p className="break-all">
                私钥：<code className="font-mono text-foreground">{testDialog?.key.path}</code>
              </p>
              <p>
                账号：<code className="font-mono text-foreground">{testDialog?.key.user || '默认用户'}</code>
                {' '}· 端口：<code className="font-mono text-foreground">{testDialog?.key.port || 22}</code>
              </p>
            </div>

            <div className="space-y-2">
              <Label htmlFor="ssh-test-host">测试主机 *</Label>
              <Input
                id="ssh-test-host"
                value={testHost}
                onChange={(event) => {
                  setTestHost(event.target.value);
                  if (testError) setTestError('');
                }}
                placeholder="10.0.2.11"
                disabled={testing}
                required
                spellCheck={false}
                autoCapitalize="off"
                autoCorrect="off"
              />
              <p className="text-xs leading-5 text-muted-foreground">
                填写 IP 或域名，不支持端口、用户名或协议前缀。
              </p>
            </div>

            {testError ? (
              <div
                role="alert"
                className="flex items-start gap-2 rounded-lg border border-destructive/25 bg-danger-soft px-3 py-2.5 text-sm text-destructive"
              >
                <XCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                <span className="break-words">{testError}</span>
              </div>
            ) : null}

            {testDialog?.result ? (
              <TestResultPanel result={testDialog.result} checkedAt={testDialog.checkedAt} />
            ) : null}
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => setTestDialog(null)} disabled={testing}>
              关闭
            </Button>
            <Button onClick={handleRunTest} disabled={testing}>
              {testing ? <Spinner size="sm" label="正在测试 SSH 连接" /> : <Wifi aria-hidden="true" />}
              {testing ? '测试中…' : '开始测试'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!deleting && !open) setDeleteTarget(null);
        }}
      >
        <DialogContent size="sm">
          <DialogHeader>
            <DialogTitle>移除密钥登记</DialogTitle>
            <DialogDescription>
              确定从密钥库移除「{deleteTarget?.name || deleteTarget?.id || ''}」吗？
              此操作只删除面板登记，不会删除磁盘上的私钥或公钥文件。
            </DialogDescription>
          </DialogHeader>

          {deleteTarget && deleteTarget.usage > 0 ? (
            <div className="rounded-lg border border-warning/25 bg-warning-soft/60 px-3 py-2.5 text-sm leading-6 text-warning">
              该密钥仍被 {deleteTarget.usage} 个项目引用：
              {deleteTarget.used_by.join('、')}。请先在项目配置中解除引用。
            </div>
          ) : null}

          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteTarget(null)} disabled={deleting}>
              取消
            </Button>
            <Button
              variant="destructive"
              onClick={handleDeleteKey}
              disabled={deleting || (deleteTarget?.usage ?? 0) > 0}
            >
              {deleting ? <Spinner size="sm" label="正在移除密钥" /> : <Trash2 aria-hidden="true" />}
              {deleting ? '移除中…' : '确认移除'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={publicKey !== null}
        onOpenChange={(open) => {
          if (!open) {
            setPublicKey(null);
            setCopied(null);
          }
        }}
      >
        <DialogContent size="lg">
          <DialogHeader>
            <DialogTitle>{publicKey?.name || publicKey?.id || '密钥'}的公钥</DialogTitle>
            <DialogDescription>
              公钥可以公开。把它安装到目标服务器对应账号的 authorized_keys 中即可。
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-5">
            <section className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-foreground">公钥内容</h3>
                <Button variant="outline" size="sm" onClick={handleCopyPublicKey}>
                  {copied === 'public' ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
                  {copied === 'public' ? '已复制' : '复制公钥'}
                </Button>
              </div>
              <pre className="scrollbar-thin max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-lg border bg-muted/40 px-3 py-2.5 font-mono text-xs leading-6 text-foreground">
                {publicKey?.pubkey || '读不到公钥：可能缺少 .pub，且私钥带有口令。'}
              </pre>
            </section>

            <section className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-foreground">在目标服务器执行</h3>
                <Button variant="outline" size="sm" onClick={handleCopyCommand} disabled={!publicKey?.pubkey}>
                  {copied === 'command' ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
                  {copied === 'command' ? '已复制' : '复制命令'}
                </Button>
              </div>
              <p className="text-xs leading-5 text-muted-foreground">
                以下命令以 <code className="font-mono text-foreground">{installUser}</code> 账号为例；
                如果项目使用其他账号，请先切换到对应账号。
              </p>
              <pre className="scrollbar-thin overflow-x-auto rounded-lg border bg-background px-3 py-2.5 font-mono text-xs leading-6 text-foreground">
                {installCommand}
              </pre>
            </section>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}
