/**
 * Types into a native date box the way a browser does, which jsdom does not:
 * digit by digit into one part at a time, with a change after every digit that
 * leaves a whole date, and with the part being typed started over whenever the
 * page puts another value in the box.
 */

import { act, fireEvent } from '@testing-library/react';
import { useCallback, useState } from 'react';

/** The day to type, part by part as a US date box orders them. */
export interface TypedDate {
  month: string;
  day: string;
  year: string;
}

/** The parts of a date box, in the order they are typed. */
const PARTS = ['month', 'day', 'year'] as const;

/** How many digits each part holds. */
const WIDTH: Record<(typeof PARTS)[number], number> = {
  month: 2,
  day: 2,
  year: 4,
};

/**
 * Types a date over the whole day a box already holds.
 *
 * @param box - The date box, holding a day.
 * @param date - The digits to type.
 * @param keyMs - How long to wait after each digit, in milliseconds.
 */
export const typeDate = async (
  box: HTMLInputElement,
  date: TypedDate,
  keyMs: number
): Promise<void> => {
  let left = box.value;
  for (const part of PARTS) {
    let typed = '';
    for (const digit of date[part]) {
      if (box.value !== left) typed = '';
      typed += digit;
      const [year = '', month = '', day = ''] = box.value.split('-');
      const parts = { year, month, day };
      if (Number(typed) > 0) {
        parts[part] = typed.padStart(WIDTH[part], '0');
        left = `${parts.year}-${parts.month}-${parts.day}`;
        fireEvent.change(box, { target: { value: left } });
      }
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, keyMs));
      });
    }
  }
};

/**
 * State whose every write shows up late, as a value kept in the address does.
 *
 * @param initial - The value to start from.
 * @param delayMs - How long each write takes to show, in milliseconds.
 * @returns The value shown and its setter.
 */
export const useLateState = <T>(
  initial: T,
  delayMs: number
): [T, (next: T) => void] => {
  const [shown, setShown] = useState<{ value: T }>({ value: initial });
  const write = useCallback(
    (value: T): void => {
      setTimeout(() => {
        setShown({ value });
      }, delayMs);
    },
    [delayMs]
  );
  return [shown.value, write];
};
