/**
 * Tests for the navigation policy: which provider pages load in the window
 * during a sign-in or integration install, and which go to the browser.
 */

import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { ENVIRONMENTS } from '../src/environment';
import { decideNavigation, nextProviderFlow } from '../src/navigation';

const env = ENVIRONMENTS.production;

const STATE = 'signed.state.value';

const INSTALL_STARTS: readonly string[] = [
  `https://github.com/apps/standupless/installations/new?state=${STATE}`,
  `https://slack.com/oauth/v2/authorize?client_id=1&scope=chat:write&state=${STATE}`,
  `https://discord.com/oauth2/authorize?client_id=1&scope=bot&state=${STATE}`,
];

const PROVIDER_PAGES: readonly string[] = [
  'https://github.com/login?return_to=%2Fapps%2Fstandupless',
  'https://github.com/apps/standupless/installations/new/permissions?target_id=1',
  'https://slack.com/signin',
  'https://acme.slack.com/oauth/v2/authorize',
  'https://discord.com/login',
];

/**
 * Walks the window through `urls` from a closed provider flow, the way the
 * shell does: each allowed navigation updates the flow.
 *
 * @param urls - The URLs the window navigates to, in order.
 * @returns The decision for each URL.
 */
const walk = (urls: readonly string[]): string[] => {
  let inProviderFlow = false;
  return urls.map((url) => {
    const decision = decideNavigation(url, env, inProviderFlow);
    if (decision === 'allow') {
      inProviderFlow = nextProviderFlow(url, env, inProviderFlow);
    }
    return decision;
  });
};

void describe('integration installs', () => {
  for (const start of INSTALL_STARTS) {
    void it(`keeps ${new URL(start).host}'s install page in the window`, () => {
      assert.equal(decideNavigation(start, env, false), 'allow');
      assert.equal(nextProviderFlow(start, env, false), true);
    });
  }

  void it('keeps a whole GitHub install in the window until it is back in the app', () => {
    assert.deepEqual(
      walk([
        `${env.appOrigin}/w/acme/settings/integrations`,
        INSTALL_STARTS[0] ?? '',
        'https://github.com/login?return_to=%2Fapps%2Fstandupless',
        `${env.apiOrigin}/api/github/callback?installation_id=1&state=${STATE}`,
        `${env.appOrigin}/w/acme/settings/integrations`,
        'https://github.com/WebbPulse/Standupless/pull/1',
      ]),
      ['allow', 'allow', 'allow', 'allow', 'allow', 'external']
    );
  });

  void it('keeps a Slack sign-in on a workspace host in the window', () => {
    assert.deepEqual(
      walk([INSTALL_STARTS[1] ?? '', 'https://acme.slack.com/signin']),
      ['allow', 'allow']
    );
  });

  for (const page of PROVIDER_PAGES) {
    void it(`opens ${page} in the browser outside a provider flow`, () => {
      assert.equal(decideNavigation(page, env, false), 'external');
    });

    void it(`keeps ${page} in the window during a provider flow`, () => {
      assert.equal(decideNavigation(page, env, true), 'allow');
    });
  }

  void it('opens an install page without a state in the browser', () => {
    assert.equal(
      decideNavigation(
        'https://github.com/apps/standupless/installations/new',
        env,
        false
      ),
      'external'
    );
  });

  void it('opens an install path on another host in the browser', () => {
    assert.equal(
      decideNavigation(
        `https://example.com/apps/standupless/installations/new?state=${STATE}`,
        env,
        false
      ),
      'external'
    );
  });

  void it('never keeps a plain http provider page in the window', () => {
    assert.equal(
      decideNavigation(
        `http://github.com/apps/standupless/installations/new?state=${STATE}`,
        env,
        true
      ),
      'external'
    );
  });

  void it('opens a host that only ends in slack.com in the browser', () => {
    assert.equal(
      decideNavigation('https://notslack.com/signin', env, true),
      'external'
    );
  });
});

void describe('sign-in', () => {
  void it('still opens the provider flow on the API OAuth route', () => {
    assert.deepEqual(
      walk([
        `${env.apiOrigin}/api/auth/oauth/google/start`,
        'https://accounts.google.com/o/oauth2/v2/auth',
        `${env.appOrigin}/`,
        'https://accounts.google.com/',
      ]),
      ['allow', 'allow', 'allow', 'external']
    );
  });

  void it('keeps Sign in with Apple in the window until it is back in the app', () => {
    assert.deepEqual(
      walk([
        `${env.apiOrigin}/api/auth/oauth/apple/start`,
        'https://appleid.apple.com/auth/authorize?response_mode=form_post',
        `${env.apiOrigin}/api/auth/oauth/callback`,
        `${env.appOrigin}/`,
        'https://appleid.apple.com/',
      ]),
      ['allow', 'allow', 'allow', 'allow', 'external']
    );
  });
});
