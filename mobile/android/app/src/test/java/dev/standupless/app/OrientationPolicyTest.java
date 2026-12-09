package dev.standupless.app;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/** Unit tests for {@link OrientationPolicy}. */
public class OrientationPolicyTest {

    /** A typical phone locks to portrait. */
    @Test
    public void phoneLocksToPortrait() {
        assertTrue(OrientationPolicy.locksToPortrait(411));
    }

    /** A device just under the tablet boundary still counts as a phone. */
    @Test
    public void widthJustBelowBoundaryLocksToPortrait() {
        assertTrue(OrientationPolicy.locksToPortrait(599));
    }

    /** A device exactly at the tablet boundary rotates. */
    @Test
    public void widthAtBoundaryRotates() {
        assertFalse(OrientationPolicy.locksToPortrait(600));
    }

    /** A large tablet rotates. */
    @Test
    public void tabletRotates() {
        assertFalse(OrientationPolicy.locksToPortrait(800));
    }
}
