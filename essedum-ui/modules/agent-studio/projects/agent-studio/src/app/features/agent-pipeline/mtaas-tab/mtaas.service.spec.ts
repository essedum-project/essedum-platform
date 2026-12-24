import {
  isProblemDetails,
  isQuotaExceeded,
  mapProblemDetails,
  normalizeRunState,
  stepForFieldErrors,
} from './mtaas.service';

describe('mtaas helpers', () => {
  describe('stepForFieldErrors', () => {
    it('returns null for no errors', () => {
      expect(stepForFieldErrors({})).toBeNull();
    });

    it('maps fields to wizard steps', () => {
      expect(stepForFieldErrors({ 'params.epochs': ['x'] })).toBe('parameters');
      expect(stepForFieldErrors({ datasetId: ['x'] })).toBe('dataset');
      expect(stepForFieldErrors({ 'resources.gpus': ['x'] })).toBe('resources');
      expect(stepForFieldErrors({ computeTargetId: ['x'] })).toBe('resources');
      expect(stepForFieldErrors({ templateId: ['x'] })).toBe('template');
    });
  });

  describe('normalizeRunState', () => {
    it('normalizes backend states', () => {
      expect(normalizeRunState('STARTED')).toBe('RUNNING');
      expect(normalizeRunState('completed')).toBe('SUCCEEDED');
      expect(normalizeRunState('ERROR')).toBe('FAILED');
      expect(normalizeRunState('QUEUED')).toBe('QUEUED');
      expect(normalizeRunState('???')).toBe('PENDING');
    });
  });

  describe('problem details', () => {
    it('detects RFC 7807 payloads', () => {
      expect(isProblemDetails({ title: 'x', status: 400 })).toBeTrue();
      expect(isProblemDetails('nope')).toBeFalse();
    });

    it('maps unknown errors', () => {
      expect(mapProblemDetails(new Error('boom')).detail).toBe('boom');
      expect(mapProblemDetails(undefined).title).toBe('Unexpected error');
    });

    it('flags quota exceeded conflicts', () => {
      expect(isQuotaExceeded({ title: 'Quota', status: 409, code: 'QUOTA_EXCEEDED' })).toBeTrue();
      expect(isQuotaExceeded({ title: 'Other', status: 400 })).toBeFalse();
    });
  });
});
