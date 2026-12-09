package dev.standupless.app;

/**
 * Decides whether the app locks to portrait. Phones lock, because the web layout
 * is not built for a landscape phone; tablets rotate freely. A device counts as a
 * tablet when its smallest screen width is at least 600dp, Android's usual
 * phone and tablet boundary.
 */
public final class OrientationPolicy {

    /** The smallest screen width, in dp, from which a device counts as a tablet. */
    public static final int TABLET_SMALLEST_WIDTH_DP = 600;

    /** Prevents instantiation; this class only holds the static decision. */
    private OrientationPolicy() {}

    /**
     * Returns whether a device with this smallest screen width locks to portrait.
     *
     * @param smallestScreenWidthDp the device's smallest screen width in dp, as
     *     {@code Configuration.smallestScreenWidthDp} reports it
     * @return {@code true} for phones, {@code false} for tablets
     */
    public static boolean locksToPortrait(int smallestScreenWidthDp) {
        return smallestScreenWidthDp < TABLET_SMALLEST_WIDTH_DP;
    }
}
