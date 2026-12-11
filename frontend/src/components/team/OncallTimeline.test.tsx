/**
 * The on-call timeline. Covers a row per layer, falling back to its position
 * when unnamed; overrides drawn in their own row and tinted apart from layer
 * spans; the resolved row; and spans placed by their share of the window.
 */

import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { OncallTimelineRead } from '../../types/Api';
import OncallTimeline from './OncallTimeline';

const window = {
  from: new Date('2026-12-01T00:00:00Z'),
  to: new Date('2026-12-03T00:00:00Z'),
};

const names: Record<string, string> = { 'u-1': 'Ada', 'u-2': 'Grace' };

const timeline: OncallTimelineRead = {
  schedule_id: 'sch-1',
  timezone: 'Europe/London',
  starts_at: '2026-12-01T00:00:00Z',
  ends_at: '2026-12-03T00:00:00Z',
  layers: [
    {
      layer_id: 'l-1',
      name: 'Primary',
      spans: [
        {
          starts_at: '2026-12-01T00:00:00Z',
          ends_at: '2026-12-03T00:00:00Z',
          user_id: 'u-1',
          source: 'layer',
          layer_id: 'l-1',
          override_id: null,
        },
      ],
    },
    { layer_id: 'l-2', name: '', spans: [] },
  ],
  overrides: [
    {
      starts_at: '2026-12-01T12:00:00Z',
      ends_at: '2026-12-02T00:00:00Z',
      user_id: 'u-2',
      source: 'override',
      layer_id: null,
      override_id: 'ov-1',
    },
  ],
  spans: [
    {
      starts_at: '2026-12-01T00:00:00Z',
      ends_at: '2026-12-01T12:00:00Z',
      user_id: 'u-1',
      source: 'layer',
      layer_id: 'l-1',
      override_id: null,
    },
    {
      starts_at: '2026-12-01T12:00:00Z',
      ends_at: '2026-12-02T00:00:00Z',
      user_id: 'u-2',
      source: 'override',
      layer_id: null,
      override_id: 'ov-1',
    },
    {
      starts_at: '2026-12-02T00:00:00Z',
      ends_at: '2026-12-03T00:00:00Z',
      user_id: 'u-1',
      source: 'layer',
      layer_id: 'l-1',
      override_id: null,
    },
  ],
};

/**
 * Renders the timeline with the fixture.
 *
 * @returns Nothing; the result is on the screen.
 */
const draw = (): void => {
  render(
    <OncallTimeline
      timeline={timeline}
      window={window}
      nameOf={(id) => names[id] ?? 'Former member'}
    />
  );
};

describe('OncallTimeline', () => {
  it('draws a row per layer, the overrides and who is on call', () => {
    draw();
    expect(screen.getByRole('list', { name: 'Primary' })).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Layer 2' })).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Overrides' })).toBeInTheDocument();
    const onCall = within(screen.getByRole('list', { name: 'On call' }));
    const spans = onCall.getAllByRole('listitem');
    expect(spans.map((span) => span.textContent)).toEqual([
      'Ada',
      'Grace',
      'Ada',
    ]);
  });

  it('tells an override apart from a layer span', () => {
    draw();
    const onCall = within(screen.getByRole('list', { name: 'On call' }));
    const [first, second] = onCall.getAllByRole('listitem');
    expect(first).toHaveAttribute('data-source', 'layer');
    expect(second).toHaveAttribute('data-source', 'override');
    expect(second?.getAttribute('aria-label')).toMatch(/^Grace, .*, override$/);
    expect(first?.getAttribute('aria-label')).not.toMatch(/override/);
  });

  it('places each span by its share of the window', () => {
    draw();
    const override = within(
      screen.getByRole('list', { name: 'Overrides' })
    ).getByRole('listitem');
    expect(override).toHaveStyle({ left: '25%', width: '25%' });
    const layer = within(
      screen.getByRole('list', { name: 'Primary' })
    ).getByRole('listitem');
    expect(layer).toHaveStyle({ left: '0%', width: '100%' });
  });
});
