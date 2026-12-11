/** 日志页用的纯函数：默认配置、高亮切片、级别识别、路径缩写。 */

import type { LogSourceConfig } from './types';

export interface HighlightSegment {
  text: string;
  hit: boolean;
}

export type LogLevel = 'error' | 'warn' | 'info' | 'debug' | 'other';

/** 和后端 _default_log_sources() 保持一致的默认日志源（按项目 id 推导）。 */
export function defaultLogSources(projectId: string): LogSourceConfig[] {
  const id = projectId.trim();
  if (!id) return [];
  return [
    {
      id: 'info',
      name: 'info 日志',
      path: '{root}/logs/{id}-info.log',
      history_dir: '{root}/logs/info',
      history_glob: '{id}-info-*.log',
      encoding: 'utf-8',
    },
    {
      id: 'error',
      name: 'error 日志',
      path: '{root}/logs/{id}-error.log',
      history_dir: '{root}/logs/error',
      history_glob: '{id}-error-*.log',
      encoding: 'utf-8',
    },
  ];
}

/** 把用户输入当普通字符串处理，避免关键字里的正则元字符报错。 */
export function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/**
 * 把一行按关键字切成「命中 / 非命中」片段，供 <mark> 渲染。
 * 空关键字返回整行；大小写默认不敏感。
 */
export function highlightSegments(
  text: string,
  query: string,
  ignoreCase = true,
): HighlightSegment[] {
  const keyword = query.trim();
  if (!keyword) return [{ text, hit: false }];
  const re = new RegExp(escapeRegExp(keyword), ignoreCase ? 'gi' : 'g');
  const segments: HighlightSegment[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  while ((match = re.exec(text)) !== null) {
    if (match.index > last) segments.push({ text: text.slice(last, match.index), hit: false });
    segments.push({ text: match[0], hit: true });
    last = match.index + match[0].length;
    // 零宽匹配（理论上关键字非空不会发生）也要防止死循环
    if (match[0].length === 0) re.lastIndex += 1;
  }
  if (last < text.length) segments.push({ text: text.slice(last), hit: false });
  return segments.length ? segments : [{ text, hit: false }];
}

/** 从日志行里粗略识别级别（只用于配色，不做解析）。 */
export function detectLevel(line: string): LogLevel {
  if (/\b(ERROR|FATAL|SEVERE|PANIC)\b/i.test(line) || /Exception|失败/.test(line)) return 'error';
  if (/\b(WARN|WARNING)\b/i.test(line) || /警告/.test(line)) return 'warn';
  if (/\b(INFO)\b/i.test(line) || /信息/.test(line)) return 'info';
  if (/\b(DEBUG|TRACE)\b/i.test(line) || /调试/.test(line)) return 'debug';
  return 'other';
}

/** 终端里不换行地显示长路径：保留头尾。 */
export function shortPath(path: string, maxLength = 72): string {
  const value = (path || '').trim();
  if (value.length <= maxLength) return value;
  const head = value.slice(0, Math.max(8, Math.floor(maxLength * 0.45)));
  const tail = value.slice(-(maxLength - head.length - 1));
  return `${head}…${tail}`;
}
