#!/usr/bin/env bash
# Builds the mhi-wfrac binding jar with the JDK only (no Maven needed).
# Compile-time API jars are taken from the openHAB distribution zip (GitHub release),
# downloaded once into .lib/. Requires: JDK 21 (javac, jar), curl, unzip.
#
#   ./build.sh          build + tests  -> build/org.openhab.binding.mhiwfrac-<VERSION>.jar
#   ./build.sh notest   build only
set -euo pipefail
cd "$(dirname "$0")"

OH_VERSION="${OH_VERSION:-5.2.5}"
VERSION="$(tr -d '[:space:]' < VERSION)"
LIB=".lib/openhab-${OH_VERSION}"
ZIP=".lib/openhab-${OH_VERSION}.zip"
JAR="build/org.openhab.binding.mhiwfrac-${VERSION}.jar"

JARS=(
  "org/openhab/core/bundles/org.openhab.core/${OH_VERSION}/org.openhab.core-${OH_VERSION}.jar"
  "org/openhab/core/bundles/org.openhab.core.thing/${OH_VERSION}/org.openhab.core.thing-${OH_VERSION}.jar"
  "org/openhab/core/bundles/org.openhab.core.config.core/${OH_VERSION}/org.openhab.core.config.core-${OH_VERSION}.jar"
  "org/openhab/core/bundles/org.openhab.core.config.discovery/${OH_VERSION}/org.openhab.core.config.discovery-${OH_VERSION}.jar"
  "org/osgi/org.osgi.service.component/1.5.1/org.osgi.service.component-1.5.1.jar"
  "org/ops4j/pax/logging/pax-logging-api/2.3.3/pax-logging-api-2.3.3.jar"
  "com/google/code/gson/gson/2.13.2/gson-2.13.2.jar"
  "javax/measure/unit-api/2.2/unit-api-2.2.jar"
)
# Only needed to run the tests (pax-logging-api needs the OSGi framework classes).
TEST_JARS=("org/apache/felix/org.apache.felix.framework/7.0.5/org.apache.felix.framework-7.0.5.jar")

missing=()
for j in "${JARS[@]}" "${TEST_JARS[@]}"; do [ -f "$LIB/$j" ] || missing+=("$j"); done
if [ ${#missing[@]} -gt 0 ]; then
  mkdir -p .lib "$LIB"
  if [ ! -f "$ZIP" ]; then
    echo "Downloading openHAB ${OH_VERSION} distribution (API jars) ..."
    curl -fsSL -o "$ZIP" "https://github.com/openhab/openhab-distro/releases/download/${OH_VERSION}/openhab-${OH_VERSION}.zip"
  fi
  tmp="$(mktemp -d)"
  for j in "${missing[@]}"; do unzip -q -o "$ZIP" "runtime/system/$j" -d "$tmp"; done
  cp -r "$tmp"/runtime/system/. "$LIB"/ && rm -rf "$tmp"
fi
CP="$(printf "${LIB}/%s:" "${JARS[@]}")"
TEST_CP="$(printf "${LIB}/%s:" "${TEST_JARS[@]}")"

rm -rf build && mkdir -p build/classes build/test-classes
echo "Compiling ..."
javac --release 21 -Xlint:all,-classfile,-processing,-serial -encoding UTF-8 -d build/classes -cp "$CP" \
  $(find src/main/java -name '*.java')
(cd src/main/resources && find . -type f ! -path './META-INF/MANIFEST.MF' -exec cp --parents {} ../../../build/classes/ \;)
# Manifest lines are limited to 72 bytes: wrap with continuation lines.
sed "s/@VERSION@/${VERSION}/" src/main/resources/META-INF/MANIFEST.MF \
  | awk '{ l=$0; if (length(l) <= 72) { print l; next }
           print substr(l, 1, 72); l = substr(l, 73)
           while (length(l) > 71) { print " " substr(l, 1, 71); l = substr(l, 72) }
           if (length(l)) print " " l }' > build/MANIFEST.MF
jar --create --file "$JAR" --manifest build/MANIFEST.MF -C build/classes .
echo "Built $JAR"

if [ "${1:-}" != "notest" ]; then
  echo "Running tests ..."
  javac --release 21 -encoding UTF-8 -d build/test-classes -cp "build/classes:$CP" $(find src/test/java -name '*.java')
  java -cp "build/test-classes:build/classes:$CP$TEST_CP" org.openhab.binding.mhiwfrac.internal.protocol.AllTests \
    src/test/resources/vectors.json
fi
