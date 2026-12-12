import { useEffect, useRef } from 'react';
import { toast } from 'sonner';

/** 当前页面正在运行的前端 bundle 文件名（index-xxxx.js）。 */
function currentBundleName(): string {
  try {
    const script = Array.from(document.scripts).find(
      (el) => el.type === 'module' && el.getAttribute('src'),
    );
    if (!script) return '';
    const src = script.getAttribute('src') || '';
    return src.split('/').pop() || '';
  } catch {
    return '';
  }
}

/**
 * 面板是常驻网页：更新 static/ 后，已经打开的标签页仍会一直跑旧 JS，
 * 表现为「新功能看不到」。这里每隔一段时间比对服务端 index.html 引用的
 * bundle，一旦发现变了就提示刷新。
 */
export function UpdateWatcher() {
  const notified = useRef(false);

  useEffect(() => {
    const current = currentBundleName();
    if (!current) return;

    let stopped = false;

    const check = async () => {
      if (stopped || notified.current) return;
      try {
        const response = await fetch('/', { cache: 'no-store' });
        if (!response.ok) return;
        const html = await response.text();
        const match = html.match(/assets\/(index-[^"'/]+\.js)/);
        const served = match ? match[1] : '';
        if (stopped || notified.current) return;
        if (served && served !== current) {
          notified.current = true;
          toast('面板已更新', {
            description: '有新版本，刷新后生效。',
            duration: Infinity,
            action: {
              label: '立即刷新',
              onClick: () => window.location.reload(),
            },
          });
        }
      } catch {
        /* 网络抖动忽略，下一轮再试 */
      }
    };

    const first = window.setTimeout(check, 8000);
    const timer = window.setInterval(check, 60000);
    return () => {
      stopped = true;
      window.clearTimeout(first);
      window.clearInterval(timer);
    };
  }, []);

  return null;
}
