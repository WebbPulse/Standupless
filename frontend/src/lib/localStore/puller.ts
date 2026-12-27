/**
 * Decides when the leader tab pulls the workspace change feed. The socket is
 * a hint channel: a notice asks for a pull a moment later, so a burst of
 * notices costs one request. A reconnect pulls at once to repair whatever the
 * gap lost, a tab coming back after a minute hidden pulls, and a fallback
 * timer pulls on its own, often while the socket is down and rarely while it
 * is up. Only one pull runs at a time; a request made while one runs is
 * served by one more pull after it.
 */

/** What the puller listens to; the browser's realtime socket and page visibility in production. */
export interface PullTriggers {
  /**
   * Hears every change notice the socket delivers for the workspace.
   *
   * @param listener - Called once per notice.
   * @returns Stops the calls.
   */
  subscribeNotices(listener: () => void): () => void;
  /**
   * Hears every change of the socket's health.
   *
   * @param listener - Called after each change.
   * @returns Stops the calls.
   */
  subscribeHealth(listener: () => void): () => void;
  /**
   * Whether the socket is open and answering right now.
   *
   * @returns True while it is.
   */
  isHealthy(): boolean;
  /**
   * Hears the page being hidden and shown again.
   *
   * @param listener - Called with true when the page is shown, false when hidden.
   * @returns Stops the calls.
   */
  subscribeVisibility(listener: (visible: boolean) => void): () => void;
}

/** How long notices gather before one pull. */
export const PULL_DEBOUNCE_MS = 250;

/** How long a page must have been hidden for showing it to pull. */
export const PULL_HIDDEN_MS = 60 * 1000;

/** How often the fallback pulls while the socket is down. */
export const PULL_FALLBACK_DOWN_MS = 30 * 1000;

/** How often the fallback pulls while the socket is up. */
export const PULL_FALLBACK_UP_MS = 5 * 60 * 1000;

/** Runs one tab's change pulls while it leads. */
export class ChangePuller {
  private readonly pull: () => Promise<void>;
  private readonly triggers: PullTriggers;
  private readonly now: () => number;
  private running: Promise<void> | null = null;
  private queued = false;
  private stopped = true;
  private wasHealthy = false;
  private hiddenAt: number | null = null;
  private debounceTimer: ReturnType<typeof setTimeout> | null = null;
  private fallbackTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly unsubscribes: (() => void)[] = [];

  /**
   * Builds a puller; nothing runs until {@link ChangePuller.start}.
   *
   * @param pull - Pulls the change feed once and applies it.
   * @param triggers - What asks for a pull.
   * @param now - The clock, in milliseconds.
   */
  constructor(
    pull: () => Promise<void>,
    triggers: PullTriggers,
    now: () => number = Date.now
  ) {
    this.pull = pull;
    this.triggers = triggers;
    this.now = now;
  }

  /** Starts listening, pulls once to catch up, and arms the fallback timer. */
  start(): void {
    if (!this.stopped) return;
    this.stopped = false;
    this.wasHealthy = this.triggers.isHealthy();
    this.unsubscribes.push(
      this.triggers.subscribeNotices(() => {
        this.onNotice();
      }),
      this.triggers.subscribeHealth(() => {
        this.onHealth();
      }),
      this.triggers.subscribeVisibility((visible) => {
        this.onVisibility(visible);
      })
    );
    this.request();
  }

  /** Stops listening and cancels every timer; a pull already running finishes. */
  stop(): void {
    if (this.stopped) return;
    this.stopped = true;
    this.queued = false;
    for (const unsubscribe of this.unsubscribes.splice(0)) unsubscribe();
    this.clearDebounce();
    this.clearFallback();
  }

  /**
   * Resolves once the running pull, and any queued behind it, has settled.
   *
   * @returns Resolves when no pull runs.
   */
  async whenSettled(): Promise<void> {
    while (this.running !== null) await this.running;
  }

  /** Pulls now, or once more after the pull that is running. */
  request(): void {
    if (this.stopped) return;
    this.clearDebounce();
    if (this.running !== null) {
      this.queued = true;
      return;
    }
    this.clearFallback();
    this.running = this.pull()
      .catch(() => undefined)
      .finally(() => {
        this.running = null;
        if (this.stopped) return;
        if (this.queued) {
          this.queued = false;
          this.request();
          return;
        }
        this.armFallback();
      });
  }

  /** Gathers a notice into a pull a moment later. */
  private onNotice(): void {
    if (this.stopped || this.debounceTimer !== null) return;
    this.debounceTimer = setTimeout(() => {
      this.debounceTimer = null;
      this.request();
    }, PULL_DEBOUNCE_MS);
  }

  /** Pulls on a reconnect, and moves the fallback to the interval the new health calls for. */
  private onHealth(): void {
    const healthy = this.triggers.isHealthy();
    const reconnected = healthy && !this.wasHealthy;
    this.wasHealthy = healthy;
    if (reconnected) {
      this.request();
      return;
    }
    if (this.running === null) this.armFallback();
  }

  /**
   * Pulls when the page is shown after being hidden long enough to have missed changes.
   *
   * @param visible - Whether the page is now shown.
   */
  private onVisibility(visible: boolean): void {
    if (!visible) {
      this.hiddenAt ??= this.now();
      return;
    }
    const hiddenAt = this.hiddenAt;
    this.hiddenAt = null;
    if (hiddenAt !== null && this.now() - hiddenAt >= PULL_HIDDEN_MS) {
      this.request();
    }
  }

  /** Starts the fallback timer at the interval the socket's health calls for. */
  private armFallback(): void {
    this.clearFallback();
    if (this.stopped) return;
    const wait = this.triggers.isHealthy()
      ? PULL_FALLBACK_UP_MS
      : PULL_FALLBACK_DOWN_MS;
    this.fallbackTimer = setTimeout(() => {
      this.fallbackTimer = null;
      this.request();
    }, wait);
  }

  /** Cancels a waiting notice pull. */
  private clearDebounce(): void {
    if (this.debounceTimer !== null) clearTimeout(this.debounceTimer);
    this.debounceTimer = null;
  }

  /** Cancels the fallback timer. */
  private clearFallback(): void {
    if (this.fallbackTimer !== null) clearTimeout(this.fallbackTimer);
    this.fallbackTimer = null;
  }
}
