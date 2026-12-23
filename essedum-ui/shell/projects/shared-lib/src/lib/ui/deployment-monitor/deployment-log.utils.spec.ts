import { LogEntry, LineSplitter, appendCapped, classifyLine } from './deployment-log.utils';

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
