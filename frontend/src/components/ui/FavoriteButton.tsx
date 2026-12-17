/**
 * The star that adds the page's subject to the caller's sidebar Favorites, or
 * takes it out. Mounting it also binds Alt F, Linear's favorite key, and
 * lists the toggle in the command palette, so a favorite is one key away
 * wherever there is a star.
 */

import type React from 'react';
import { LuStar } from 'react-icons/lu';
import {
  type FavoriteTarget,
  useFavoriteToggle,
} from '../../hooks/useFavoriteToggle';
import { useShortcut, type ShortcutScope } from '../../hooks/useShortcuts';
import { cn } from '@webbpulse/ui';
import type { FavoritePreview } from '../../lib/favorites';
import type { FavoriteKind } from '../../types/Api';
import { IconButton } from './button';
import { MenuItem } from './menu';

/** The keys the favorite toggle answers to. */
export const FAVORITE_SHORTCUT = 'alt+f';

/** Props for FavoriteButton: what the star stars. */
export interface FavoriteButtonProps {
  workspaceId: string;
  kind: FavoriteKind;
  targetId: string;
  /** The name the new sidebar row shows until the favorites read answers. */
  title: string;
  /** The issue key or team prefix the new row links with before the read answers. */
  preview?: FavoritePreview;
  /** The cycle's team, needed only for a cycle. */
  teamId?: string | null | undefined;
  /** Where the shortcut applies. An issue page binds it in the issue scope. */
  scope?: ShortcutScope;
  /** False to draw the star without binding the shortcut, for a second star on one page. */
  bindShortcut?: boolean;
  className?: string;
}

/**
 * The favorite toggle as an item in a Menu, for a bar too narrow for the star.
 *
 * @param props - The target to star or unstar.
 * @returns The menu item.
 */
export const FavoriteMenuItem: React.FC<FavoriteTarget> = (props) => {
  const { starred, label, run } = useFavoriteToggle(props);
  return (
    <MenuItem onSelect={run}>
      <LuStar
        aria-hidden="true"
        className={cn('h-3.5 w-3.5', starred && 'fill-current text-warning')}
      />
      {label}
    </MenuItem>
  );
};

/** A star toggle for one favorite target. */
export const FavoriteButton: React.FC<FavoriteButtonProps> = ({
  workspaceId,
  kind,
  targetId,
  title,
  preview,
  teamId = null,
  scope = 'page',
  bindShortcut = true,
  className = '',
}) => {
  const { starred, label, run } = useFavoriteToggle({
    workspaceId,
    kind,
    targetId,
    title,
    teamId,
    ...(preview === undefined ? {} : { preview }),
  });

  useShortcut({
    keys: FAVORITE_SHORTCUT,
    label,
    scope,
    group: scope === 'issue' ? 'Issue' : 'General',
    enabled: bindShortcut && workspaceId !== '' && targetId !== '',
    handler: (event) => {
      event?.preventDefault();
      run();
    },
  });

  return (
    <IconButton
      label={label}
      size="sm"
      aria-pressed={starred}
      aria-keyshortcuts={bindShortcut ? 'Alt+F' : undefined}
      className={className}
      onClick={run}
    >
      <LuStar
        aria-hidden="true"
        className={cn('h-3.5 w-3.5', starred && 'fill-current text-warning')}
      />
    </IconButton>
  );
};

export default FavoriteButton;
