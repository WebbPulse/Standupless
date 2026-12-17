/**
 * Reports the workspace inbox to the desktop app: the unread count for the
 * dock or taskbar badge, and a native notification for each row that arrives
 * while the app is open. While the person has paused notifications or is
 * outside their working hours the badge still counts but nothing is shown,
 * unless they let urgent ones through and the row is a direct mention. It
 * renders nothing, and in a browser it mounts no
 * hooks, so the web app polls nothing extra.
 */

import type React from 'react';
import { useEffect, useRef } from 'react';
import { useAuth } from '../../hooks/useAuth';
import {
  useNewestUnread,
  useUnreadChangeRead,
} from '../../hooks/useNewestUnread';
import { useInboxCount } from '../../hooks/useSidebarData';
import { desktopBridge, type DesktopBridge } from '../../lib/desktop';
import { desktopNotificationAllowed } from '../../lib/notificationPause';
import { inboxPath } from '../../lib/paths';
import type { NotificationRead } from '../../types/Api';

/** How many of the newest unread rows a rise in the count looks at. */
const NOTIFY_LIMIT = 5;

/** Props for DesktopInboxReporter: the workspace whose inbox to report. */
export interface DesktopInboxReporterProps {
  workspaceId: string;
  slug: string;
}

/**
 * Whether the unread count rose since the last one seen, which is when new
 * rows may have arrived.
 *
 * @param before - The count seen before, or null for the first one.
 * @param count - The count now.
 * @returns True on a rise after the first count.
 */
const countRose = (before: number | null, count: number): boolean =>
  before !== null && count > before;

/** The notification text for one inbox row. */
const describe = (row: NotificationRead): { title: string; body: string } => {
  const subject =
    row.project_name ??
    (row.issue_key === ''
      ? 'Standupless'
      : `${row.issue_key} ${row.issue_title}`);
  return { title: subject, body: `New activity from ${row.actor_name}` };
};

/** The reporter proper, mounted only when the bridge exists. */
const Reporter: React.FC<
  DesktopInboxReporterProps & { bridge: DesktopBridge }
> = ({ workspaceId, slug, bridge }) => {
  const count = useInboxCount(workspaceId);
  const seenSince = useRef<string>('');
  const { user } = useAuth();
  const userRef = useRef(user);

  useEffect(() => {
    userRef.current = user;
  }, [user]);

  useEffect(() => {
    seenSince.current = new Date().toISOString();
  }, []);

  useEffect(() => {
    bridge.setBadgeCount(count ?? 0);
  }, [bridge, count]);

  useEffect(
    () => () => {
      bridge.setBadgeCount(0);
    },
    [bridge]
  );

  const read = useUnreadChangeRead(count, countRose);
  const rows = useNewestUnread(workspaceId, read, NOTIFY_LIMIT);

  useEffect(() => {
    if (rows === null) return;
    const fresh = rows.filter((row) => row.created_at > seenSince.current);
    if (fresh.length === 0) return;
    seenSince.current = fresh.reduce(
      (latest, row) => (row.created_at > latest ? row.created_at : latest),
      seenSince.current
    );
    for (const row of fresh.reverse()) {
      if (!desktopNotificationAllowed(userRef.current, row.kind)) continue;
      bridge.notify({
        ...describe(row),
        path: `${inboxPath(slug)}?n=${encodeURIComponent(row.notification_id)}`,
      });
    }
  }, [bridge, rows, slug]);

  return null;
};

/** Reports the inbox to the desktop app, or renders nothing in a browser. */
const DesktopInboxReporter: React.FC<DesktopInboxReporterProps> = (props) => {
  const bridge = desktopBridge();
  return bridge === null ? null : <Reporter {...props} bridge={bridge} />;
};

export default DesktopInboxReporter;
