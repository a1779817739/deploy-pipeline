import { useEffect, useState, type FormEvent } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  KeyRound,
  RefreshCw,
  Save,
  Sparkles,
} from 'lucide-react';
import { toast } from 'sonner';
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
  Switch,
} from '@/components/ui';
import { loadLlmSettings, saveLlmSettings } from '@/lib/api';
import type { LlmSettings } from '@/lib/types';

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export default function AiSettingsPage() {
  const [settings, setSettings] = useState<LlmSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const [enabled, setEnabled] = useState(true);
  const [baseUrl, setBaseUrl] = useState('');
  const [model, setModel] = useState('');
  const [apiKeyFile, setApiKeyFile] = useState('llm.key');
  const [apiKeyEnv, setApiKeyEnv] = useState('PANEL_LLM_API_KEY');
  const [timeout, setTimeoutValue] = useState('120');
  const [maxTokens, setMaxTokens] = useState('8192');
  const [maxEvidence, setMaxEvidence] = useState('16');
  const [allowHostnames, setAllowHostnames] = useState(false);
  const [apiKey, setApiKey] = useState('');

  function apply(next: LlmSettings) {
    setSettings(next);
    setEnabled(next.enabled);
    setBaseUrl(next.base_url);
    setModel(next.model);
    setApiKeyFile(next.api_key_file || 'llm.key');
    setApiKeyEnv(next.api_key_env || '');
    setTimeoutValue(String(next.timeout || 120));
    setMaxTokens(String(next.max_tokens || 8192));
    setMaxEvidence(String(next.max_evidence_kb || 16));
    setAllowHostnames(Boolean(next.allow_hostnames));
    setApiKey('');
  }

  async function reload() {
    setLoading(true);
    setError('');
    try {
      apply(await loadLlmSettings());
    } catch (loadError) {
      setError(errorMessage(loadError));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void reload();
  }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError('');
    try {
      const next = await saveLlmSettings({
        enabled,
        base_url: baseUrl,
        model,
        api_key_file: apiKeyFile,
        api_key_env: apiKeyEnv,
        timeout: Number(timeout),
        max_tokens: Number(maxTokens),
        max_evidence_kb: Number(maxEvidence),
        allow_hostnames: allowHostnames,
        ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
      });
      apply(next);
      toast.success('AI 模型配置已保存');
    } catch (saveError) {
      setError(errorMessage(saveError));
    } finally {
      setSaving(false);
    }
  }

  async function clearKey() {
    if (!window.confirm('确定清除面板保存的 API Key 文件？环境变量里的 Key 不受影响。')) return;
    setSaving(true);
    setError('');
    try {
      const next = await saveLlmSettings({ clear_key: true });
      apply(next);
      toast.success('已清除 Key 文件');
    } catch (clearError) {
      setError(errorMessage(clearError));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="mx-auto w-full max-w-4xl space-y-6">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <span className="flex size-11 shrink-0 items-center justify-center rounded-xl border border-border bg-card text-primary shadow-card">
            <Sparkles className="size-5" strokeWidth={1.8} aria-hidden="true" />
          </span>
          <div className="min-w-0 space-y-1">
            <h1 className="text-xl font-semibold tracking-tight text-foreground sm:text-2xl">AI 模型</h1>
            <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
              配置「性能诊断」的 AI 解读。模型只收到脱敏后的指标、规则和热点栈；不含 heap dump、原始日志或源码。
            </p>
          </div>
        </div>
        <Button variant="outline" size="sm" onClick={() => void reload()} disabled={loading || saving}>
          <RefreshCw className={loading ? 'animate-spin' : ''} aria-hidden="true" /> 刷新
        </Button>
      </header>

      {error ? (
        <div className="rounded-xl border border-destructive/20 bg-danger-soft px-4 py-3 text-sm text-destructive">
          {error}
        </div>
      ) : null}

      {loading || !settings ? (
        <div className="flex items-center gap-2 rounded-xl border border-border bg-card px-4 py-10 text-sm text-muted-foreground">
          <Spinner aria-hidden="true" /> 读取配置…
        </div>
      ) : (
        <form onSubmit={(event) => void save(event)} className="space-y-5">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle>模型连接</CardTitle>
                <Badge variant={enabled ? 'success' : 'outline'}>{enabled ? '已启用' : '已关闭'}</Badge>
                {settings.has_key ? (
                  <Badge variant="success" className="gap-1"><CheckCircle2 className="size-3" /> Key 已配置</Badge>
                ) : (
                  <Badge variant="warning" className="gap-1"><AlertTriangle className="size-3" /> Key 未配置</Badge>
                )}
              </div>
              <CardDescription>
                兼容 OpenAI 的 <code className="font-mono">/chat/completions</code>；默认 DeepSeek。
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex items-center justify-between gap-4 rounded-xl border border-border bg-muted/30 px-3 py-3">
                <div>
                  <div className="text-sm font-medium text-foreground">启用 AI 解读</div>
                  <div className="text-xs text-muted-foreground">关闭后，报告页的 AI 按钮只显示提示，不会发送任何数据。</div>
                </div>
                <Switch checked={enabled} onCheckedChange={setEnabled} aria-label="启用 AI 解读" />
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="llm-base-url">Base URL</Label>
                  <Input
                    id="llm-base-url"
                    value={baseUrl}
                    onChange={(event) => setBaseUrl(event.target.value)}
                    placeholder="https://api.deepseek.com/v1"
                    autoComplete="off"
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="llm-model">模型</Label>
                  <Input
                    id="llm-model"
                    value={model}
                    onChange={(event) => setModel(event.target.value)}
                    placeholder="deepseek-chat"
                    autoComplete="off"
                  />
                </div>
              </div>
              <div className="text-[11px] leading-relaxed text-muted-foreground">
                OpenAI / New API 兼容网关的 Base URL 通常以 <code className="font-mono">/v1</code> 结尾，
                例如 <code className="font-mono">http://your-gateway:3008/v1</code>；
                只填主机地址会返回 HTML 首页，而不是模型响应。
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2"><KeyRound className="size-4" /> API Key</CardTitle>
              <CardDescription>
                Key 只写入 <code className="font-mono">panel/{apiKeyFile || 'llm.key'}</code>，不会保存进
                <code className="mx-1 font-mono">projects.json</code>，也不会回传给页面。
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="space-y-1.5">
                <Label htmlFor="llm-key">API Key</Label>
                <Input
                  id="llm-key"
                  type="password"
                  value={apiKey}
                  onChange={(event) => setApiKey(event.target.value)}
                  placeholder={settings.has_key ? '已配置，留空表示不修改' : '粘贴 API Key'}
                  autoComplete="new-password"
                />
                <div className="text-[11px] text-muted-foreground">
                  {settings.has_key
                    ? `当前来源：${settings.key_source || '已配置'}`
                    : '也可以设置环境变量；通过 WMI/pythonw 后台启动时不会继承终端临时环境变量，推荐用文件。'}
                </div>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <div className="space-y-1.5">
                  <Label htmlFor="llm-key-file">Key 文件名</Label>
                  <Input
                    id="llm-key-file"
                    value={apiKeyFile}
                    onChange={(event) => setApiKeyFile(event.target.value)}
                    placeholder="llm.key"
                    autoComplete="off"
                  />
                  <div className="text-[11px] text-muted-foreground">只允许 panel 目录下的文件名，默认 <code className="font-mono">llm.key</code>。</div>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="llm-key-env">环境变量名（可选）</Label>
                  <Input
                    id="llm-key-env"
                    value={apiKeyEnv}
                    onChange={(event) => setApiKeyEnv(event.target.value)}
                    placeholder="PANEL_LLM_API_KEY"
                    autoComplete="off"
                  />
                  <div className="text-[11px] text-muted-foreground">设置后优先读环境变量，没有再读文件。</div>
                </div>
              </div>
              {settings.has_key ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-muted/30 px-3 py-2">
                  <div className="text-xs text-muted-foreground">
                    已配置 Key；页面不会显示明文。需要替换时直接粘贴新 Key 保存。
                  </div>
                  <Button type="button" variant="ghost" size="sm" onClick={() => void clearKey()} disabled={saving}>
                    清除 Key 文件
                  </Button>
                </div>
              ) : null}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>证据与请求</CardTitle>
              <CardDescription>控制发给模型的证据大小和脱敏范围。</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-4 sm:grid-cols-3">
                <div className="space-y-1.5">
                  <Label htmlFor="llm-timeout">超时（秒）</Label>
                  <Input
                    id="llm-timeout"
                    type="number"
                    min={5}
                    max={300}
                    value={timeout}
                    onChange={(event) => setTimeoutValue(event.target.value)}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="llm-max-tokens">最大输出 tokens</Label>
                  <Input
                    id="llm-max-tokens"
                    type="number"
                    min={256}
                    max={8192}
                    step={256}
                    value={maxTokens}
                    onChange={(event) => setMaxTokens(event.target.value)}
                  />
                  <div className="text-[11px] text-muted-foreground">推理模型会先消耗 tokens 思考；太小会没有最终 JSON。</div>
                </div>
                <div className="space-y-1.5">
                  <Label htmlFor="llm-evidence">证据上限（KB）</Label>
                  <Input
                    id="llm-evidence"
                    type="number"
                    min={4}
                    max={64}
                    value={maxEvidence}
                    onChange={(event) => setMaxEvidence(event.target.value)}
                  />
                </div>
              </div>
              <div className="flex items-center justify-between gap-4 rounded-xl border border-border bg-muted/30 px-3 py-3">
                <div>
                  <div className="text-sm font-medium text-foreground">保留主机名 / 内网 IP</div>
                  <div className="text-xs text-muted-foreground">默认关闭，发送前会把 IPv4 掩码。</div>
                </div>
                <Switch checked={allowHostnames} onCheckedChange={setAllowHostnames} aria-label="保留主机名和内网 IP" />
              </div>
              <Separator />
              <div className="flex items-start gap-2 text-[11px] leading-relaxed text-muted-foreground">
                <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
                模型输出只作为排查建议，不自动执行命令、不改配置；每次发送都需要在报告页确认。
              </div>
            </CardContent>
            <CardFooter className="justify-end gap-2">
              <Button type="submit" disabled={saving}>
                {saving ? <Spinner aria-hidden="true" /> : <Save aria-hidden="true" />}
                保存配置
              </Button>
            </CardFooter>
          </Card>
        </form>
      )}
    </div>
  );
}
