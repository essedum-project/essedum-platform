/** Lines kept in the log viewer. Older lines are dropped so long runs do not grow the DOM without bound. */
export const LOG_LINE_CAP = 5000;

export type LogLevel = 'error' | 'warn' | 'metric' | 'info';

export interface LogEntry {
  /** 1-based line number within the current connection; also the stable identity for ngFor. */
  n: number;
  text: string;
  level: LogLevel;
}

const ERROR_RE = /\b(error|exception|traceback|fatal|failed|failure)\b/i;
const WARN_RE = /\bwarn(ing)?\b/i;
const METRIC_RE = /\b(epoch|loss|accuracy|eval)\b/i;

export function classifyLine(text: string): LogLevel {
  if (ERROR_RE.test(text)) return 'error';
  if (WARN_RE.test(text)) return 'warn';
  if (METRIC_RE.test(text)) return 'metric';
  return 'info';
}

/** Splits a text stream into lines. A partial last line is held until a later chunk completes it. */
export class LineSplitter {
  private carry = '';

  push(chunk: string): string[] {
    const parts = (this.carry + chunk).split('\n');
    this.carry = parts.pop() ?? '';
    return parts.map(stripCr);
  }

  /** Returns the held partial line when the stream ends. */
  end(): string[] {
    const rest = this.carry;
    this.carry = '';
    return rest ? [stripCr(rest)] : [];
  }
}

function stripCr(line: string): string {
  return line.endsWith('\r') ? line.slice(0, -1) : line;
}

/** Appends entries and keeps only the newest `cap` of them. */
export function appendCapped(buffer: LogEntry[], entries: LogEntry[], cap = LOG_LINE_CAP): LogEntry[] {
  const merged = buffer.concat(entries);
  return merged.length > cap ? merged.slice(merged.length - cap) : merged;
}
