/**
 * Tests for the Windows signing switch in electron-builder.config.cjs: which
 * environment turns Azure Artifact Signing on, and what it hands the
 * Invoke-TrustedSigning module.
 */

import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import path from 'node:path';
import { afterEach, describe, it } from 'node:test';

const CONFIG_PATH = path.resolve(process.cwd(), 'electron-builder.config.cjs');

const SIGNING_ENV: Readonly<Record<string, string>> = {
  ARTIFACT_SIGNING_ENDPOINT: 'https://wus2.codesigning.azure.net',
  ARTIFACT_SIGNING_ACCOUNT_NAME: 'webbpulse-signing',
  ARTIFACT_SIGNING_CERTIFICATE_PROFILE_NAME: 'standupless',
  ARTIFACT_SIGNING_PUBLISHER_NAME: 'Tyler Webb',
};

const LEGACY_ENV: readonly string[] = [
  'AZURE_TENANT_ID',
  'AZURE_CLIENT_ID',
  'AZURE_CLIENT_SECRET',
];

const TOUCHED: readonly string[] = [...Object.keys(SIGNING_ENV), ...LEGACY_ENV];

const saved = new Map<string, string | undefined>(
  TOUCHED.map((name) => [name, process.env[name]])
);

/**
 * Restores every environment variable a test changed to its value before
 * the suite ran.
 */
function restoreEnv(): void {
  for (const [name, value] of saved) {
    if (value === undefined) {
      delete process.env[name];
    } else {
      process.env[name] = value;
    }
  }
}

/**
 * Replaces the signing variables with `env`, leaving every other variable
 * alone.
 *
 * @param env - The variables to set; any signing variable not named is unset.
 */
function setEnv(env: Readonly<Record<string, string>>): void {
  for (const name of TOUCHED) {
    delete process.env[name];
  }
  for (const [name, value] of Object.entries(env)) {
    process.env[name] = value;
  }
}

/**
 * Reads a property of an unknown value when it is a plain object.
 *
 * @param value - The value to read from.
 * @param key - The property to read.
 * @returns The property's value, or undefined when `value` is not an object.
 */
function field(value: unknown, key: string): unknown {
  if (typeof value !== 'object' || value === null) {
    return undefined;
  }
  return Object.entries(value).find(([name]) => name === key)?.[1];
}

/**
 * Loads the builder configuration afresh, so it reads the current
 * environment rather than a cached module.
 *
 * @returns The `win.azureSignOptions` the configuration resolves to.
 */
function loadAzureSignOptions(): unknown {
  const load = createRequire(CONFIG_PATH);
  delete load.cache[CONFIG_PATH];
  const config: unknown = load(CONFIG_PATH);
  return field(field(config, 'win'), 'azureSignOptions');
}

void describe('Windows Artifact Signing configuration', () => {
  afterEach(restoreEnv);

  void it('signs with the configured account, profile and publisher', () => {
    setEnv(SIGNING_ENV);

    assert.deepEqual(loadAzureSignOptions(), {
      endpoint: 'https://wus2.codesigning.azure.net',
      codeSigningAccountName: 'webbpulse-signing',
      certificateProfileName: 'standupless',
      publisherName: 'Tyler Webb',
    });
  });

  void it('needs no client secret, because the Azure CLI session authenticates', () => {
    setEnv(SIGNING_ENV);

    assert.equal(process.env.AZURE_CLIENT_SECRET, undefined);
    assert.notEqual(loadAzureSignOptions(), undefined);
  });

  void it('trims stray whitespace from the settings', () => {
    setEnv({
      ...SIGNING_ENV,
      ARTIFACT_SIGNING_ENDPOINT: ' https://wus2.codesigning.azure.net\n',
    });

    assert.equal(
      field(loadAzureSignOptions(), 'endpoint'),
      'https://wus2.codesigning.azure.net'
    );
  });

  for (const missing of Object.keys(SIGNING_ENV)) {
    void it(`stays unsigned when ${missing} is missing`, () => {
      setEnv(
        Object.fromEntries(
          Object.entries(SIGNING_ENV).filter(([name]) => name !== missing)
        )
      );

      assert.equal(loadAzureSignOptions(), undefined);
    });

    void it(`stays unsigned when ${missing} is blank`, () => {
      setEnv({ ...SIGNING_ENV, [missing]: '   ' });

      assert.equal(loadAzureSignOptions(), undefined);
    });
  }

  void it('ignores the old client secret variables on their own', () => {
    setEnv({
      AZURE_TENANT_ID: 'tenant',
      AZURE_CLIENT_ID: 'client',
      AZURE_CLIENT_SECRET: 'secret',
    });

    assert.equal(loadAzureSignOptions(), undefined);
  });
});
