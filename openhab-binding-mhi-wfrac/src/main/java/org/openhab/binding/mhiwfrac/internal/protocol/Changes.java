/*
 * mhi-wfrac openHAB binding.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.protocol;

/** Partial set of values to change; null fields keep the unit's current value. */
public final class Changes {
    public Boolean power;
    public String mode;
    public Double targetTemperature;
    public String fan;
    public String vaneVertical;
    public String vaneHorizontal;
    public Boolean auto3d;

    public boolean isEmpty() {
        return power == null && mode == null && targetTemperature == null && fan == null && vaneVertical == null
                && vaneHorizontal == null && auto3d == null;
    }

    /** Sets power/mode from an HVAC mode ("off" or an operating mode). */
    public void hvacMode(String value) {
        String v = value.trim().toLowerCase();
        if ("off".equals(v)) {
            power = Boolean.FALSE;
        } else if (AirconState.isOneOf(v, AirconState.MODES)) {
            power = Boolean.TRUE;
            mode = v;
        } else {
            throw new IllegalArgumentException("hvac mode must be off or one of the modes: " + value);
        }
    }

    /** Copies the fields set in {@code other} over this one (later commands win). */
    public void merge(Changes other) {
        if (other.power != null) {
            power = other.power;
        }
        if (other.mode != null) {
            mode = other.mode;
        }
        if (other.targetTemperature != null) {
            targetTemperature = other.targetTemperature;
        }
        if (other.fan != null) {
            fan = other.fan;
        }
        if (other.vaneVertical != null) {
            vaneVertical = other.vaneVertical;
        }
        if (other.vaneHorizontal != null) {
            vaneHorizontal = other.vaneHorizontal;
        }
        if (other.auto3d != null) {
            auto3d = other.auto3d;
        }
    }

    /** Full command values: current state with these changes applied. */
    public AirconState applyTo(AirconState current) {
        AirconState s = current != null ? current.copy() : new AirconState();
        if (power != null) {
            s.power = power;
        }
        if (mode != null) {
            s.mode = mode;
        }
        if (targetTemperature != null) {
            s.targetTemperature = targetTemperature;
        }
        if (fan != null) {
            s.fan = fan;
        }
        if (vaneVertical != null) {
            s.vaneVertical = vaneVertical;
        }
        if (vaneHorizontal != null) {
            s.vaneHorizontal = vaneHorizontal;
        }
        if (auto3d != null) {
            s.auto3d = auto3d;
        }
        return s;
    }

    @Override
    public String toString() {
        StringBuilder sb = new StringBuilder("{");
        append(sb, "power", power);
        append(sb, "mode", mode);
        append(sb, "target", targetTemperature);
        append(sb, "fan", fan);
        append(sb, "vaneV", vaneVertical);
        append(sb, "vaneH", vaneHorizontal);
        append(sb, "3d", auto3d);
        return sb.append('}').toString();
    }

    private static void append(StringBuilder sb, String k, Object v) {
        if (v != null) {
            if (sb.length() > 1) {
                sb.append(", ");
            }
            sb.append(k).append('=').append(v);
        }
    }
}
