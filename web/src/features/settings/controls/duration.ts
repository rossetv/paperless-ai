/** Seconds to and from the units a duration field shows. */

import type { DurationUnit } from '../fieldModel';

export const UNIT_SECONDS: Readonly<Record<DurationUnit, number>> = {
  seconds: 1,
  minutes: 60,
  hours: 3600,
  days: 86_400,
};

const LARGEST_FIRST: readonly DurationUnit[] = ['days', 'hours', 'minutes', 'seconds'];

/** Whether `seconds` is a whole number of `unit`, so showing it there loses nothing. */
export function isWhole(seconds: number, unit: DurationUnit): boolean {
  return Number.isInteger(seconds / UNIT_SECONDS[unit]);
}

/**
 * The unit to show `seconds` in: the largest of `units` it is a whole number of, else the largest
 * of any unit, so a value is never rounded to fit the units offered.
 */
export function naturalUnit(seconds: number, units: readonly DurationUnit[]): DurationUnit {
  const offered = LARGEST_FIRST.filter((unit) => units.includes(unit));
  return (
    offered.find((unit) => isWhole(seconds, unit)) ??
    LARGEST_FIRST.find((unit) => isWhole(seconds, unit)) ??
    'seconds'
  );
}

/** The range of whole `unit`s inside [min, max] seconds; empty (min > max) when none fits. */
export function unitRange(unit: DurationUnit, min: number, max: number): { min: number; max: number } {
  const size = UNIT_SECONDS[unit];
  return { min: Math.ceil(min / size), max: Math.floor(max / size) };
}

/** "day" for one, "days" otherwise. */
export function unitName(unit: DurationUnit, count: number): string {
  return count === 1 ? unit.slice(0, -1) : unit;
}
