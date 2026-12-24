/** Lines kept in the log viewer. Older lines are dropped so long runs do not grow the DOM without bound. */
export const LOG_LINE_CAP = 5000;

export type LogLevel = 'error' | 'warn' | 'metric' | 'info';

export interface LogEntry {
  /** 1-based line number within the current connection; also the stable identity for ngFor. */
  n: number;
  text: string;
  level: LogLevel;
}

/**
 * An explicit level written by a logging framework, at the start of the line or after a timestamp and bracketed
 * fields: "ERROR: ...", "INFO:     Started ...", "2026-12-24 05:15:40.374 [svc] [main] ERROR c.l.Foo ...". When one is
 * there it decides the level, so "INFO ... failed=0" is not shown as an error.
 */
const LEVEL_RE =
  /^(?:(?:\d{4}-\d{2}-\d{2}[T ])?\d{2}:\d{2}:\d{2}[.,\d]*Z?\s+)?(?:\[[^\]]*\]\s*)*[[(]?(CRITICAL|FATAL|ERROR|WARNING|WARN|INFO|DEBUG|TRACE)\b/;

/** Exception class names such as NameError, KeyError, ModuleNotFoundError, java.io.IOException (not val_error). */
const EXCEPTION_NAME_RE = /\b[A-Z][A-Za-z]*(?:Error|Exception)\b/;
const ERROR_RE = /\b(?:error|exception|traceback|fatal|critical|panic|failed|failure|segmentation fault|out of memory|oomkilled)\b/i;
const WARNING_NAME_RE = /\b[A-Z][A-Za-z]*Warning\b/;
const WARN_RE = /\b(?:warn|warning|deprecated)\b/i;
const METRIC_RE = /\b(?:epoch|loss|accuracy|eval)\b/i;

/** "0 errors", "failed=0", "errors: 0" are good news, not errors. */
const ZERO_COUNT_RE = /\b0\s+(?:errors?|failed|failures?|warnings?)\b|\b(?:errors?|failed|failures?|warnings?)\s*[=:]\s*0\b/gi;

const PY_TRACEBACK_START_RE = /^Traceback \(most recent call last\)/;
/** A Java/Kotlin stack frame or the "... n more" / "Caused by:" lines of one. */
const JAVA_FRAME_RE = /^\s+at\s+\S+\(|^\s*\.\.\.\s+\d+\s+(?:more|common frames omitted)|^Caused by:/;

/**
 * Decides how a log line is shown. It remembers whether it is inside a Python traceback, so the whole block (the
 * header, every "File ..." frame with its code line, and the final "NameError: ..." line) is marked as an error,
 * not just the lines that happen to contain a keyword. Use one instance per connection, lines in order.
 */
export class LogClassifier {
  private inTraceback = false;

  classify(text: string): LogLevel {
    if (PY_TRACEBACK_START_RE.test(text)) {
      this.inTraceback = true;
      return 'error';
    }
    if (this.inTraceback) {
      if (/^\s+\S/.test(text)) return 'error'; // frame, code line or caret marker
      this.inTraceback = false;
      if (text.trim() !== '') return 'error'; // the exception line that ends the traceback
    }
    if (JAVA_FRAME_RE.test(text)) return 'error';

    const explicit = LEVEL_RE.exec(text)?.[1];
    if (explicit) {
      if (explicit === 'ERROR' || explicit === 'CRITICAL' || explicit === 'FATAL') return 'error';
      if (explicit === 'WARN' || explicit === 'WARNING') return 'warn';
      return METRIC_RE.test(text) ? 'metric' : 'info';
    }

    const body = text.replace(ZERO_COUNT_RE, '');
    if (EXCEPTION_NAME_RE.test(body) || ERROR_RE.test(body)) return 'error';
    if (WARNING_NAME_RE.test(body) || WARN_RE.test(body)) return 'warn';
    if (METRIC_RE.test(body)) return 'metric';
    return 'info';
  }
}

/** Classifies one line on its own. A traceback is only recognised across lines by {@link LogClassifier}. */
export function classifyLine(text: string): LogLevel {
  return new LogClassifier().classify(text);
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
