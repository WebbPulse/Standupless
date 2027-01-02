/**
 * The projects page's filter menu: that a custom date typed digit by digit is
 * the date the filter ends on, and that no half typed year is ever filtered
 * by, though the filters reach the box late.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type React from 'react';
import { describe, expect, it, vi } from 'vitest';
import {
  EMPTY_PROPERTY_FILTERS,
  type ProjectPropertyFilters,
} from '../../lib/projectPropertyFilters';
import { typeDate, useLateState } from '../../test/typeDate';
import ProjectPropertyFilterBar from './ProjectPropertyFilterBar';

/** The bar over filters that show each change 20 ms late. */
const LateBar: React.FC<{
  onChange: (filters: ProjectPropertyFilters) => void;
}> = ({ onChange }) => {
  const [filters, setFilters] = useLateState<ProjectPropertyFilters>(
    { ...EMPTY_PROPERTY_FILTERS, startBefore: '2026-12-30' },
    20
  );
  return (
    <ProjectPropertyFilterBar
      filters={filters}
      people={[]}
      onChange={(next) => {
        onChange(next);
        setFilters(next);
      }}
    />
  );
};

describe('ProjectPropertyFilterBar custom date', () => {
  it.each([5, 40])('keeps the date typed at %i ms a key', async (keyMs) => {
    const onChange = vi.fn<(filters: ProjectPropertyFilters) => void>();
    render(<LateBar onChange={onChange} />);
    await userEvent.click(screen.getByRole('button', { name: /2026/ }));
    const box = screen.getByLabelText<HTMLInputElement>(
      'Start date before date'
    );

    await typeDate(box, { month: '03', day: '15', year: '2025' }, keyMs);

    expect(box).toHaveValue('2025-03-15');
    const days = onChange.mock.calls.map(([filters]) => filters.startBefore);
    expect(days.at(-1)).toBe('2025-03-15');
    expect(days.filter((day) => day.startsWith('0'))).toEqual([]);
    fireEvent.blur(box);
    await waitFor(() => {
      expect(box).toHaveValue('2025-03-15');
    });
  });
});
