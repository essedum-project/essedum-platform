import { LogEntry, LineSplitter, LogClassifier, appendCapped, classifyLine } from './deployment-log.utils';

describe('deployment log utils', () => {
  it('holds a partial line until a later chunk completes it', () => {
    const splitter = new LineSplitter();
    expect(splitter.push('epoch 1 lo')).toEqual([]);
    expect(splitter.push('ss=0.4\nepoch 2')).toEqual(['epoch 1 loss=0.4']);
    expect(splitter.end()).toEqual(['epoch 2']);
  });

  it('strips CRLF line endings', () => {
    expect(new LineSplitter().push('a\r\nb\r\n')).toEqual(['a', 'b']);
  });

  it('keeps only the newest entries when over the cap', () => {
    const entry = (n: number): LogEntry => ({ n, text: '', level: 'info' });
    const kept = appendCapped([entry(1), entry(2), entry(3)], [entry(4), entry(5)], 3);
    expect(kept.map(e => e.n)).toEqual([3, 4, 5]);
  });

  it('classifies error, warning and metric lines', () => {
    expect(classifyLine('Traceback (most recent call last)')).toBe('error');
    expect(classifyLine('WARNING: learning rate is high')).toBe('warn');
    expect(classifyLine('epoch 3 loss=0.21')).toBe('metric');
    expect(classifyLine('downloading dataset')).toBe('info');
  });
});

describe('LogClassifier', () => {
  const levels = (lines: string[]) => {
    const classifier = new LogClassifier();
    return lines.map(l => classifier.classify(l));
  };

  it('marks every line of a real Python traceback as an error, including the NameError line', () => {
    // The log of a pipeline container that failed on `print(v1)`.
    const traceback = [
      'Traceback (most recent call last):',
      '  File "/app/main.py", line 21, in <module>',
      "    runpy.run_path('LEOTSTM50915_leo1311.py', run_name='__main__')",
      '  File "<frozen runpy>", line 291, in run_path',
      '  File "LEOTSTM50915_leo1311.py", line 1, in <module>',
      '    print(v1);',
      '          ^^',
      "NameError: name 'v1' is not defined",
    ];
    expect(levels(traceback)).toEqual(traceback.map(() => 'error'));
  });

  it('stops treating lines as part of the traceback once the exception line has ended it', () => {
    expect(levels(['Traceback (most recent call last):', '  File "a.py", line 1', 'KeyError: 1', 'retrying', 'INFO: ok']))
      .toEqual(['error', 'error', 'error', 'info', 'info']);
  });

  it('recognises exception class names that the word "error" alone would miss', () => {
    for (const line of ["NameError: name 'x' is not defined", 'ModuleNotFoundError: No module named torch',
      'IndentationError: unexpected indent', 'java.io.IOException: Connection reset', 'ValueError: bad shape']) {
      expect(classifyLine(line)).withContext(line).toBe('error');
    }
  });

  it('does not flag metric names or good news as errors', () => {
    expect(classifyLine('val_error=0.21')).toBe('info');
    expect(classifyLine('tests finished: 12 passed, 0 failed')).toBe('info');
    expect(classifyLine('errors: 0')).toBe('info');
    expect(classifyLine('epoch 4 loss=0.30 error_rate=0.05')).toBe('metric');
  });

  it('lets an explicit log level decide, whatever words the message contains', () => {
    expect(classifyLine('INFO:     Started server process [1]')).toBe('info');
    expect(classifyLine('INFO: retry after failed attempt')).toBe('info');
    expect(classifyLine('WARNING:root:disk almost full')).toBe('warn');
    expect(classifyLine('ERROR:root:could not connect')).toBe('error');
    expect(classifyLine('DEBUG some detail')).toBe('info');
    expect(classifyLine('2026-12-24 05:15:40.374 [icip-service] [pool-3-thread-1] ERROR c.l.i.StartupCleaner - boom')).toBe('error');
    expect(classifyLine('2026-12-24 05:16:11.459 [icip-service] [exec-5] WARN  o.s.d.Foo - careful')).toBe('warn');
    expect(classifyLine('2026-12-24 05:16:11.459 [icip-service] [exec-5] INFO  o.s.d.Foo - started')).toBe('info');
  });

  it('marks Java stack frames as errors', () => {
    expect(levels(['java.lang.IllegalStateException: boom', '\tat com.foo.Bar.baz(Bar.java:10)', 'Caused by: x', '\t... 12 more']))
      .toEqual(['error', 'error', 'error', 'error']);
  });

  it('marks warnings, including named Python warnings', () => {
    expect(classifyLine('/app/x.py:3: DeprecationWarning: use y instead')).toBe('warn');
    expect(classifyLine('this API is deprecated')).toBe('warn');
  });

  it('shows ordinary access-log and output lines as info', () => {
    expect(classifyLine('INFO:     127.0.0.1:5000 - "GET /health HTTP/1.1" 200 OK')).toBe('info');
    expect(classifyLine('Loading model from /models/churn.pkl')).toBe('info');
    expect(classifyLine('')).toBe('info');
  });
});
