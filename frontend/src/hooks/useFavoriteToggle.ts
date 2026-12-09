/**
 * The favorite state of one target and the action that flips it, shared by
 * the star and the menu item that stands in for it on a narrow bar, so both
 * toggle and toast the same way.
 */

import type { FavoritePreview } from '../lib/favorites';
import { showToast } from '../lib/toast';
import type { FavoriteKind } from '../types/Api';
import { useFavorites } from './useFavorites';

/** What a favorite toggle needs to know about its target. */
export interface FavoriteTarget {
  workspaceId: string;
  kind: FavoriteKind;
  targetId: string;
  /** The name the new sidebar row shows until the favorites read answers. */
  title: string;
  /** The issue key or team prefix the new row links with before the read answers. */
  preview?: FavoritePreview;
  /** The cycle's team, needed only for a cycle. */
  teamId?: string | null | undefined;
}

/** The current favorite state of a target and the action that flips it. */
export interface FavoriteToggle {
  starred: boolean;
  label: string;
  run: () => void;
}

/**
 * Reads whether a target is a favorite and returns the action that flips it,
 * toasting the change.
 *
 * @param target - The target to star or unstar.
 * @returns Whether it is starred, the label for the toggle, and the toggle.
 */
export const useFavoriteToggle = ({
  workspaceId,
  kind,
  targetId,
  title,
  preview,
  teamId = null,
}: FavoriteTarget): FavoriteToggle => {
  const { isFavorite, toggle } = useFavorites(workspaceId);
  const starred = isFavorite(kind, targetId);
  const label = starred ? 'Remove from favorites' : 'Add to favorites';

  const run = (): void => {
    void toggle(
      { kind, target_id: targetId, team_id: teamId },
      title,
      preview
    ).then((now) => {
      if (now !== starred) {
        showToast(now ? 'Added to favorites' : 'Removed from favorites');
      }
    });
  };

  return { starred, label, run };
};
