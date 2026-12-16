import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { config } from '../src/config';

describe('Config', () => {
  const originalEnv = process.env;

  beforeEach(() => {
    process.env = { ...originalEnv };
  });

  afterEach(() => {
    process.env = originalEnv;
  });

  it('should have required values', () => {
    expect(config.port).toBeGreaterThan(0);
    expect(config.databaseUrl).toBeDefined();
    expect(config.vectorBackend).toBeDefined();
  });

  it('should have valid storage provider', () => {
    expect(['disk', 'cloud']).toContain(config.storageProvider);
  });

  it('should resolve paths correctly', () => {
    expect(config.storageRoot).toBeDefined();
    expect(config.pythonProjectRoot).toBeDefined();
  });

  it('uses persistent PostgreSQL vectors', () => {
    expect(config.vectorBackend).toBe('postgres');
  });
});
