/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.handler;

import static org.junit.jupiter.api.Assertions.*;
import static org.openhab.binding.mhiwfrac.internal.MhiWfracBindingConstants.*;

import java.util.Locale;

import org.junit.jupiter.api.Test;
import org.openhab.binding.mhiwfrac.internal.protocol.Changes;
import org.openhab.core.library.types.DecimalType;
import org.openhab.core.library.types.OnOffType;
import org.openhab.core.library.types.QuantityType;
import org.openhab.core.library.types.StringType;
import org.openhab.core.library.unit.ImperialUnits;
import org.openhab.core.library.unit.SIUnits;
import org.openhab.core.types.Command;

/** Commands on the channels become the right {@link Changes}; invalid commands are rejected. */
class MhiWfracHandlerCommandTest {

    private static Changes changes(String channel, Command command) {
        Changes c = new Changes();
        MhiWfracHandler.toChanges(channel, command, c);
        return c;
    }

    @Test
    void power() {
        assertEquals(Boolean.TRUE, changes(CH_POWER, OnOffType.ON).power);
        assertEquals(Boolean.FALSE, changes(CH_POWER, OnOffType.OFF).power);
        assertEquals(Boolean.TRUE, changes(CH_POWER, new StringType(" On ")).power);
        assertEquals(Boolean.FALSE, changes(CH_POWER, new StringType("0")).power);
        assertThrows(IllegalArgumentException.class, () -> changes(CH_POWER, new StringType("maybe")));
    }

    @Test
    void hvacModeSetsPowerAndMode() {
        Changes off = changes(CH_HVAC_MODE, new StringType("off"));
        assertEquals(Boolean.FALSE, off.power);
        assertNull(off.mode, "off keeps the mode");

        Changes cool = changes(CH_HVAC_MODE, new StringType("COOL"));
        assertEquals(Boolean.TRUE, cool.power);
        assertEquals("cool", cool.mode);
        assertThrows(IllegalArgumentException.class, () -> changes(CH_HVAC_MODE, new StringType("boost")));
    }

    @Test
    void modeLeavesPowerAlone() {
        Changes c = changes(CH_MODE, new StringType("heat"));
        assertEquals("heat", c.mode);
        assertNull(c.power);
        assertThrows(IllegalArgumentException.class, () -> changes(CH_MODE, new StringType("off")));
    }

    @Test
    void optionsAreChecked() {
        assertEquals("quiet", changes(CH_FAN, new StringType("Quiet")).fan);
        assertEquals("down_mid", changes(CH_VANE_VERTICAL, new StringType("down_mid")).vaneVertical);
        assertEquals("left_mid", changes(CH_VANE_HORIZONTAL, new StringType("left_mid")).vaneHorizontal);
        assertEquals(Boolean.TRUE, changes(CH_AUTO_3D, OnOffType.ON).auto3d);
        assertThrows(IllegalArgumentException.class, () -> changes(CH_FAN, new StringType("turbo")));
        assertThrows(IllegalArgumentException.class, () -> changes(CH_VANE_HORIZONTAL, new StringType("up")));
    }

    @Test
    void optionsIgnoreTheDefaultLocale() {
        Locale before = Locale.getDefault();
        try {
            // in Turkish, "I".toLowerCase() is a dotless ı: "HIGH" would become "hıgh"
            Locale.setDefault(Locale.forLanguageTag("tr-TR")); // NOPMD: the test needs a Turkish default
            assertEquals("high", changes(CH_FAN, new StringType("HIGH")).fan);
            assertEquals("middle", changes(CH_VANE_VERTICAL, new StringType("MIDDLE")).vaneVertical);
            assertEquals("fan_only", changes(CH_HVAC_MODE, new StringType("FAN_ONLY")).mode);
        } finally {
            Locale.setDefault(before); // NOPMD
        }
    }

    @Test
    void setpointIsConvertedRoundedAndClamped() {
        assertEquals(22.5,
                changes(CH_TARGET_TEMPERATURE, new QuantityType<>(72.5, ImperialUnits.FAHRENHEIT)).targetTemperature);
        assertEquals(21.0, changes(CH_TARGET_TEMPERATURE, new QuantityType<>(21, SIUnits.CELSIUS)).targetTemperature);
        assertEquals(21.5, changes(CH_TARGET_TEMPERATURE, new DecimalType(21.3)).targetTemperature);
        assertEquals(30.0, changes(CH_TARGET_TEMPERATURE, new DecimalType(35)).targetTemperature);
        assertEquals(18.0, changes(CH_TARGET_TEMPERATURE, new StringType("10")).targetTemperature);
        assertThrows(IllegalArgumentException.class, () -> changes(CH_TARGET_TEMPERATURE, new StringType("warm")));
        assertThrows(IllegalArgumentException.class,
                () -> changes(CH_TARGET_TEMPERATURE, new QuantityType<>(5, SIUnits.METRE)));
    }

    @Test
    void readOnlyChannelsAreRejected() {
        for (String channel : new String[] { CH_INDOOR_TEMPERATURE, CH_OUTDOOR_TEMPERATURE, CH_ENERGY_RUN,
                CH_ENERGY_TOTAL, CH_ERROR_CODE, CH_RAW }) {
            assertThrows(IllegalArgumentException.class, () -> changes(channel, new StringType("1")), channel);
        }
    }
}
