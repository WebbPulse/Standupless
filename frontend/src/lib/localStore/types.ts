/**
 * The shapes the local store keeps and the messages its tabs pass each other.
 * Every value read back from IndexedDB or received on a broadcast channel is
 * parsed against these schemas first, since another tab, an older bundle or a
 * browser extension may have written it.
 */

import { z } from 'zod';
import {
  SyncIssueReadSchema,
  SyncReferenceReadSchema,
} from '../../api/schemas.generated';

/** One issue as the store keeps it: every list field, no description, and its revision. */
export type SyncIssue = z.infer<typeof SyncIssueReadSchema>;

/** How much of a team the store holds: open work only, or open and finished work. */
export const TeamCompletenessSchema = z.enum(['active', 'full']);

/** How much of a team the store holds. */
export type TeamCompleteness = z.infer<typeof TeamCompletenessSchema>;

/** What the store knows about one team: its change feed cursor, how much it holds, when it was last viewed. */
export const TeamMetaSchema = z.object({
  team_id: z.string().min(1),
  cursor: z.string().nullable(),
  completeness: TeamCompletenessSchema,
  last_viewed_at: z.number(),
});

/** What the store knows about one team. */
export type TeamMeta = z.infer<typeof TeamMetaSchema>;

/** What the store knows about itself: when it last bootstrapped and which teams it may read. */
export const StoreMetaSchema = z.object({
  last_bootstrap_at: z.number().nullable(),
  reference_etag: z.string(),
  access: z.array(z.string()),
  persist_requested: z.boolean(),
});

/** What the store knows about itself. */
export type StoreMeta = z.infer<typeof StoreMetaSchema>;

/**
 * One cached issue description, keyed by issue id and the body version it was
 * read at. It names its issue's team itself, so losing the team drops it even
 * when the issue's row was evicted first.
 */
export const BodyEntrySchema = z.object({
  key: z.string().min(1),
  id: z.string().min(1),
  team_id: z.string().min(1),
  body_version: z.string(),
  body: z.string(),
  last_read_at: z.number(),
});

/** One cached issue description. */
export type BodyEntry = z.infer<typeof BodyEntrySchema>;

/** One change to the store, as the leader writes it and broadcasts it to the other tabs. */
export const StoreChangeSchema = z.discriminatedUnion('kind', [
  z.object({
    kind: z.literal('issues'),
    upsert: z.array(SyncIssueReadSchema),
    remove: z.array(z.string()),
  }),
  z.object({
    kind: z.literal('reference'),
    reference: SyncReferenceReadSchema,
  }),
  z.object({
    kind: z.literal('teams'),
    upsert: z.array(TeamMetaSchema),
    remove: z.array(z.string()),
  }),
  z.object({
    kind: z.literal('bodies'),
    upsert: z.array(BodyEntrySchema),
    remove: z.array(z.string()),
  }),
  z.object({
    kind: z.literal('meta'),
    meta: StoreMetaSchema,
  }),
]);

/** One change to the store. */
export type StoreChange = z.infer<typeof StoreChangeSchema>;

/** What a tab holds open in a view, which eviction never drops. */
export const HoldsSchema = z.object({
  team_ids: z.array(z.string()),
  issue_ids: z.array(z.string()),
});

/** What a tab holds open in a view. */
export type Holds = z.infer<typeof HoldsSchema>;

/** A message between the tabs of one person's store for one workspace. */
export const StoreMessageSchema = z.discriminatedUnion('type', [
  z.object({ type: z.literal('change'), change: StoreChangeSchema }),
  z.object({ type: z.literal('request-closed'), team_id: z.string().min(1) }),
  z.object({
    type: z.literal('propose-bodies'),
    upsert: z.array(BodyEntrySchema),
  }),
  z.object({
    type: z.literal('holds'),
    tab_id: z.string().min(1),
    holds: HoldsSchema,
  }),
  z.object({ type: z.literal('leader') }),
  z.object({
    type: z.literal('written'),
    issue_ids: z.array(z.string().min(1)),
  }),
]);

/** A message between the tabs of one store. */
export type StoreMessage = z.infer<typeof StoreMessageSchema>;

/** The message every tab's store closes and forgets itself on, sent on sign out. */
export const WipeMessageSchema = z.object({ type: z.literal('wipe') });

/** The message the stores it names close and forget themselves on, sent when a workspace is lost. */
export const DiscardMessageSchema = z.object({
  type: z.literal('discard'),
  names: z.array(z.string()),
});

/** A broadcast channel, narrowed to what the store uses, so tests can pass an in-memory one. */
export interface ChannelLike {
  /** Sends a message to every other listener on the channel. */
  post(message: unknown): void;
  /** Calls the listener with each message another listener sends. */
  listen(listener: (data: unknown) => void): void;
  /** Stops listening and sending. */
  close(): void;
}

/** Opens a channel by name. */
export type OpenChannel = (name: string) => ChannelLike;
