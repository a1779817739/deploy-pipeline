import { useEffect, useRef, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { toast } from 'sonner';
import { Button, type ButtonProps } from '@/components/ui';

/** Copy with a fallback for panels opened outside a secure browser context. */
export async function copyText(text: string, successMessage = '已复制到剪贴板'): Promise<boolean> {
  const value = text ?? '';
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(value);
    } else {
      const textarea = document.createElement('textarea');
      textarea.value = value;
      textarea.setAttribute('readonly', '');
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      const copied = document.execCommand('copy');
      textarea.remove();
      if (!copied) throw new Error('copy command failed');
    }
    toast.success(successMessage);
    return true;
  } catch {
    toast.error('复制失败，请手动选择文本');
    return false;
  }
}

type CopyButtonProps = Omit<ButtonProps, 'children' | 'onClick'> & {
  text: string;
  label?: string;
  successMessage?: string;
  showLabel?: boolean;
};

export function CopyButton({
  text,
  label = '复制',
  successMessage,
  showLabel = false,
  ...props
}: CopyButtonProps) {
  const [copied, setCopied] = useState(false);
  const resetTimer = useRef<number | undefined>(undefined);

  useEffect(() => () => {
    if (resetTimer.current !== undefined) window.clearTimeout(resetTimer.current);
  }, []);

  const handleCopy = async () => {
    const ok = await copyText(text, successMessage);
    if (!ok) return;
    setCopied(true);
    if (resetTimer.current !== undefined) window.clearTimeout(resetTimer.current);
    resetTimer.current = window.setTimeout(() => setCopied(false), 1600);
  };

  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      {...props}
      onClick={() => void handleCopy()}
      aria-label={props['aria-label'] ?? label}
    >
      {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
      {showLabel ? <span>{copied ? '已复制' : label}</span> : null}
    </Button>
  );
}
