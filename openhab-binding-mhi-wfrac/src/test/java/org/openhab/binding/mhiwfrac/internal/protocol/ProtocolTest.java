/*
 * mhi-wfrac openHAB binding – runs the tests of {@link AllTests} under JUnit 5 (Maven surefire),
 * one dynamic test per entry.
 * SPDX-License-Identifier: MIT (see LICENSE in the repository root)
 */
package org.openhab.binding.mhiwfrac.internal.protocol;

import java.nio.file.Path;
import java.util.stream.Stream;

import org.junit.jupiter.api.DynamicTest;
import org.junit.jupiter.api.TestFactory;

class ProtocolTest {

    @TestFactory
    Stream<DynamicTest> protocol() {
        return AllTests.tests(Path.of("src/test/resources/vectors.json")).entrySet().stream()
                .map(e -> DynamicTest.dynamicTest(e.getKey(), () -> e.getValue().run()));
    }
}
